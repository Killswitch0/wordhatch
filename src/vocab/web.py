"""Wordhatch, the local web app, and its readiness check."""

from pathlib import Path
from io import BytesIO
import json
import os
from threading import Lock
from time import monotonic
import secrets
import sqlite3
import signal
from uuid import UUID, uuid4

from flask import Flask, Response, abort, redirect, render_template, request, url_for, send_file
from waitress import serve

from . import (assistant, describer, storage, registry, sync, drafts, exports, decks, glossary, media, tts, suggestions,
               illustration, library, overview, preview, profiles, confirmation, automatic, reuse, note_update)
from .autopilot import Autopilot, Sender
from .anki import AnkiReadError, AnkiDeliveryClient, post_local
from .identity import normalize
from .parsing import CONTEXT_FIELDS, is_answer, options_for, parse_batch

ORIGIN = "http://127.0.0.1:8787"
MAX_TEXT_BYTES = 512 * 1024
FROM_TERMINAL = ("cli_capture", "describe_next", "describe_assistants", "describe_answer", "describe_failed")
WRITING_SECONDS = 1200  # The loop in ./vocab is silent for up to 15 minutes while the AI provider writes.


def create_app(database: Path, worker=None, anki_reader=None, export_runner=None, audio_runner=None,
               suggestion_runner=None, image_runner=None, provider_messages=None, autopilot=None, sender=None):
    storage.initialize(database)
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=6 * 1024 * 1024, MAX_FORM_MEMORY_SIZE=2 * 1024 * 1024)
    csrf_token = secrets.token_urlsafe(32)
    runner = export_runner
    sender = sender or (Sender(database, anki_reader, runner) if runner else None)
    watch = (autopilot.watch if autopilot else profiles.ProfileWatch(
        database, anki_reader, sender.anki_lock if sender else Lock())) if anki_reader else None
    messages = dict(provider_messages or {})
    if autopilot and sender and anki_reader.allow_writes and not autopilot.automatic:
        autopilot.automatic = automatic.AutoExport(database, autopilot, sender)
    unattended = autopilot.automatic if autopilot else None
    loop = {"found": None, "silent_until": monotonic() + 60}

    def connected():
        """The assistants that ./vocab can use now. None right after a start, until it has said so."""
        return loop["found"] if monotonic() < loop["silent_until"] else ()

    def report_assistants(silence=60):
        names = request.headers.get("X-Vocabulary-Assistants", "").split()
        loop["found"] = tuple(name for name in describer.ASSISTANTS if name in names)
        loop["silent_until"] = monotonic() + silence

    @app.template_filter("utc")
    def utc(value):
        return f"{value[:16].replace('T', ' ')} UTC" if value else ""

    app.add_template_filter(overview.ago, "ago")
    app.add_template_global(drafts.proposal, "proposal")

    @app.context_processor
    def optional_features():
        return {"audio_enabled": audio_runner is not None,
                "audio_progress": audio_runner.status() if audio_runner else None,
                "audio_provider": getattr(audio_runner.provider, "label", None) if audio_runner else None,
                "model_enabled": bool(suggestion_runner and suggestion_runner.provider.available()),
                "model_progress": suggestion_runner.status() if suggestion_runner else None,
                "image_enabled": image_runner is not None,
                "image_progress": image_runner.status() if image_runner else None,
                "audio_error": messages.get("audio"), "model_error": messages.get("model"),
                "image_error": messages.get("image"), "anki_error": messages.get("anki")}

    @app.before_request
    def validate_request():
        if request.host != "127.0.0.1:8787":
            abort(400)
        if request.method == "POST":
            if request.endpoint in FROM_TERMINAL:
                if ((request.endpoint == "cli_capture" and not request.is_json)
                        or request.headers.get("X-Vocabulary-Capture") != "cli"
                        or request.headers.get("Origin") is not None):
                    abort(403)
                return
            if request.headers.get("Origin") not in (None, ORIGIN):
                abort(403)
            if not secrets.compare_digest(request.form.get("csrf", "").encode(), csrf_token.encode()):
                if request.endpoint == "capture":
                    error = "The app restarted. Review and save again."
                    upload = request.files.get("file")
                    if upload is not None and upload.filename:
                        error += " Select the file again."
                    return page(request.form.get("text", ""), request.form.get("identifier"),
                                error, 403, request.form.get("language"), request.form)
                if request.accept_mimetypes.best == "application/json":
                    return {"error": "The app restarted. Copy your edits and reload."}, 403
                abort(403)
        identifiers = list((request.view_args or {}).values())
        identifiers += [request.args.get("batch", type=int), request.form.get("batch", type=int)]
        if any(isinstance(value, int) and not 0 < value <= 2**63-1 for value in identifiers):
            abort(404)

    @app.after_request
    def secure_response(response):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        # A media address names the exact bytes, so the browser may keep the file. Everything else stays fresh.
        response.headers["Cache-Control"] = ("private, max-age=31536000, immutable" if request.endpoint == "media_preview"
                                             and response.status_code in (200, 206, 304) else "no-store")
        return response

    def can_record(card, options):
        """New recordings are offered only if they would be missing or sound different."""
        return bool(autopilot and card["state"] in ("draft", "approved") and autopilot.slots(card, options, again=True))

    def can_write():
        return bool(autopilot and autopilot.model and autopilot.model.available())

    def adapter():
        """Who can fit an example to a changed picture description now: the writer of new cards, if it is there."""
        with storage.connection(database) as db:
            name = describer.writer(db, connected() or ())
        return name if name in (connected() or ()) or (name == "local" and can_write()) else None

    def exchange():
        name = adapter()
        return {**describer.status(database, connected()),
                "adapter": "The local AI" if name == "local" else describer.ASSISTANTS.get(name)}

    def board_view():
        view = overview.board(database, anki_reader, watch)
        view["auto"] = autopilot.status() if autopilot else {"busy": False, "message": None, "problem": None}
        view["sending"] = sender.status() if sender else None
        view["writes"] = bool(sender and anki_reader.allow_writes)
        view["can_write"] = can_write()
        view["automatic"] = unattended.status() if unattended else []
        view["can_automate"] = bool(unattended and view["destination"]["target"])
        moving = any(item["state"] in automatic.OPEN for item in view["automatic"])
        view["describe"] = exchange()
        if moving:
            if view["sending"] and not view["sending"]["active"]:
                view["sending"] = None  # The summary at the end covers it.
        options = autopilot.options() if autopilot else None
        for card in view["cards"]:
            card["stage"] = ("Waiting for AI descriptions" if describer.waiting(card)
                             else view["auto"].get("working", {}).get(card["id"]))
            card["trouble"] = view["auto"].get("problems", {}).get(card["id"])
            card["can_record"] = can_record(card, options)
        view["ready"] = sum(card["kind"] == "ready" and not card["stage"] for card in view["cards"])
        view["outdated"] = sum(bool(autopilot.outdated(card)) and not card["stage"] for card in view["cards"]) \
            if autopilot else 0
        view["approved"] = sum(card["state"] == "approved" for card in view["cards"])
        view["ready_all"] = len(autopilot.ready()) if autopilot and view["more_cards"] else view["ready"]
        view["busy"] = bool(view["auto"]["busy"] or moving or view["describe"]["waiting"]
                            or (view["paste"] and view["paste"]["working"] and worker)
                            or (view["sending"] and view["sending"]["active"]))
        view["capture_error"] = getattr(worker, "error", None)
        return view

    def page(raw_text="", identifier=None, error=None, status=200, language=None, form_options=None):
        view = None
        try:
            view = board_view()
            with storage.connection(database) as db:
                language = registry.study_language(db) if language is None else language
                preferences = overview.preferences(db)
                view["describe"]["wanted"] = (form_options.get("describe") if form_options
                                              else preferences.get("describe", True))
                view["describe"]["local"] = preferences["auto_meaning"]
        except sqlite3.Error:
            error = error or "Could not read your saved words. Please try again."
            status = 503
        return render_template("home.html", csrf=csrf_token, identifier=identifier or str(uuid4()),
                               raw_text=raw_text, error=error, language=language, board=view,
                               form_options=form_options or {}), status

    def wants_json():
        return request.accept_mimetypes.best == "application/json"

    def wake(**options):
        if worker:
            worker.wake()
        if autopilot:
            autopilot.wake(**options)

    @app.get("/")
    def index():
        if autopilot and autopilot.refresh_due():
            autopilot.wake()
        return page()

    @app.get("/board")
    def board_fragment():
        return render_template("board.html", csrf=csrf_token, board=board_view())

    @app.post("/cards/<int:draft_id>")
    def card_save(draft_id):
        fields = {name: request.form[name].strip() for name in drafts.FIELDS if name in request.form}
        try:
            revision, moved = overview.save_card(database, draft_id, request.form.get("revision", type=int), fields)
        except ValueError as exc:
            try:
                with storage.connection(database) as db:
                    current = drafts.get(db, draft_id)
            except ValueError:
                abort(404)
            automatic = [name for name in fields if current["field_meta"].get(name, {}).get("source", "manual") != "manual"]
            return {"error": str(exc), "saved": current["fields"], "revision": current["revision"],
                    "automatic": automatic}, 409
        with storage.connection(database) as db:
            stale = any(asset["stale"] for asset in drafts.get(db, draft_id)["assets"])
        if autopilot and (moved or stale):
            autopilot.wake()
        return {"revision": revision, "moved": moved}

    @app.post("/cards/<int:draft_id>/picture")
    def card_picture(draft_id):
        """Draw a changed description right away. A picture that is there stays until the learner chooses the new one."""
        revision, text = request.form.get("revision", type=int), request.form.get("prompt", "")
        try:
            with storage.connection(database) as db:
                draft = drafts.get(db, draft_id)
            if drafts.shown_picture(draft) or draft["state"] == "exported":
                drafts.try_picture(database, draft_id, text, adapter())
            else:
                revision = drafts.describe(database, draft_id, revision, text)
        except ValueError as exc:
            return {"error": str(exc)}, 409
        if autopilot:
            autopilot.forget_failures({draft_id})
            autopilot.wake()
        return {"revision": revision}

    @app.post("/cards/<int:draft_id>/picture/<any(new,use,drop,improve):action>")
    def card_picture_choice(draft_id, action):
        revision = request.form.get("revision", type=int)
        try:
            if action == "use":
                revision = drafts.use_trial(database, draft_id, revision, request.form.get("version"))
            elif action == "drop":
                drafts.drop_trial(database, draft_id)
            elif action == "improve":
                if not describer.status(database, connected())["ready"]:
                    raise ValueError("Your AI provider is not chosen or not connected. Look in Settings, or run ./vocab in a terminal.")
                describer.improve(database, draft_id, request.form.get("problem", ""))
            elif not (autopilot and autopilot.images and autopilot.images.available()):
                raise ValueError("The picture engine is not running.")
            else:
                drafts.try_picture(database, draft_id)
        except ValueError as exc:
            return {"error": str(exc)}, 409
        if autopilot:
            autopilot.wake()
        return {"revision": revision}

    @app.post("/cards/<int:draft_id>/picture/text")
    def card_picture_text(draft_id):
        """The learner's changes to the text of the new version. The card itself stays as it is."""
        try:
            changes = {name: request.form[name] for name in ("answer", "example") if name in request.form}
            version = drafts.edit_trial(database, draft_id, changes)
        except ValueError as exc:
            return {"error": str(exc)}, 409
        if autopilot:
            autopilot.wake()
        return {"version": version}

    def can_change_notes():
        return bool(sender and anki_reader.allow_writes and anki_reader.allow_media)

    def note_page(draft_id, status=200, **view):
        try:
            with storage.connection(database) as db:
                draft = drafts.get(db, draft_id)
        except ValueError:
            abort(404)
        word = draft["fields"]["term"]
        back = url_for("registry_page", q=word) + f"#term-{draft['term_id']}"
        return render_template("note_update.html", csrf=csrf_token, word=word, back=back, **view), status

    def note_change(draft_id, final):
        """Accept a new version of a card in Anki: first look, then change exactly what was shown."""
        if not can_change_notes():
            return note_page(draft_id, 503, error="Anki is not connected with the right to change notes and add pictures.")
        follow_profile()
        if not sender.anki_lock.acquire(timeout=15):
            return note_page(draft_id, 409, error="Anki is busy with a check or an export. Try again in a moment.")
        try:
            plan = note_update.plan(database, anki_reader, draft_id)
            if not final:
                return note_page(draft_id, plan=plan)
            if plan["fingerprint"] != request.form.get("plan"):
                return note_page(draft_id, 409, plan=plan, error="Something changed since you looked. Nothing was updated. "
                                                                 "Check the details and confirm again.")
            note_update.save(database, anki_reader, plan)
        except note_update.StillRecording:
            return note_page(draft_id, 409, wait=True)
        except (ValueError, OSError, AnkiReadError) as exc:
            return note_page(draft_id, 409, error=overview.plain(str(exc)))
        finally:
            sender.anki_lock.release()
        return redirect(url_for("note_update_page", draft_id=draft_id, done="yes"), code=303)

    @app.get("/cards/<int:draft_id>/note")
    def note_update_page(draft_id):
        if request.args.get("done") == "yes":
            return note_page(draft_id, done=True)
        return note_change(draft_id, final=False)

    @app.post("/cards/<int:draft_id>/note")
    def note_update_save(draft_id):
        return note_change(draft_id, final=True)

    @app.get("/ask-ai")
    def ask_ai():
        with storage.connection(database) as db:
            language = registry.study_language(db)
        cards = [card for card in overview.open_drafts(database, None) if card["kind"] not in ("known", "related")]
        for card in cards:
            picture = next((asset for asset in card["assets"] if asset["slot"] == "image"), None)
            card["picture"] = picture and not picture["stale"] and picture["digest"]
            card["suggested"] = describer.suggested(card)
        return render_template("ask_ai.html", csrf=csrf_token, cards=cards, identifier=str(uuid4()), language=language,
                               describe=describer.status(database, connected()))

    @app.post("/ask-ai")
    def ask_ai_request():
        try:
            lines = [line.strip() for line in request.form.get("text", "").splitlines() if line.strip()]
            cards = request.form.getlist("card", type=int)
            if any(not 0 < card <= 2**63-1 for card in cards):
                raise ValueError("Unknown card.")
            with storage.connection(database) as db:
                language = overview.preferences(db)["meaning_language"]
            text, count = assistant.request(database, lines, cards, language)
        except ValueError as exc:
            return {"error": str(exc)}, 409
        return {"text": text, "count": count}

    @app.post("/describe/assistants")
    def describe_assistants():
        """./vocab says at each start what is installed and signed in, before it opens the page."""
        report_assistants()
        return "", 204

    @app.post("/describe/next")
    def describe_next():
        """./vocab asks for work and says which assistants are connected. The answer is the whole text for one of them."""
        report_assistants()
        if autopilot and describer.due(database):
            autopilot.fill_from_glossary()  # A meaning from the learner's glossary decides the sense.
        work = describer.next_request(database, loop["found"], request.headers.get("X-Vocabulary-Worker", "1")[:2]) if loop["found"] else None
        if not work:
            return "", 204
        report_assistants(WRITING_SECONDS)
        identifier, name, text = work
        return Response(text, mimetype="text/plain", headers={"X-Vocabulary-Request": identifier,
                                                              "X-Vocabulary-Assistant": name})

    @app.post("/describe/<uuid:identifier>/answer")
    def describe_answer(identifier):
        raw = request.get_data()
        if not raw.strip() or len(raw) > MAX_TEXT_BYTES:
            describer.fail(database, str(identifier), "The answer was empty or too long.")
        else:
            describer.receive(database, str(identifier), raw)
        wake()
        return "", 204

    @app.post("/describe/<uuid:identifier>/failed")
    def describe_failed(identifier):
        describer.fail(database, str(identifier), request.get_data()[:2000].decode("utf-8", errors="replace"))
        wake()
        return "", 204

    @app.post("/describe/cards")
    def describe_cards():
        cards = request.form.getlist("card", type=int)
        try:
            if any(not 0 < card <= 2**63-1 for card in cards) or not describer.ask(database, cards):
                raise ValueError("Tick at least one card whose picture is still up to the local AI.")
            with storage.connection(database) as db:
                describer.choose(db, request.form.get("assistant"))
        except ValueError as exc:
            return page(error=str(exc), status=409)
        wake()
        return redirect(url_for("index"), code=303)

    @app.post("/describe/restart")
    def describe_restart():
        with storage.connection(database) as db:
            describer.choose(db, request.form.get("action"))
        describer.restart(database, local=request.form.get("action") == "local")
        wake()
        return redirect(url_for("index"), code=303)

    @app.get("/ask-ai/prompt")
    def ask_ai_prompt():
        return Response(assistant.PROMPT, mimetype="text/plain")

    @app.get("/cards/<int:draft_id>/face/<side>")
    def card_face(draft_id, side):
        if side not in ("front", "back"):
            abort(404)
        try:
            with storage.connection(database) as db:
                draft = drafts.get(db, draft_id)
                if "new" in request.args and drafts.trial_of(draft).get("digest"):
                    draft = drafts.proposed(db, draft)
                target = draft["target"] or drafts.default_target(db, draft["language"])
                response = Response(preview.document(db, draft, target, side), mimetype="text/html")
        except ValueError:
            abort(404)
        # Templates are shown, never executed: no scripts, forms or outside requests.
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; frame-ancestors 'self'; base-uri 'none'")
        return response

    @app.post("/cards/<int:draft_id>/again")
    def card_again(draft_id):
        try:
            if not autopilot:
                raise ValueError("Automatic preparation is not running.")
            autopilot.ask_again(draft_id, request.form.get("part", ""))
        except ValueError as exc:
            return {"error": str(exc)}, 409
        return {"started": True}

    @app.post("/cards/<int:draft_id>/approve")
    def card_approve(draft_id):
        try:
            outcome = drafts.approve(database, [(draft_id, request.form.get("revision", type=int))])[0][1]
            if outcome != "Approved":
                raise ValueError(overview.plain(outcome))
        except ValueError as exc:
            return {"error": str(exc)}, 409
        return {"approved": True}

    @app.post("/cards/<int:draft_id>/remove")
    def card_remove(draft_id):
        try:
            drafts.reject(database, draft_id, request.form.get("revision", type=int))
            with storage.connection(database) as db:
                revision = drafts.get(db, draft_id)["revision"]
        except ValueError as exc:
            return ({"error": str(exc)}, 409) if wants_json() else page(error=str(exc), status=409)
        if autopilot:
            autopilot.wake()
        return {"revision": revision} if wants_json() else redirect(url_for("index"), code=303)

    @app.post("/cards/<int:draft_id>/restore")
    def card_restore(draft_id):
        try:
            drafts.reopen(database, draft_id, request.form.get("revision", type=int))
        except ValueError as exc:
            return {"error": str(exc)}, 409
        return {"restored": True}

    @app.post("/decide")
    def decide():
        failed = None
        for value in request.form.getlist("occurrence")[:overview.CARD_LIMIT]:
            try:
                identifier = int(value)
                if not 0 < identifier <= 2**63-1:
                    raise ValueError("Unknown word.")
                overview.settle(database, identifier, request.form.get("action", ""))
            except ValueError as exc:
                failed = str(exc)
        if autopilot:
            autopilot.wake()
        if failed:
            return ({"error": failed}, 409) if wants_json() else page(error=failed, status=409)
        return {"saved": True} if wants_json() else redirect(url_for("index"), code=303)

    @app.post("/prepare-again")
    def prepare_again():
        wake(refresh=True, retry=True)
        return {"started": True} if wants_json() else redirect(url_for("index"), code=303)

    @app.post("/remake")
    def remake():
        if not autopilot:
            abort(503)
        autopilot.remake()
        return redirect(url_for("index"), code=303)

    def follow_profile():
        """Notice a profile change now instead of at the next regular check."""
        if watch and watch.check():
            wake(refresh=True)

    @app.post("/anki/profile")
    def anki_profile():
        follow_profile()
        with storage.connection(database) as db:
            return {"state": watch.state(sync.get_binding(db)) if watch else "off", "open": watch.open if watch else None}

    def deck_list(error=None, status=200):
        with storage.connection(database) as db:
            anki = overview.anki_status(db, anki_reader, watch)
            checked = bool(anki.get("binding")) and drafts.catalog(db)["finished_at"]
        known = anki["state"] not in ("off", "setup") and anki["profile"] != "other"
        return render_template("decks.html", csrf=csrf_token, error=error, anki=anki, decks=reuse.decks(database),
                               checking=known and not checked and anki["state"] != "failed",
                               usable=bool(known and checked and sender and anki_reader.allow_writes)), status

    @app.get("/decks")
    def decks_page():
        return deck_list()

    def confirm_page(plan, error=None, status=200):
        return render_template("send.html", csrf=csrf_token, plan=plan, error=error, chosen=request.form), status

    def confirmed_send(final):
        if not sender or not anki_reader.allow_writes:
            return page(error="Anki is connected read-only, so cards can't be added yet.", status=503)
        again = request.form.get("scope") == "deck"
        try:
            if sender.active():
                raise ValueError("Cards are already being added.")
            every = request.form.get("scope") == "ready" and autopilot
            unticked = set(request.form.get("without", "").split(","))
            if again:
                follow_profile()  # What is missing depends on the profile.
                deck = reuse.deck(database, request.form.get("source"), request.form.get("deck"))
                with storage.connection(database) as db:
                    selections = [(draft_id, drafts.get(db, draft_id)["revision"]) for draft_id in deck["missing"]]
                if not selections:
                    raise ValueError("The profile that is open now needs no card of this deck.")
                plan = confirmation.build(database, anki_reader, selections, deck=deck)
            else:
                selections = ([item for item in autopilot.ready() if str(item[0]) not in unticked] if every
                              else selected_drafts())
                if not selections:
                    raise ValueError("Tick at least one ready card.")
                follow_profile()
                plan = confirmation.build(database, anki_reader, selections)
            if not final:
                return confirm_page(plan)
            if plan["fingerprint"] != request.form.get("plan"):
                return confirm_page(plan, "Something changed in Anki or on your cards. Nothing was added. "
                                          "Check the details and confirm again.", 409)
            try:
                destination = confirmation.choose(plan, request.form)
            except ValueError as exc:
                return confirm_page(plan, str(exc), 409)
            cards = [(card["id"], card["revision"]) for card in plan["cards"]]
            if again:
                cards = reuse.copy(database, [draft_id for draft_id, _ in cards])
            try:
                sender.start(cards, destination)
            except ValueError:
                reuse.tidy(database, [draft_id for draft_id, _ in cards])
                raise
        except (ValueError, AnkiReadError) as exc:
            error = overview.plain(str(exc))
            return deck_list(error, 409) if again else page(error=error, status=409)
        return redirect(url_for("index"), code=303)

    def batch_plan(batch_id):
        batch = load_batch(batch_id)
        follow_profile()
        plan = confirmation.build(database, anki_reader, [], batch=batch_id)
        return dict(plan, batch=batch_id, words=len(parse_batch(batch).rows),
                    no_pictures=bool(autopilot.images and autopilot.options()["auto_image"]
                                     and not autopilot.images.available()))

    def not_automatic(exc):
        return page(error=f"Automatic export is off for this paste. {overview.plain(str(exc))} "
                          "Your words are saved and the cards are still being made.", status=409)

    @app.get("/automatic/<int:batch_id>")
    def automatic_page(batch_id):
        """One confirmation for a paste whose cards are still being made."""
        if not unattended:
            abort(503)
        try:
            return confirm_page(batch_plan(batch_id))
        except (ValueError, AnkiReadError) as exc:
            return not_automatic(exc)

    @app.post("/automatic/<int:batch_id>")
    def automatic_start(batch_id):
        if not unattended:
            abort(503)
        try:
            plan = batch_plan(batch_id)
            if plan["fingerprint"] != request.form.get("plan"):
                return confirm_page(plan, "Something changed in Anki. Check the details and confirm again.", 409)
            try:
                automatic.arm(database, batch_id, plan, confirmation.choose(plan, request.form),
                              pictures=bool(autopilot.images and autopilot.images.available()))
            except ValueError as exc:
                return confirm_page(plan, str(exc), 409)
        except (ValueError, AnkiReadError) as exc:
            return not_automatic(exc)
        wake()
        return redirect(url_for("index"), code=303)

    @app.post("/automatic/<int:batch_id>/cancel")
    def automatic_cancel(batch_id):
        if unattended:
            unattended.cancel(batch_id)
        return redirect(url_for("index"), code=303)

    @app.post("/automatic/<int:batch_id>/dismiss")
    def automatic_dismiss(batch_id):
        automatic.dismiss(database, batch_id)
        return redirect(url_for("index"), code=303)

    @app.get("/awake")
    def awake():
        """For ./vocab awake: is there work that an idle computer would interrupt?"""
        exchange = describer.status(database, connected())
        busy = bool((autopilot and autopilot.status()["busy"]) or (sender and sender.active())
                    or (unattended and any(record["state"] != "waiting" for record in unattended.open()))
                    or (exchange["connected"] and exchange["waiting"]))
        return "yes" if busy else "no"

    @app.post("/send/review")
    def send_review():
        return confirmed_send(final=False)

    @app.post("/send")
    def send_cards():
        return confirmed_send(final=True)

    @app.post("/send/stop")
    def send_stop():
        for record in unattended.open() if unattended else []:
            if record["state"] == "sending":
                unattended.cancel(record["batch"])
        if sender:
            sender.stop()
        return redirect(url_for("index"), code=303)

    @app.post("/send/dismiss")
    def send_dismiss():
        if sender:
            sender.dismiss()
        return redirect(url_for("index"), code=303)

    def settings_page(error=None, status=200):
        with storage.connection(database) as db:
            return render_template("settings.html", csrf=csrf_token, error=error,
                                   writer=describer.writer(db, connected()), connected=connected() or (),
                                   assistants=describer.ASSISTANTS, can_write=can_write(),
                                   preferences=overview.preferences(db), policy=registry.policy(db),
                                   study_language=registry.study_language(db),
                                   anki=overview.anki_status(db, anki_reader, watch),
                                   destination=overview.destination(db),
                                   writes=bool(anki_reader and anki_reader.allow_writes),
                                   media_allowed=bool(anki_reader and anki_reader.allow_media),
                                   picture_engine=bool(autopilot and autopilot.images and autopilot.images.available()),
                                   model_name=suggestion_runner.provider.model if suggestion_runner else None), status

    @app.get("/settings")
    def settings():
        return settings_page()

    @app.post("/settings")
    def settings_save():
        try:
            if not normalize("word", request.form.get("language", "")).key:
                raise ValueError("Use a word language code such as en, de or ru.")
            overview.save_preferences(database, {"auto_audio": request.form.get("auto_audio") == "yes",
                                                 "auto_image": request.form.get("auto_image") == "yes",
                                                 "meaning_language": request.form.get("meaning_language", "")})
            registry.set_study_language(database, request.form.get("language", ""))
            registry.set_policy(database, request.form.get("policy"))
            with storage.connection(database) as db:
                current = describer.writer(db, connected()) or ""
            if request.form.get("writer", current) != current:
                describer.set_writer(database, request.form["writer"])
        except ValueError as exc:
            return settings_page(str(exc), 409)
        wake(retry=True)
        return redirect(url_for("index"), code=303)

    @app.get("/encounters")
    def encounters_page():
        inbox_state = request.args.get("state", "all")
        if inbox_state not in registry.INBOX_FILTERS:
            abort(400)
        inbox_page = max(0, min(request.args.get("page", 0, type=int), 1_000_000))
        inbox_batch = request.args.get("batch", type=int)
        occurrences = registry.inbox(database, 101, offset=inbox_page * 100, state=inbox_state, batch_id=inbox_batch)
        return render_template("encounters.html", csrf=csrf_token, occurrences=occurrences[:100],
                               captures=storage.capture_history(database, limit=20), inbox_state=inbox_state,
                               inbox_page=inbox_page, inbox_batch=inbox_batch, inbox_more=len(occurrences) > 100)

    @app.get("/history")
    def capture_history():
        page_number = max(0, min(request.args.get("page", 0, type=int), 1_000_000))
        rows = storage.capture_history(database, limit=101, offset=page_number * 100)
        return render_template("history.html", captures=rows[:100], page_number=page_number,
                               more=len(rows) > 100)

    @app.post("/captures")
    def capture():
        raw_text = request.form.get("text", "")
        identifier = request.form.get("identifier", "")
        language = request.form.get("language", "en").strip().lower()
        try:
            if str(UUID(identifier)) != identifier:
                raise ValueError
        except ValueError:
            return page(raw_text, error="Invalid submission. Please try again.", status=400, form_options=request.form)
        try:
            options = options_for(request.form)
        except ValueError as exc:
            return page(raw_text, identifier, str(exc), 400, language, request.form)
        if not normalize("word", language).key:
            return page(raw_text, identifier, "Choose a valid study language code.", 400, language, request.form)
        upload = request.files.get("file")
        file_selected = upload is not None and bool(upload.filename)
        if file_selected and raw_text.strip():
            return page(raw_text, identifier, "Choose text or a file for this batch.", 400, language, request.form)
        raw_bytes = upload.stream.read(MAX_TEXT_BYTES + 1) if file_selected else raw_text.encode("utf-8")
        if (not raw_bytes or len(raw_bytes) > MAX_TEXT_BYTES
                or (not file_selected and not raw_text.strip())):
            return page(raw_text, identifier, "Enter text of up to 512 KiB.", 400, language, request.form)
        if options["mode"] in ("lines", "ai"):
            decoded = raw_bytes.decode("utf-8", errors="replace")
            if assistant.is_request(decoded):
                return page(error="This is the request, not the answer. Paste it into an AI chat, then paste the "
                                  "answer here.", status=400, language=language)
            if is_answer(decoded):
                options = {"language": options["language"], "mode": "ai"}
        try:
            if "describe_offered" in request.form:
                with storage.connection(database) as db:
                    storage.set_setting(db, "preferences", {**overview.preferences(db),
                                                            "describe": request.form.get("describe") == "yes"})
                    if request.form.get("describe") == "yes":
                        describer.choose(db, request.form.get("assistant"))
            matches = (storage.save_batch(database, identifier, raw_bytes, options, "file", confirm=False)
                       if file_selected else storage.save(database, identifier, raw_text, language, options))
            answer = (assistant.review(database, storage.batch(database, identifier))
                      if matches and options["mode"] == "ai" else None)
        except sqlite3.Error:
            message = "Could not save. Select the file again to retry." if file_selected else "Could not save. Your text is still here."
            return page(raw_text, identifier, message, 503, language, request.form)
        if not matches:
            return page(raw_text, error="Submission changed. Review and save again.", status=409,
                        language=language, form_options=request.form)
        automate = request.form.get("automatic") == "yes" and unattended
        with storage.connection(database) as db:
            batch_id = db.execute("SELECT id FROM batch WHERE request_id = ?", (identifier,)).fetchone()[0]
        if answer and answer["rows"] and not (answer["issues"] or answer["missing"] or answer["asks"]):
            return start_batch(batch_id, automate, answer)
        if file_selected or options["mode"] != "lines" or options.get("historical_anki"):
            return redirect(url_for("batch_preview", batch_id=batch_id, automatic="yes" if automate else None), code=303)
        if sender:
            sender.dismiss()
        wake()
        return redirect(url_for("automatic_page", batch_id=batch_id) if automate else url_for("index"), code=303)

    @app.post("/api/capture")
    def cli_capture():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return {"error": "Expected JSON capture."}, 400
        identifier, text, language = body.get("request_id"), body.get("text"), body.get("language", "en")
        try:
            valid_id = isinstance(identifier, str) and str(UUID(identifier)) == identifier
            raw_length = len(text.encode("utf-8")) if isinstance(text, str) else 0
        except (ValueError, UnicodeError):
            valid_id = False
            raw_length = 0
        if (not valid_id or not isinstance(text, str) or not text.strip() or raw_length > MAX_TEXT_BYTES
                or not isinstance(language, str) or not normalize("word", language).key):
            return {"error": "Invalid capture or request ID."}, 400
        try:
            with storage.connection(database) as db:
                describe = describer.wanted(db, connected())
            earlier = storage.batch(database, identifier)
            if earlier:  # A retry is the same request, whatever is connected now.
                describe = json.loads(earlier["options_json"]).get("describe")
            options = {"language": normalize("word", language).language, "mode": "lines",
                       **({"describe": True} if describe else {})}
            if not storage.save(database, identifier, text, options=options):
                return {"error": "Request ID already has different input."}, 409
            with storage.connection(database) as db:
                batch_id = db.execute("SELECT id FROM batch WHERE request_id=?", (identifier,)).fetchone()[0]
        except sqlite3.Error:
            return {"error": "Save unavailable. Retry the same input and request ID."}, 503
        wake()
        return {"saved": True, "request_id": identifier, "batch_id": batch_id}, 201

    def load_batch(batch_id):
        with storage.connection(database) as db:
            batch = db.execute("SELECT * FROM batch WHERE id = ?", (batch_id,)).fetchone()
        if batch is None:
            abort(404)
        return batch

    def start_batch(batch_id, automate, answer=None):
        """Process a confirmed paste. For an answer from an AI chat or provider, new descriptions restart failed pictures."""
        if answer:
            assistant.choose(database, batch_id, answer.get("choices", {}))
        try:
            registry.confirm_batch(database, batch_id)
        except ValueError as exc:
            return page(error=str(exc), status=409)
        if not worker:
            registry.process_pending(database)
        if sender and answer:
            sender.dismiss()
        wake(retry=bool(answer))
        if automate and answer and not answer["new"] and not answer["similar"]:
            return page(error="Automatic export is off for this answer, because all its words were already here. "
                              "Export the cards below when they are ready.")
        return redirect(url_for("automatic_page", batch_id=batch_id) if automate else url_for("index"), code=303)

    @app.get("/batches/<int:batch_id>")
    def batch_preview(batch_id):
        batch = load_batch(batch_id)
        if json.loads(batch["options_json"])["mode"] == "ai":
            return render_template("answer.html", csrf=csrf_token, batch=batch, labels=assistant.CHOICES,
                                   answer=assistant.review(database, batch))
        parsed = parse_batch(batch)
        options = json.loads(batch["options_json"])
        issues = list(dict.fromkeys([*json.loads(batch["issues_json"]), *parsed.issues]))
        extracted = {}
        if options.get("historical_anki"):
            for locator, raw, context, _ in parsed.rows[:12]:
                if not (options.get("historical_html") or context.get("anki_html")):
                    continue
                try:
                    extracted[locator] = {"text": sync.extract_field(raw)}
                except ValueError as exc:
                    extracted[locator] = {"error": str(exc)}
        form_options = dict(options.get("context", {}), mode=options["mode"],
                            header="yes" if options.get("header") else "",
                            historical_anki="yes" if options.get("historical_anki") else "",
                            historical_html="yes" if options.get("historical_html") else "",
                            literal_quotes="yes" if options.get("literal_quotes") else "")
        form_options.update({f"column_{name}": value for name, value in options.get("columns", {}).items()})
        return render_template("batch.html", csrf=csrf_token, batch=batch, rows=parsed.rows[:12],
                               count=len(parsed.rows), issues=issues, options=options,
                               extracted=extracted, language=options["language"], form_options=form_options,
                               header_notes=parsed.header_notes)

    @app.get("/batches/<int:batch_id>/status")
    def batch_status(batch_id):
        batch = load_batch(batch_id)
        with storage.connection(database) as db:
            processed = db.execute("SELECT count(*) FROM occurrence WHERE batch_id=?", (batch_id,)).fetchone()[0]
        return {"state": batch["state"], "processed": processed}

    @app.post("/batches/<int:batch_id>/confirm")
    def batch_confirm(batch_id):
        batch = load_batch(batch_id)
        answer = None
        if json.loads(batch["options_json"])["mode"] == "ai":
            choices = {name.removeprefix("choice-"): value for name, value in request.form.items()
                       if name.startswith("choice-") and value in assistant.CHOICES}
            answer = dict(assistant.review(database, batch, choices), choices=choices)
        return start_batch(batch_id, request.form.get("automatic") == "yes" and unattended, answer)

    @app.post("/batches/<int:batch_id>/reparse")
    def batch_reparse(batch_id):
        batch = load_batch(batch_id)
        try:
            options = options_for(request.form)
        except ValueError:
            abort(400)
        if not normalize("word", options["language"]).key:
            abort(400)
        if json.loads(batch["options_json"]).get("describe") and not options.get("historical_anki"):
            options["describe"] = True
        identifier = str(uuid4())
        storage.save_batch(database, identifier, batch["raw"], options, batch["source_kind"],
                           confirm=False, parent_batch_id=batch_id)
        with storage.connection(database) as db:
            replacement = db.execute("SELECT id FROM batch WHERE request_id = ?", (identifier,)).fetchone()[0]
        return redirect(url_for("batch_preview", batch_id=replacement), code=303)

    @app.get("/batches/<int:batch_id>/original")
    def batch_original(batch_id):
        batch = load_batch(batch_id)
        name = f"descriptions-{batch_id}.json" if json.loads(batch["options_json"])["mode"] == "ai" else f"batch-{batch_id}.bin"
        return Response(batch["raw"], mimetype="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/process")
    def process():
        if not worker:
            registry.process_pending(database)
        wake()
        return redirect(url_for("index"), code=303)

    @app.post("/terms/<int:term_id>/ignore")
    def ignore(term_id):
        action = request.form.get("action")
        if action not in ("ignore", "restore"):
            abort(400)
        try:
            registry.set_ignored(database, term_id, action == "ignore")
        except ValueError as exc:
            try:
                term = registry.term_detail(database, term_id)
            except ValueError:
                abort(404)
            return render_template("term.html", term=term, csrf=csrf_token, error=str(exc)), 409
        return redirect(url_for("term_page", term_id=term_id), code=303)

    def in_progress():
        status = autopilot.status() if autopilot else {}
        return {"working": status.get("working", {}), "problems": status.get("problems", {})}

    @app.get("/registry")
    def registry_page():
        if autopilot and autopilot.refresh_due():
            autopilot.wake()
        # The last chosen look is kept in a cookie. Words and filters stay in the address only.
        looks = {name: request.args.get(name) or request.cookies.get("library_" + name) or value
                 for name, value in library.DEFAULTS.items()}
        looks = {name: value if value in choices else library.DEFAULTS[name] for (name, value), choices in zip(
            looks.items(), (library.VIEWS, map(str, library.SIZES), library.SORTS), strict=True)}
        chosen = {"q": request.args.get("q", "").strip()[:200], "state": request.args.get("state") or "all",
                  **{name: request.args.get(name, "")[:300] for name in ("missing", "deck", "days")}}
        try:
            found = library.search(database, chosen["q"], state=chosen["state"], missing=chosen["missing"],
                                   deck=chosen["deck"], days=chosen["days"], sort=looks["sort"], size=int(looks["size"]),
                                   page=max(0, min(request.args.get("page", 0, type=int), 1_000_000)), **in_progress())
        except ValueError:
            abort(400)
        with storage.connection(database) as db:
            decks_known = library.deck_names(db)
            anki = overview.anki_status(db, anki_reader, watch)
        active = {name: value for name, value in chosen.items() if value and (name, value) != ("state", "all")}

        def address(**changes):
            return url_for("registry_page", **{name: value for name, value in {**active, **changes}.items() if value})

        response = app.make_response(render_template(
            "registry.html", csrf=csrf_token, found=found, chosen=chosen, active=active, looks=looks, address=address,
            library=library, decks=decks_known, anki=anki, writes=bool(sender and anki_reader.allow_writes),
            busy=any(word["kind"] == "busy" for word in found["words"])))
        for name in library.DEFAULTS:
            if name in request.args:
                response.set_cookie("library_" + name, looks[name], max_age=34_560_000, path="/registry", samesite="Strict")
        return response

    @app.get("/library/<int:term_id>")
    def library_word(term_id):
        """One word for the preview: its card, where it stands and what can be done."""
        try:
            word = library.one(database, term_id, **in_progress())
        except ValueError:
            abort(404)
        return render_template("library_word.html", word=word, describe=exchange(), notes=can_change_notes(), can_record=word["open"] and can_record(word["card"], autopilot.options() if autopilot else None),
                               can_draw=bool(autopilot and autopilot.images and autopilot.images.available()),
                               can_write=can_write())

    def chosen_terms():
        terms = request.form.getlist("term", type=int)
        if not terms or len(terms) > 20_000 or any(not 0 < term <= 2**63-1 for term in terms):
            raise ValueError("Tick at least one word.")
        return list(dict.fromkeys(terms))

    @app.post("/library/add-again")
    def library_add_again():
        """New cards for words that were deleted in Anki. They are sent only after the usual confirmation."""
        added, failed = 0, None
        try:
            for term_id in chosen_terms():
                try:
                    registry.add_again(database, term_id)
                    added += 1
                except ValueError as exc:
                    failed = str(exc)
        except ValueError as exc:
            failed = str(exc)
        if added:
            wake()
        if failed and not added:
            return ({"error": failed}, 409) if wants_json() else page(error=failed, status=409)
        return {"added": added, "problem": failed} if wants_json() else redirect(url_for("index"), code=303)

    @app.post("/library/retry")
    def library_retry():
        try:
            if not autopilot:
                raise ValueError("Automatic preparation is not running.")
            cards = [draft_id for draft_id, _ in library.open_cards(database, chosen_terms())]
            if not cards:
                raise ValueError("None of these words has an open card.")
            autopilot.retry(cards)
        except ValueError as exc:
            return {"error": str(exc)}, 409
        return {"started": len(cards)}

    @app.post("/registry/language")
    def study_language():
        try:
            registry.set_study_language(database, request.form.get("language", ""))
        except ValueError as exc:
            return page(error=str(exc), status=400)
        return redirect(url_for("settings"), code=303)

    @app.post("/registry/policy")
    def matching_policy():
        try:
            registry.set_policy(database, request.form.get("policy"))
        except ValueError:
            abort(400)
        return redirect(url_for("settings"), code=303)

    @app.get("/terms/<int:term_id>")
    def term_page(term_id):
        try:
            term = registry.term_detail(database, term_id, page=max(0,min(request.args.get("page",0,type=int),1_000_000)))
        except ValueError:
            abort(404)
        return render_template("term.html", term=term, csrf=csrf_token)

    @app.post("/terms/<int:term_id>/purpose")
    def purpose(term_id):
        try:
            registry.add_purpose(database, term_id, request.form.get("purpose", ""),
                                 request.form.get("reason", ""),
                                 readd=request.form.get("readd") == "yes")
        except ValueError as exc:
            try:
                term = registry.term_detail(database, term_id)
            except ValueError:
                abort(404)
            return render_template("term.html", term=term, csrf=csrf_token, error=str(exc)), 409
        return redirect(url_for("term_page", term_id=term_id), code=303)

    @app.get("/terms/<int:term_id>/merge")
    def merge_page(term_id):
        query = request.args.get("q", "").strip()[:200]
        try:
            source = registry.term_detail(database, term_id)
            candidates = library.search(database, query, sort="az")["words"]
        except ValueError:
            abort(404)
        candidates = [item for item in candidates if item["language"] == source["language"]
                      and item["id"] != source["id"]]
        return render_template("merge.html", source=source, candidates=candidates, query=query,
                               csrf=csrf_token)

    def merge_target():
        target_id = request.form.get("target_id", type=int)
        if target_id is None or not 0 < target_id <= 2**63-1:
            raise ValueError("Invalid merge target.")
        return target_id

    @app.post("/terms/<int:term_id>/merge-preview")
    def merge_preview(term_id):
        try:
            with storage.connection(database) as db:
                preview = registry.merge_preview(db, term_id, merge_target())
        except ValueError as exc:
            return page(error=str(exc), status=409)
        return render_template("merge.html", source=preview["source"], preview=preview, csrf=csrf_token)

    @app.post("/terms/<int:term_id>/merge")
    def merge_apply(term_id):
        try:
            target_id = merge_target()
            registry.merge_terms(database, term_id, target_id, request.form.get("fingerprint", ""),
                                 request.form.get("reason", ""))
        except ValueError as exc:
            return page(error=str(exc), status=409)
        return redirect(url_for("term_page", term_id=target_id), code=303)

    @app.get("/occurrences/<int:occurrence_id>")
    def occurrence_page(occurrence_id):
        try:
            row = registry.get_occurrence(database, occurrence_id)
        except ValueError:
            abort(404)
        return render_template("occurrence.html", row=row, csrf=csrf_token)

    @app.post("/occurrences/<int:occurrence_id>/resolve")
    def occurrence_resolve(occurrence_id):
        try:
            registry.resolve_occurrence(database, occurrence_id, request.form.get("action", ""),
                                        request.form.get("reason", ""),
                                        corrected=request.form.get("corrected", ""),
                                        match_id=request.form.get("match_id", type=int),
                                        acknowledged_ids=[int(value) for value in request.form.getlist("acknowledged")]
                                        if "acknowledged" in request.form else [])
        except ValueError as exc:
            try:
                row = registry.get_occurrence(database, occurrence_id)
            except ValueError:
                abort(404)
            return render_template("occurrence.html", row=row, csrf=csrf_token, error=str(exc)), 409
        return redirect(url_for("occurrence_page", occurrence_id=occurrence_id), code=303)

    @app.post("/occurrences/<int:occurrence_id>/context")
    def occurrence_context(occurrence_id):
        values = {name: request.form.get(name, "") for name in CONTEXT_FIELDS}
        try:
            registry.edit_context(database, occurrence_id, request.form.get("context_version", ""), values)
        except ValueError as exc:
            try:
                row = registry.get_occurrence(database, occurrence_id)
            except ValueError:
                abort(404)
            return render_template("occurrence.html", row=row, csrf=csrf_token, error=str(exc),
                                   submitted_context=values), 409
        return redirect(url_for("occurrence_page", occurrence_id=occurrence_id), code=303)

    def preparation_page(state, page_number, batch_id, *, outcomes=None, error=None, status=200):
        try:
            rows = drafts.list_drafts(database, state, page_number, batch_id=batch_id)
            selections = drafts.matching_selections(database, state, batch_id=batch_id)
        except ValueError:
            abort(400)
        with storage.connection(database) as db:
            catalog = drafts.target_choices(db)
        return render_template("drafts.html", drafts=rows, state=state, csrf=csrf_token,
                               catalog=catalog, page_number=page_number, batch_id=batch_id,
                               captures=storage.capture_history(database, limit=20), outcomes=outcomes, error=error,
                               match_count=len(selections), selection_fingerprint=drafts.selection_fingerprint(selections),
                               more=len(rows) == 100), status

    @app.get("/drafts")
    def drafts_page():
        return preparation_page(request.args.get("state", "all"),
                                max(0, min(request.args.get("page", 0, type=int), 1_000_000)),
                                request.args.get("batch", type=int))

    def target_form():
        if not request.form.get("deck_id") and not request.form.get("note_type_id"):
            return {}
        target = {"deck_id": request.form.get("deck_id", ""),
                  "note_type_id": request.form.get("note_type_id", ""),
                  "mapping": {name: request.form.get(f"map_{name}", "")
                              for name in overview.CARD_PARTS}}
        return target if target["deck_id"] else drafts.without_deck(target)

    def editor(draft_id, *, error=None, submitted=None, status=200):
        try:
            with storage.connection(database) as db:
                draft = drafts.get(db, draft_id)
                catalog = drafts.target_choices(db, draft["language"])
                glossary_entries = glossary.suggestions(db, draft)
                model_entries = suggestions.for_draft(db, draft_id)
                meaning_language = overview.preferences(db)["meaning_language"]
        except ValueError:
            abort(404)
        return render_template("draft.html", draft=draft, catalog=catalog,
                               csrf=csrf_token, error=error, submitted=submitted,
                               suggestions=glossary_entries, model_suggestions=model_entries,
                               meaning_language=meaning_language,
                               editor_batch=request.args.get("batch", type=int)), status

    @app.get("/drafts/<int:draft_id>")
    def editor_page(draft_id):
        return editor(draft_id)

    @app.post("/drafts/<int:draft_id>")
    def editor_save(draft_id):
        fields = {name: request.form[name] for name in drafts.FIELDS if name in request.form}
        tags = request.form.get("tags", "").split()
        target = target_form()
        revision = request.form.get("revision", type=int)
        action = request.form.get("action", "save")
        batch_id = request.args.get("batch", type=int)
        came_from = request.form.get("back", "")
        came_from = came_from if came_from.partition("#")[0].partition("?")[0] == url_for("registry_page") else None
        try:
            if action == "reject":
                drafts.reject(database, draft_id, revision)
                return redirect(url_for("drafts_page", batch=batch_id) if batch_id else came_from or url_for("index"), code=303)
            if action == "reopen":
                drafts.reopen(database, draft_id, revision)
                return redirect(url_for("editor_page", draft_id=draft_id, batch=batch_id), code=303)
            if action == "autosave" and request.accept_mimetypes.best == "application/json":
                revision, status = drafts.update(database, draft_id, revision, fields, tags, target, autosave=True)
                return {"revision": revision, "status": status}
            if action == "done":
                with storage.connection(database) as db:
                    current = drafts.get(db, draft_id)
                    target = target or drafts.default_target(db, current["language"]) or current["target"]
                if normalize(fields["term"], current["language"]).key not in {current["key"], *current["alias_keys"]}:
                    overview.save_card(database, draft_id, revision, fields)
                    wake()
                    return redirect(came_from or url_for("index"), code=303)
            revision = drafts.update(database, draft_id, revision, fields, tags, target)
            if action == "done":
                return redirect(came_from or url_for("index", _anchor=f"card-{draft_id}"), code=303)
            if action in ("approve", "approve-next"):
                outcome = drafts.approve(database, [(draft_id, revision)])[0][1]
                if outcome != "Approved":
                    return editor(draft_id, error=outcome, status=409)
        except ValueError as exc:
            if request.accept_mimetypes.best == "application/json":
                with storage.connection(database) as db:
                    current = drafts.get(db, draft_id)
                return {"error": str(exc), "saved": current["fields"], "revision": current["revision"]}, 409
            return editor(draft_id, error=str(exc), status=409,
                          submitted={"fields": fields, "tags": tags, "target": target} if action != "reopen" else None)
        if request.accept_mimetypes.best == "application/json":
            return {"revision": revision, "status": "Saved"}
        if action == "approve-next":
            next_id = drafts.next_pending(database, draft_id, batch_id=batch_id)
            return redirect(url_for("editor_page", draft_id=next_id, batch=batch_id) if next_id else
                            url_for("drafts_page", state="approved", batch=batch_id), code=303)
        return redirect(url_for("editor_page", draft_id=draft_id, batch=batch_id), code=303)

    def selected_drafts():
        if request.form.get("scope") == "words":
            return library.open_cards(database, chosen_terms())
        if request.form.get("scope") == "matching":
            selections = drafts.matching_selections(database, request.form.get("state", "all"),
                                                    batch_id=request.form.get("batch", type=int))
            if drafts.selection_fingerprint(selections) != request.form.get("selection_fingerprint", ""):
                raise ValueError("Matching drafts or revisions changed. Review the selection again.")
            return selections
        try:
            selections = [tuple(map(int, value.split(":"))) for value in request.form.getlist("selected")]
        except ValueError:
            raise ValueError("Invalid draft selection.") from None
        if any(len(selection) != 2 or any(not 0 < value <= 2**63-1 for value in selection)
               for selection in selections):
            raise ValueError("Invalid draft selection.")
        return selections

    @app.post("/drafts/approve")
    def batch_approve():
        batch_id = request.form.get("batch", type=int)
        state = request.form.get("state", "all")
        try:
            outcomes = drafts.approve(database, selected_drafts())
        except ValueError as exc:
            return preparation_page(state, 0, batch_id, error=str(exc), status=409)
        return preparation_page(state, 0, batch_id, outcomes=outcomes)

    @app.post("/drafts/target")
    def batch_target():
        batch_id = request.form.get("batch", type=int)
        state = request.form.get("state", "all")
        try:
            target = target_form()
            outcomes = drafts.assign_target(database, selected_drafts(), target)
            if request.form.get("default_target") == "yes":
                drafts.save_default_target(database, target)
        except ValueError as exc:
            return preparation_page(state, 0, batch_id, error=str(exc), status=409)
        return preparation_page(state, 0, batch_id, outcomes=outcomes)

    @app.get("/glossary")
    def glossary_page():
        with storage.connection(database) as db:
            language = registry.study_language(db)
        return render_template("glossary.html", imports=glossary.imports(database), csrf=csrf_token,
                               language=language)

    @app.post("/drafts/glossary-preview")
    def glossary_preview_fill():
        state = request.form.get("state", "all")
        batch_id = request.form.get("batch", type=int)
        include_example = request.form.get("include_example") == "yes"
        try:
            selections = selected_drafts()
            if not selections or len(selections) > 20_000:
                raise ValueError("Select between 1 and 20,000 editable drafts.")
            proposals, skipped = glossary.preview_fill(database, selections, include_example)
        except ValueError as exc:
            return preparation_page(state, 0, batch_id, error=str(exc), status=409)
        payload = [[item["draft_id"], item["revision"], item["entry_id"]] for item in proposals]
        return render_template("glossary_preview.html", csrf=csrf_token, proposals=proposals[:100],
                               proposal_count=len(proposals), skipped=skipped[:100], skipped_count=len(skipped),
                               payload=storage.encode(payload), include_example=include_example, state=state,
                               batch_id=batch_id)

    @app.post("/drafts/glossary-fill")
    def glossary_fill():
        state = request.form.get("state", "all")
        batch_id = request.form.get("batch", type=int)
        try:
            payload = json.loads(request.form.get("proposals", "[]"))
            if (not isinstance(payload, list) or not 1 <= len(payload) <= 20_000
                    or any(not isinstance(item, list) or len(item) != 3 or
                           any(type(value) is not int or not 0 < value <= 2**63-1 for value in item)
                           for item in payload)):
                raise ValueError("Invalid glossary preview. Choose the drafts again.")
            outcomes = glossary.fill_batch(database, [tuple(item) for item in payload],
                                           request.form.get("include_example") == "yes")
        except ValueError as exc:
            return preparation_page(state, 0, batch_id, error=str(exc), status=409)
        return preparation_page(state, 0, batch_id, outcomes=outcomes)

    @app.post("/glossary")
    def glossary_upload():
        upload = request.files.get("glossary")
        source_name = request.form.get("source", "")
        language = request.form.get("language", "en")
        try:
            if not upload or not upload.filename:
                raise ValueError("Choose a UTF-8 TSV glossary.")
            glossary.import_glossary(database, upload.stream.read(glossary.MAX_GLOSSARY_BYTES + 1), source_name, language)
        except ValueError as exc:
            return render_template("glossary.html", imports=glossary.imports(database),
                                   csrf=csrf_token, error=str(exc), source_name=source_name, language=language), 400
        return redirect(url_for("glossary_page"), code=303)

    @app.post("/drafts/<int:draft_id>/suggestion")
    def suggestion(draft_id):
        try:
            glossary.apply(database, draft_id, request.form.get("revision", type=int),
                           request.form.get("entry_id", type=int), request.form.get("field", ""))
        except ValueError as exc:
            return editor(draft_id, error=str(exc), status=409)
        return redirect(url_for("editor_page", draft_id=draft_id, batch=request.args.get("batch", type=int)), code=303)

    @app.post("/drafts/<int:draft_id>/model-suggest")
    def model_suggest(draft_id):
        if not suggestion_runner:
            abort(503)
        try:
            suggestion_runner.start(draft_id, request.form.get("revision", type=int),
                                    request.form.get("field", ""), request.form.get("context", ""),
                                    request.form.get("translation_language", ""))
        except ValueError as exc:
            return editor(draft_id, error=str(exc), status=409)
        return redirect(url_for("editor_page", draft_id=draft_id, batch=request.args.get("batch", type=int)), code=303)

    @app.post("/drafts/<int:draft_id>/model-resolve")
    def model_resolve(draft_id):
        try:
            suggestions.resolve(database, draft_id, request.form.get("suggestion_id", type=int),
                                request.form.get("revision", type=int), request.form.get("action", ""))
        except ValueError as exc:
            return editor(draft_id, error=str(exc), status=409)
        return redirect(url_for("editor_page", draft_id=draft_id, batch=request.args.get("batch", type=int)), code=303)

    @app.get("/suggestions/status")
    def model_status():
        return suggestion_runner.status() if suggestion_runner else {"active": False}

    @app.get("/media/<digest>")
    def media_preview(digest):
        try:
            with storage.connection(database) as db:
                asset = media.get_asset(db, digest)
            data = media.read_bytes(database, asset)
            mime = {"wav": "audio/wav", "png": "image/png"}.get(asset["format"])
            if not mime:
                abort(404)
        except (ValueError, OSError):
            abort(404)
        return send_file(BytesIO(data), mimetype=mime, conditional=True,
                         download_name=f"{digest}.{asset['format']}")

    @app.post("/drafts/<int:draft_id>/audio")
    def audio_attach(draft_id):
        revision = request.form.get("revision", type=int)
        try:
            if request.form.get("action") == "remove":
                media.remove_audio(database, draft_id, revision)
                overview.lock_media(database, draft_id, "audio")
            else:
                upload = request.files.get("audio")
                if not upload or not upload.filename:
                    raise ValueError("Select a local PCM WAV file.")
                digest = media.store_audio(database, upload.stream.read(media.MAX_AUDIO_BYTES + 1))
                media.attach_audio(database, draft_id, revision, digest, {"source": "manual"})
        except (ValueError, OSError) as exc:
            return editor(draft_id, error=str(exc), status=409)
        return redirect(url_for("editor_page", draft_id=draft_id, batch=request.args.get("batch", type=int)), code=303)

    @app.post("/drafts/<int:draft_id>/generate-audio")
    def generate_audio(draft_id):
        if not audio_runner:
            abort(503)
        try:
            audio_runner.start([(draft_id, request.form.get("revision", type=int))],
                               spoken=request.form.get("spoken", ""),
                               rate=request.form.get("rate", 1.0, type=float))
        except ValueError as exc:
            return editor(draft_id, error=str(exc), status=409)
        return redirect(url_for("editor_page", draft_id=draft_id, batch=request.args.get("batch", type=int)), code=303)

    @app.post("/drafts/<int:draft_id>/image")
    def image_attach(draft_id):
        revision = request.form.get("revision", type=int)
        try:
            if request.form.get("action") == "remove":
                media.remove_asset(database, draft_id, revision, "image")
                drafts.drop_trial(database, draft_id)
                overview.lock_media(database, draft_id, "image")
            else:
                upload = request.files.get("image")
                if not upload or not upload.filename:
                    raise ValueError("Choose a local PNG image.")
                digest = media.store_image(database, upload.stream.read(media.MAX_AUDIO_BYTES + 1))
                media.attach_asset(database, draft_id, revision, "image", digest, {"source": "manual"})
                drafts.drop_trial(database, draft_id)
        except (ValueError, OSError) as exc:
            if wants_json():
                return {"error": str(exc)}, 409
            return editor(draft_id, error=str(exc), status=409)
        if wants_json():
            return {"saved": True}
        return redirect(url_for("editor_page", draft_id=draft_id, batch=request.args.get("batch", type=int)), code=303)

    @app.post("/drafts/<int:draft_id>/generate-image")
    def generate_image(draft_id):
        if not image_runner:
            abort(503)
        try:
            raw_seed = request.form.get("seed", "").strip()
            seed = int(raw_seed) if raw_seed else secrets.randbelow(2**32)
            image_runner.start(draft_id, request.form.get("revision", type=int),
                               request.form.get("prompt", ""), seed)
        except ValueError as exc:
            return editor(draft_id, error=str(exc), status=409)
        return redirect(url_for("editor_page", draft_id=draft_id, batch=request.args.get("batch", type=int)), code=303)

    @app.get("/images/status")
    def image_status():
        return image_runner.status() if image_runner else {"active": False}

    @app.post("/drafts/generate-audio")
    def generate_audio_batch():
        if not audio_runner:
            abort(503)
        try:
            audio_runner.start(selected_drafts())
        except ValueError as exc:
            return preparation_page(request.form.get("state", "all"), 0, request.form.get("batch", type=int),
                                    error=str(exc), status=409)
        return redirect(url_for("drafts_page", state=request.form.get("state", "all"),
                                batch=request.form.get("batch", type=int)), code=303)

    @app.post("/audio/stop")
    def audio_stop():
        if audio_runner:
            audio_runner.stop()
        return redirect(url_for("drafts_page"), code=303)

    @app.get("/audio/status")
    def audio_status():
        return audio_runner.status() if audio_runner else {"active": False}

    def export_page(error=None, outcomes=None, status=200):
        group = request.args.get("group")
        delivery_filter = request.args.get("state", "all")
        if delivery_filter not in exports.DELIVERY_FILTERS:
            abort(400)
        page_number = max(0, min(request.args.get("page", 0, type=int), 1_000_000))
        with storage.connection(database) as db:
            restore = db.execute("SELECT 1 FROM settings WHERE key='restore_review_required' AND value_json='true'").fetchone()
            groups = []
            if outcomes:
                identifiers = [identifier for _, identifier, _ in outcomes if identifier is not None]
                groups = list(dict.fromkeys(exports.delivery_row(db, identifier)["group_id"] for identifier in identifiers))
        deliveries = exports.list_deliveries(database, group, page_number, state=delivery_filter, limit=101)
        return render_template("exports.html", deliveries=deliveries[:100],
                               deck_requests=decks.list_requests(database), csrf=csrf_token,
                               error=error, outcomes=outcomes, enabled=anki_reader is not None,
                               writes=bool(runner and anki_reader.allow_writes),
                               progress=runner.status() if runner else None, restore=bool(restore),
                               groups=groups, group=group, page_number=page_number, delivery_filter=delivery_filter,
                               more=len(deliveries) > 100,
                               ready_count=len(exports.group_ready(database, group)) if group else 0), status

    @app.get("/exports")
    def exports_page():
        return export_page()

    @app.post("/exports/prepare")
    def export_prepare():
        try:
            selections = selected_drafts()
            if not selections:
                raise ValueError("Select approved drafts.")
            if anki_reader is None or not hasattr(anki_reader, "validate_notes"):
                return export_page(error="Connect a verified Anki read endpoint first.", status=503)
            outcomes = exports.prepare(database, anki_reader, selections)
        except (ValueError, AnkiReadError) as exc:
            return export_page(error=str(exc), status=409)
        return export_page(outcomes=outcomes)

    @app.post("/exports/start")
    def export_start():
        if runner is None:
            abort(503)
        try:
            if request.form.get("confirm_decks") != "yes":
                raise ValueError("Tick the box to confirm the profile and deck shown on each card. Nothing was sent.")
            if request.form.get("scope") == "group":
                ids = exports.group_ready(database, request.form.get("group", ""))
                if len(ids) != request.form.get("ready_count", type=int):
                    raise ValueError("Ready group changed. Refresh the selection.")
            else:
                ids = [int(value) for value in request.form.getlist("delivery")]
            runner.start(ids)
        except ValueError as exc:
            return export_page(error=str(exc), status=409)
        return redirect(url_for("exports_page"), code=303)

    @app.post("/exports/stop")
    def export_stop():
        if runner:
            runner.stop()
        return redirect(url_for("exports_page"), code=303)

    @app.get("/exports/status")
    def export_status():
        return runner.status() if runner else {"active": False}

    @app.post("/exports/<int:delivery_id>/resolve")
    def export_resolve(delivery_id):
        action = request.form.get("action")
        try:
            if action == "cancel":
                exports.cancel(database, delivery_id)
            elif action == "noncreation" and anki_reader is not None:
                reason = request.form.get("reason", "")
                if runner:
                    runner.reject_noncreation(delivery_id, reason)
                else:
                    exports.reject_noncreation(database, anki_reader, delivery_id, reason)
            elif action == "dismiss":
                exports.dismiss(database, delivery_id)
            elif action == "reconcile" and anki_reader is not None:
                exports.reconcile(database, anki_reader, delivery_id)
            else:
                raise ValueError("Choose an available recovery action.")
        except (ValueError, AnkiReadError) as exc:
            return export_page(error=str(exc), status=409)
        return redirect(url_for("exports_page"), code=303)

    @app.post("/exports/restore-review")
    def export_restore_review():
        if anki_reader is None:
            abort(503)
        try:
            exports.acknowledge_restore(database, anki_reader)
        except (ValueError, AnkiReadError) as exc:
            return export_page(error=str(exc), status=409)
        return redirect(url_for("exports_page"), code=303)

    @app.post("/decks/prepare")
    def deck_prepare():
        if anki_reader is None:
            abort(503)
        try:
            decks.prepare(database, anki_reader, request.form.get("name", ""))
        except (ValueError, AnkiReadError) as exc:
            return export_page(error=str(exc), status=409)
        return redirect(url_for("exports_page"), code=303)

    @app.post("/decks/<int:identifier>/resolve")
    def deck_resolve(identifier):
        action = request.form.get("action")
        try:
            if action == "cancel":
                decks.cancel(database, identifier)
            elif action == "noncreation" and anki_reader is not None:
                reason = request.form.get("reason", "")
                if runner:
                    runner.reject_noncreation(identifier, reason, deck=True)
                else:
                    decks.cancel_noncreation(database, anki_reader, identifier, reason)
            elif action == "create" and anki_reader is not None and runner:
                runner.create_deck(identifier)
            elif action == "reconcile" and anki_reader is not None:
                decks.reconcile(database, anki_reader, identifier)
            else:
                raise ValueError("Choose an available deck action.")
        except (ValueError, AnkiReadError) as exc:
            return export_page(error=str(exc), status=409)
        return redirect(url_for("exports_page"), code=303)

    def anki_page(error=None, status=200):
        follow_profile()
        page_number = max(0, min(request.args.get("page", 0, type=int), 1_000_000))
        with storage.connection(database) as db:
            binding = sync.get_binding(db)
            scan = sync.latest_scan(db)
        current = bool(scan and binding and scan["state"] == "complete" and
                       scan["config_revision"] == binding["revision"])
        coverage = scan["coverage"] if current else {}
        details = coverage.get("issue_details", {})
        issues = sorted(coverage.get("issues", {}).items())
        resolutions = sorted(binding["note_resolutions"].items()) if binding else []
        start = 100 * page_number
        profile_state = watch.state(binding) if watch else "off"
        return render_template("anki.html", open_profile=watch.open if profile_state == "other" else None,
                               profile_state=profile_state, connect_error=watch.problem if watch else None, csrf=csrf_token, binding=binding,
                               enabled=anki_reader is not None, catalog=None,
                               error=error, scan=scan, current_scan=current, issue_details=details,
                               issues=issues[start:start+100], resolutions=resolutions[start:start+100],
                               active_resolutions=coverage.get("note_resolutions", {}),
                               review_page=page_number, review_more=max(len(issues),len(resolutions)) > start+100), status

    @app.get("/anki")
    def anki_settings():
        return anki_page()

    def mapping_page(snapshot, binding, default_language, *, proposed=None, projection=None,
                     replace_source=False, error=None, status=200):
        grouped = {type_id: [] for type_id in snapshot.note_types}
        for note in snapshot.notes.values():
            grouped[note["noteType"]["id"]].append(note)
        catalog = [{"id": type_id, "name": note_type["name"], "kind": note_type["kind"],
                    "fields": note_type["fields"], "count": len(grouped[type_id]),
                    "sample": grouped[type_id][0]["fields"] if grouped[type_id] else {}}
                   for type_id, note_type in snapshot.note_types.items()]
        with storage.connection(database) as db:
            same = binding and binding["profile"] == snapshot.profile
            guess = overview.guess_setup(snapshot, default_language, overview.destination(db)["target"] if same else {})
        return render_template("anki.html", csrf=csrf_token, binding=binding, enabled=True, guess=guess,
                               catalog=catalog, profile=snapshot.profile, same_profile=same,
                               deck_catalog=snapshot.decks.values(),
                               default_language=default_language, proposed=proposed, projection=projection,
                               replace_source=replace_source, error=error), status

    @app.post("/anki/notes/<note_id>/resolve")
    def anki_note_resolution(note_id):
        try:
            binding = sync.set_note_resolution(database, note_id, request.form.get("action", ""),
                                               request.form.get("revision", type=int),
                                               request.form.get("scan_id", type=int),
                                               term=request.form.get("term", ""), reason=request.form.get("reason", ""))
        except ValueError as exc:
            return anki_page(error=str(exc), status=409)
        return refresh_note_review(binding)

    @app.post("/anki/notes/exclude")
    def anki_note_exclusions():
        try:
            binding = sync.set_note_resolutions(database, request.form.getlist("note_id"), "exclude",
                                                request.form.get("revision", type=int),
                                                request.form.get("scan_id", type=int),
                                                reason=request.form.get("reason", ""))
        except ValueError as exc:
            return anki_page(error=str(exc), status=409)
        return refresh_note_review(binding)

    def refresh_note_review(binding):
        if anki_reader is not None:
            try:
                sync.refresh(database, anki_reader, expected_binding=binding)
            except (ValueError, AnkiReadError):
                return anki_page(error="Note review saved. Refresh Anki to verify the updated coverage.", status=409)
        return redirect(url_for("anki_settings"), code=303)

    @app.post("/anki/notes/skip-unreadable")
    def anki_skip_unreadable():
        """One answer for every note whose word field is empty or unclear."""
        with storage.connection(database) as db:
            binding, scan = sync.get_binding(db), sync.latest_scan(db)
        details = scan["coverage"].get("issue_details", {}) if scan else {}
        identifiers = [key for key, detail in details.items() if detail.get("fingerprint")]
        if not identifiers:
            return anki_page(error="These notes need a word field. Choose one below.", status=409)
        try:
            sync.set_note_resolutions(database, identifiers, "exclude", binding["revision"], scan["id"],
                                      reason="Skipped from duplicate checks in one step.", limit=len(identifiers))
        except ValueError as exc:
            return anki_page(error=str(exc), status=409)
        wake(refresh=True)
        return redirect(url_for("index"), code=303)

    @app.post("/anki/preview")
    def anki_preview():
        if anki_reader is None:
            abort(503)
        profile = request.form.get("profile", "").strip()
        with storage.connection(database) as db:
            binding = sync.get_binding(db)
            default_language = registry.study_language(db)
        try:
            snapshot = anki_reader.read_snapshot(profile)
        except AnkiReadError as exc:
            return anki_page(error=f"Could not read Anki. {exc}", status=503)
        return mapping_page(snapshot, binding, default_language)

    @app.post("/anki/mapping")
    def anki_mapping():
        if anki_reader is None:
            abort(503)
        profile = request.form.get("profile", "").strip()
        replace_source = request.form.get("replace_source") == "yes"
        mappings = {}
        for key, value in request.form.items():
            if key.startswith("field_"):
                type_id = key.removeprefix("field_")
                if value == "__exclude__":
                    mappings[type_id] = {"exclude": True}
                elif value:
                    mappings[type_id] = {"field": value,
                                         "language": request.form.get(f"language_{type_id}", "en"),
                                         "mode": request.form.get(f"mode_{type_id}", "text")}
        try:
            snapshot = anki_reader.read_snapshot(profile)
            note_type_id = request.form.get("note_type_id", "")
            if note_type_id in snapshot.note_types and not mappings.get(note_type_id, {}).get("field"):
                # New cards go here, so the app must know its word field and compare against it.
                mappings[note_type_id] = {
                    "field": overview.guess_fields(snapshot.note_types[note_type_id])["term"], "mode": "text",
                    "language": request.form.get(f"language_{note_type_id}", "en")}
            mappings = sync.clean_mappings(mappings)
            for type_id, mapping in mappings.items():
                note_type = snapshot.note_types.get(type_id)
                if not note_type or (not mapping.get("exclude") and mapping["field"] not in
                                     {field["name"] for field in note_type["fields"]}):
                    raise ValueError("A mapped note type or field changed. Preview the collection again.")
            included = None
            if request.form.get("scope_enabled") == "yes":
                included = sync.expand_scope(snapshot, request.form.getlist("scope_deck"),
                                             request.form.get("scope_children") == "yes")
            if request.form.get("action") == "preview":
                with storage.connection(database) as db:
                    previous = sync.get_binding(db)
                    default_language = registry.study_language(db)
                proposed = {"profile": profile, "mappings": mappings, "included_decks": included,
                            "note_resolutions": previous["note_resolutions"] if previous and
                            previous["profile"] == profile and not replace_source else {}}
                entries, excluded, issues, outside, unknown, _, resolutions = sync.stage(snapshot, proposed)
                per_type = {identifier: {"mapped": 0, "unresolved": 0, "excluded": 0, "samples": []}
                            for identifier in snapshot.note_types}
                for identity, raw, type_id, _ in entries.values():
                    summary = per_type[type_id]
                    summary["mapped"] += 1
                    if len(summary["samples"]) < 3:
                        summary["samples"].append({"raw": raw[:512], "term": identity.display[:512]})
                for note_id in issues:
                    per_type[snapshot.notes[note_id]["noteType"]["id"]]["unresolved"] += 1
                for note_id in excluded:
                    per_type[snapshot.notes[note_id]["noteType"]["id"]]["excluded"] += 1
                projection = {"mapped": len(entries), "excluded": len(excluded), "unresolved": len(issues),
                              "outside": len(outside), "unknown": len(unknown), "reviewed": len(resolutions),
                              "types": per_type}
                return mapping_page(snapshot, previous, default_language, proposed=proposed,
                                    projection=projection, replace_source=replace_source)
            binding = sync.bind(database, profile, mappings, replace_source=replace_source,
                                included_decks=included, expected_revision=request.form.get("binding_revision", type=int))
            sync.refresh(database, anki_reader, snapshot=snapshot, expected_binding=binding)
            if note_type_id:
                overview.set_destination(database, {
                    "note_type_id": note_type_id,
                    "mapping": {"term": mappings.get(note_type_id, {}).get("field", ""),
                                **{part: request.form.get(f"{part}_{note_type_id}", "")
                                   for part in overview.CARD_PARTS if part != "term"}}})
        except (ValueError, AnkiReadError) as exc:
            return anki_page(error=str(exc), status=409)
        wake()
        return redirect(url_for("index"), code=303)

    @app.post("/anki/refresh")
    def anki_refresh():
        if anki_reader is None:
            abort(503)
        try:
            confirmed_count = request.form.get("confirmed_count", type=int)
            if confirmed_count is not None:
                with storage.connection(database) as db:
                    previous = sync.latest_scan(db)
                if (not previous or previous["state"] != "failed"
                        or previous["coverage"].get("observed_count") != confirmed_count):
                    raise ValueError("Refresh the collection and review its count first.")
            sync.refresh(database, anki_reader, confirmed_count=confirmed_count)
        except (ValueError, AnkiReadError):
            return page(error="Refresh failed. Previous evidence is preserved.", status=409)
        return redirect(url_for("index"), code=303)

    @app.get("/health")
    def health():
        try:
            with storage.connection(database) as db:
                db.execute("SELECT count(*) FROM batch").fetchone()
        except sqlite3.Error:
            return {"status": "unavailable"}, 503
        return {"status": "ready"}

    return app


def main():
    def terminate(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    directory = Path("/data")
    with storage.exclusive_writer(directory):
        database = directory / "registry.sqlite3"
        storage.initialize(database)
        sync.recover_interrupted(database)
        exports.recover_interrupted(database)
        reuse.tidy(database)
        worker = registry.CaptureWorker(database)
        # These explicit, non-secret settings are supplied to the application
        # by the operator. The default installation never opens Anki.
        mode = os.environ.get("VOCAB_ANKI_MODE", "disabled")
        host = os.environ.get("VOCAB_ANKI_HOST", "host.docker.internal")
        allow_media = os.environ.get("VOCAB_ANKI_MEDIA", "disabled") == "enabled"
        provider_messages = {}
        if mode not in ("disabled", "read", "write") or host not in ("host.docker.internal", "127.0.0.1"):
            provider_messages["anki"] = "Invalid Anki connection configuration. Use a local host and a supported mode."
            mode = "disabled"
        reader = None
        if mode != "disabled":
            try:
                reader = AnkiDeliveryClient(lambda payload: post_local(host, 8765, payload),
                                            allow_writes=mode == "write", allow_media=allow_media,
                                            test_profile=os.environ.get("VOCAB_ANKI_TEST_PROFILE") or None,
                                            test_sentinel=os.environ.get("VOCAB_ANKI_TEST_SENTINEL") or None)
            except ValueError:
                provider_messages["anki"] = "Anki disposable profile and sentinel configuration is incomplete."
        runner = exports.ExportRunner(database, reader) if reader and mode == "write" else None
        anki_lock = Lock()
        sender = Sender(database, reader, runner, anki_lock) if runner else None
        heavy_gate = Lock()
        audio_runner = None
        suggestion_runner = None
        image_runner = None
        piper_model = os.environ.get("VOCAB_PIPER_MODEL")
        espeak_voice = os.environ.get("VOCAB_ESPEAK_VOICE")
        kokoro_voice = os.environ.get("VOCAB_KOKORO_VOICE")
        if sum(bool(value) for value in (piper_model, espeak_voice, kokoro_voice)) > 1:
            provider_messages["audio"] = "Choose one pronunciation provider."
        elif kokoro_voice:
            try:
                provider = tts.KokoroProvider(Path("/models"), kokoro_voice)
                audio_runner = tts.AudioRunner(database, provider, heavy_gate)
            except ValueError as exc:
                provider_messages["audio"] = str(exc)
            except (OSError, ImportError):
                provider_messages["audio"] = "Local Kokoro configuration is unavailable."
        elif espeak_voice:
            try:
                provider = tts.EspeakProvider(espeak_voice, os.environ.get("VOCAB_ESPEAK_LANGUAGE", "en"),
                                              os.environ.get("VOCAB_ESPEAK_REVISION", ""))
                audio_runner = tts.AudioRunner(database, provider, heavy_gate)
            except ValueError as exc:
                provider_messages["audio"] = str(exc)
            except OSError:
                provider_messages["audio"] = "Local eSpeak configuration is unavailable."
        elif piper_model:
            try:
                provider = tts.PiperProvider(Path("/models"), piper_model,
                                             os.environ.get("VOCAB_PIPER_LANGUAGE", "en"))
                audio_runner = tts.AudioRunner(database, provider, heavy_gate)
            except ValueError as exc:
                provider_messages["audio"] = str(exc)
            except (OSError, ImportError):
                provider_messages["audio"] = "Local Piper configuration is unavailable."
        model_name = os.environ.get("VOCAB_DMR_MODEL")
        try:
            model_host = os.environ.get("VOCAB_DMR_HOST", "model-runner.docker.internal")
            if model_host not in ("model-runner.docker.internal", "127.0.0.1"):
                raise ValueError("Local Model Runner host required.")
            def ask_model(method, path, payload):
                return suggestions.local_request(model_host, method, path, payload)
            provider = (suggestions.ModelRunnerProvider(model_name, os.environ.get("VOCAB_DMR_REVISION", ""), ask_model)
                        if model_name else suggestions.InstalledModel(ask_model))
            suggestion_runner = suggestions.SuggestionRunner(database, provider, heavy_gate)
        except ValueError as exc:
            provider_messages["model"] = str(exc)
        image_model = os.environ.get("VOCAB_DRAW_THINGS_MODEL")
        if image_model and os.environ.get("VOCAB_DRAW_THINGS_LOCAL") == "verified":
            try:
                image_host = os.environ.get("VOCAB_DRAW_THINGS_HOST", "host.docker.internal")
                if image_host not in ("host.docker.internal", "127.0.0.1"):
                    raise ValueError("Local image engine required.")
                provider = illustration.DrawThingsProvider(
                    image_model, os.environ.get("VOCAB_DRAW_THINGS_REVISION", ""),
                    os.environ.get("VOCAB_DRAW_THINGS_SAMPLER", ""),
                    int(os.environ.get("VOCAB_DRAW_THINGS_STEPS", "12")),
                    float(os.environ.get("VOCAB_DRAW_THINGS_GUIDANCE", "4")),
                    lambda payload: illustration.local_image_request(image_host, payload))
                image_runner = illustration.ImageRunner(database, provider, heavy_gate)
            except ValueError:
                provider_messages["image"] = "Local image configuration is invalid. Review the checkpoint and generation settings."
        elif image_model:
            provider_messages["image"] = "Verify the local Draw Things endpoint before enabling generation."
        autopilot = Autopilot(database, reader, audio_runner,
                              suggestion_runner.provider if suggestion_runner else None, heavy_gate, anki_lock,
                              illustration.InstalledImages(
                                  lambda payload=None: illustration.local_image_request(host, payload)))
        if sender:
            sender.on_done = autopilot.wake
        autopilot.start()
        try:
            bind_host = os.environ.get("VOCAB_BIND_HOST", "0.0.0.0")
            if bind_host not in ("0.0.0.0", "127.0.0.1"):
                raise ValueError("Invalid local UI listener.")
            serve(create_app(database, worker, reader, runner, audio_runner, suggestion_runner, image_runner,
                             provider_messages, autopilot, sender),
                  host=bind_host, port=8787,
                  threads=4, max_request_body_size=6 * 1024 * 1024)
        finally:
            autopilot.close()
            if sender:
                sender.close()
            if runner:
                runner.close()
            if audio_runner:
                audio_runner.close()
            if suggestion_runner:
                suggestion_runner.close()
            if image_runner:
                image_runner.close()
            worker.close()


if __name__ == "__main__":
    main()
