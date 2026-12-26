"""Background preparation. It fills only blank fields. Nothing reaches Anki unless the learner confirmed it."""

from contextlib import nullcontext
from datetime import datetime
from functools import partial
from random import randrange
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic

from . import (confirmation, decks, describer, drafts, exports, glossary, media, overview, phonetics, profiles, reuse, storage,
               suggestions, sync)
from .anki import AnkiProfileMismatch, AnkiReadError
from .parsing import MAX_PROMPT
from .speech_errors import SpeechEngineError
from .tts import KokoroProvider

REFRESH_SECONDS = 600
CHUNK = 3
SLOW_SECONDS = 12
STAGES = {"text": "Writing the card", "ipa": "Recording audio", "audio": "Recording audio", "image": "Drawing a picture"}


class Autopilot:
    def __init__(self, database, reader=None, audio_runner=None, model=None, heavy_gate=None, anki_lock=None,
                 images=None, pronounce=phonetics.pronounce):
        self.database, self.reader, self.audio_runner, self.model = database, reader, audio_runner, model
        self.images, self.pronounce = images, pronounce
        self.heavy_gate = heavy_gate or Lock()
        self.anki_lock = anki_lock or Lock()
        self.watch = profiles.ProfileWatch(database, reader, self.anki_lock) if reader else None
        self.signal, self.stopping, self.force_refresh = Event(), Event(), Event()
        self.message = None
        self.problem = None
        self.failed = {}
        self.redo = {}
        self.asked = set()  # Cards to look at even if they are not among the newest.
        self.working = {}
        self.skip_audio = False
        self.checking_since = None
        self.thread = None
        self.automatic = None  # Automatic export, once a sender exists.

    def start(self):
        self.thread = Thread(target=self.run, name="autopilot", daemon=True)
        self.thread.start()
        self.wake()

    def wake(self, *, refresh=False, retry=False):
        if refresh:
            self.force_refresh.set()
        if retry:
            self.failed.clear()
        self.signal.set()

    def ask_again(self, draft_id, part):
        """The learner wants another version of one part. The old one stays until a new one is ready."""
        with storage.connection(self.database) as db:
            draft = drafts.get(db, draft_id)
        if part not in ("answer", "example", "image", "audio") or draft["state"] not in ("draft", "approved"):
            raise ValueError("This part can't be made again.")
        if part == "audio" and not self.slots(draft, self.options(), again=True):
            raise ValueError("The recordings are already up to date. Open more options to change what is said."
                             if self.audio_runner else "No voice is set up.")
        if part == "image" and not (self.images and self.images.available()):
            raise ValueError("The picture engine is not running.")
        if part in ("answer", "example") and not (self.model and self.model.available()):
            raise ValueError("No local AI model is installed.")
        if part == "image" and drafts.shown_picture(draft):
            drafts.try_picture(self.database, draft_id)
            return self.wake()
        self.redo[(draft_id, part)] = draft["fields"].get(part, "")
        self.forget_failures({draft_id})
        self.wake()

    def retry(self, ids):
        """Try the missing parts of these cards again, also of cards that are too old for the regular round."""
        self.asked.update(ids)
        self.forget_failures(set(ids))
        self.wake()

    def outdated(self, draft):
        """Generated parts of an unapproved card that were made with older settings."""
        if draft["state"] != "draft" or reuse.COPY in draft["field_meta"]:
            return []
        meta = draft["field_meta"]
        parts = [name for name in ("answer", "example") if self.model and self.model.available()
                 and meta.get(name, {}).get("source") == "local-model"
                 and meta[name].get("style") != suggestions.CARD_STYLE]
        for asset in draft["assets"]:
            provider = self.images if asset["slot"] == "image" else self.audio_runner and self.audio_runner.provider
            if (asset["provenance"].get("source") == "generated" and not asset["stale"] and asset["recipe"]
                    and hasattr(provider, "current") and not provider.current(asset["recipe"])
                    and (asset["slot"] != "image" or provider.available())):
                parts.append(asset["slot"])
        return parts

    def remake(self):
        """Make only the outdated generated parts again. Typed text, own files and approved cards stay."""
        for draft in overview.open_drafts(self.database, overview.PREPARE_LIMIT):
            parts = self.outdated(draft)
            if not parts:
                continue
            with storage.connection(self.database) as db:
                db.execute("BEGIN IMMEDIATE")
                now = drafts.get(db, draft["id"])
                if now["revision"] != draft["revision"]:
                    continue
                meta = now["field_meta"]
                if "image" in parts and "image" in meta:
                    meta["image"].pop("prompt_for", None)  # Describe the picture again too.
                db.execute("""UPDATE draft_asset SET stale=1 WHERE draft_id=?
                              AND slot IN (SELECT value FROM json_each(?))""", (draft["id"], storage.encode(parts)))
                db.execute("UPDATE draft SET field_meta_json=?,revision=revision+1,updated_at=? WHERE id=?",
                           (storage.encode(meta), storage.now(), draft["id"]))
            for part in ("answer", "example"):
                if part in parts:
                    self.redo[(draft["id"], part)] = draft["fields"][part]
        self.wake(retry=True)

    def status(self):
        problems = {}
        for (draft_id, step, _), reason in list(self.failed.items()):
            problems[draft_id] = {"text": "Text", "ipa": "Pronunciation", "audio": "Audio",
                                  "image": "Picture"}[step] + " failed. " + reason
        since = self.checking_since
        return {"slow": since is not None and monotonic() - since > SLOW_SECONDS, "busy": bool(self.thread) and (self.message is not None or self.signal.is_set()),
                "message": self.message, "problem": self.problem, "working": dict(self.working), "problems": problems}

    def run(self):
        while not self.stopping.is_set():
            self.signal.wait(self.automatic.pause() if self.automatic else None)
            if self.stopping.is_set():
                break
            self.message = "Checking your words"
            self.signal.clear()
            try:
                self.cycle()
            except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
                self.problem = f"Automatic preparation stopped ({type(exc).__name__}). Your words are saved."
            finally:
                self.message = None
                self.working = {}

    def cycle(self):
        self.problem = None
        self.skip_audio = False
        self.wait_for_captures()
        self.refresh_anki()
        self.fill_from_glossary()
        while not self.interrupted():
            self.finish_trials()
            promised = set(self.automatic.draft_ids()) if self.automatic else set()
            asked = set(self.asked)
            wanted = promised | asked | {draft_id for draft_id, _ in list(self.redo)}
            queue = [(draft, steps) for draft in self.to_prepare(wanted) if (steps := self.steps(draft))]
            if not queue:
                self.asked -= asked
                self.report_missing_pictures()
                if self.automatic:
                    self.automatic.advance()
                return
            queue.sort(key=lambda item: (not any(key[0] == item[0]["id"] for key in self.redo),
                                         item[0]["id"] not in promised))
            self.working = {draft["id"]: "Waiting" for draft, _ in queue}
            self.message = f"Generating cards · {len(queue)} to go"
            self.prepare([draft["id"] for draft, _ in queue[:CHUNK]])

    def to_prepare(self, wanted):
        newest = overview.open_drafts(self.database, overview.PREPARE_LIMIT)
        older = wanted - {draft["id"] for draft in newest}
        return newest + (overview.open_drafts(self.database, None, ids=older) if older else [])

    def ready(self):
        """Every finished card, also those that do not fit on the page."""
        return [(draft["id"], draft["revision"]) for draft in overview.open_drafts(self.database, None)
                if draft["kind"] == "ready" and draft["id"] not in self.working
                and not self.steps(draft) and not describer.waiting(draft)]

    def report_missing_pictures(self):
        """A picture engine that stops must not leave cards silently incomplete."""
        if not self.images or not self.images.seen or self.images.available() or not self.options()["auto_image"]:
            return
        waiting = [draft for draft in overview.open_drafts(self.database, overview.PREPARE_LIMIT)
                   if draft["field_meta"].get("image", {}).get("prompt")
                   and not draft["field_meta"]["image"].get("manual_lock")
                   and not any(asset["slot"] == "image" for asset in draft["assets"])]
        if waiting and not self.problem:
            self.problem = ("The picture engine stopped, so some cards have no picture. "
                            "Run ./vocab start and try again, or add them as they are.")

    def interrupted(self):
        return self.stopping.is_set() or self.signal.is_set()

    def wait_for_captures(self):
        deadline = monotonic() + 60
        while monotonic() < deadline and not self.stopping.is_set():
            with storage.connection(self.database) as db:
                if not db.execute("""SELECT 1 FROM batch WHERE state IN ('saved','processing')
                                     AND confirmed_at IS NOT NULL LIMIT 1""").fetchone():
                    return
            self.stopping.wait(0.1)

    def refresh_due(self):
        if self.reader is None:
            return False
        with storage.connection(self.database) as db:
            binding, scan = sync.get_binding(db), sync.latest_scan(db)
        if not binding or not scan or scan["config_revision"] != binding["revision"]:
            return bool(binding)
        age = datetime.fromisoformat(storage.now()) - datetime.fromisoformat(scan["started_at"])
        return self.force_refresh.is_set() or age.total_seconds() >= REFRESH_SECONDS

    def refresh_anki(self):
        if not self.refresh_due():
            return
        self.message = "Checking what you already have in Anki"
        self.checking_since = monotonic()
        try:
            self.watch.check()
            with storage.connection(self.database) as db:
                if self.watch.state(sync.get_binding(db)) == "other":
                    return  # Another profile is open. The page offers to set it up.
            if not self.anki_lock.acquire(blocking=False):
                return
            try:
                self.force_refresh.clear()
                sync.refresh(self.database, self.reader, on_read=partial(exports.recheck, self.database, self.reader))
            except (AnkiReadError, ValueError):
                pass  # The failed scan is recorded and shown. Earlier evidence stays.
            finally:
                self.anki_lock.release()
        finally:
            self.checking_since = None

    def fill_from_glossary(self):
        blank = [(draft["id"], draft["revision"]) for draft in overview.open_drafts(self.database, overview.PREPARE_LIMIT)
                 if draft["kind"] == "meaning"]
        proposals, _ = glossary.preview_fill(self.database, blank, True)
        glossary.fill_batch(self.database, [(item["draft_id"], item["revision"], item["entry_id"])
                                            for item in proposals], True)

    # What a card still needs. Everything is worked out from saved data, so a restart continues.

    def options(self):
        with storage.connection(self.database) as db:
            return overview.preferences(db)

    def media_blocked(self):
        return self.reader is not None and self.reader.allow_writes and not self.reader.allow_media

    def key(self, draft, step):
        fields = draft["fields"]
        described = draft["field_meta"].get("image", {}).get("prompt", "") if step == "image" else ""
        return draft["id"], step, "|".join(fields[name] for name in {
            "text": ("term",), "ipa": ("term",), "audio": ("term", "answer", "example"),
            "image": ("term", "answer")}[step]) + described

    def sounds_different(self, draft, field, recipe):
        """Whether a new recording of this text would differ from the one with this recipe."""
        try:
            now = self.audio_runner.provider.recipe(draft, draft["fields"][field], 1.0)
        except ValueError:
            return False
        return now != {key: value for key, value in (recipe or {}).items() if key != "format"}

    def slots(self, draft, wanted, again=False):
        """Recordings that are missing or no longer match their text. Again means that the learner asked for new ones."""
        again = again or (draft["id"], "audio") in self.redo
        if not self.audio_runner or not (wanted["auto_audio"] or again) or self.media_blocked():
            return []
        assets = {asset["slot"]: asset for asset in draft["assets"]}
        translated = wanted["meaning_language"] and not draft["language"].startswith(wanted["meaning_language"])
        result = []
        for slot, field in drafts.SPOKEN.items():
            asset = assets.get(slot)
            own = asset and asset["provenance"].get("source") != "generated"
            locked = not again and draft["field_meta"].get(slot, {}).get("manual_lock")
            due = not asset or asset["stale"] or (again and self.sounds_different(draft, field, asset["recipe"]))
            if (draft["fields"][field].strip() and not locked and not own and due and not (slot == "audio_meaning" and translated)):
                result.append(slot)
        return result

    def wants_picture(self, wanted, pictures=False):
        return bool(self.images and wanted["auto_image"] and not self.media_blocked()
                    and (pictures or self.images.available()))

    def steps(self, draft):
        if describer.unwritten_card(draft):
            return []  # The chosen AI provider writes this card. The local AI must not be faster.
        return [step for step in self.needs(draft) if self.key(draft, step) not in self.failed
                and not (step == "audio" and self.skip_audio)]

    def forget_failures(self, ids):
        self.failed = {key: value for key, value in self.failed.items() if key[0] not in ids}

    def needs(self, draft, *, pictures=False):
        """Parts that are still missing, also those that failed. With pictures, a stopped picture engine counts too."""
        if draft["kind"] not in ("ready", "meaning", "media"):
            return []
        if describer.unwritten_card(draft):
            return [describer.KEY]
        if (reuse.COPY in draft["field_meta"] and draft["kind"] == "ready" and draft["id"] not in self.asked
                and not any(draft_id == draft["id"] for draft_id, _ in list(self.redo))):
            return []  # It was finished when it was exported the first time.
        wanted, fields, meta = self.options(), draft["fields"], draft["field_meta"]
        steps = []
        redo = {part for draft_id, part in self.redo if draft_id == draft["id"]}
        image = next((asset for asset in draft["assets"] if asset["slot"] == "image"), None)
        picture = meta.get("image", {})
        fixed = drafts.fixed_prompt(meta)
        own_image = image and image["provenance"].get("source") != "generated"
        picture_open = (self.wants_picture(wanted, pictures) and not own_image and not picture.get("manual_lock")
                        and (not image or image["stale"]))
        if self.model and self.model.available():
            blank = wanted["auto_meaning"] and any(
                not fields[name].strip() and not meta.get(name, {}).get("manual_lock") for name in ("answer", "example"))
            undescribed = (wanted["auto_meaning"] and picture_open and not fixed and fields["answer"].strip()
                           and picture.get("prompt_for") != fields["answer"])
            if blank or undescribed or redo & {"answer", "example"}:
                steps.append("text")
        if (self.audio_runner and isinstance(self.audio_runner.provider, KokoroProvider) or
                self.pronounce is not phonetics.pronounce):
            if not fields["ipa"].strip() and not meta.get("ipa", {}).get("manual_lock") and draft["language"].startswith("en"):
                steps.append("ipa")
        if self.slots(draft, wanted):
            steps.append("audio")
        if "image" in redo or (picture_open and picture.get("prompt")
                                 and (fixed or picture.get("prompt_for") == fields["answer"])):
            steps.append("image")
        return steps

    def fail(self, draft, step, reason):
        self.failed[self.key(draft, step)] = str(reason)

    def current(self, ids):
        return overview.open_drafts(self.database, None, ids=ids)

    def prepare(self, ids):
        for step, work in (("text", self.write_text), ("ipa", self.write_ipa),
                           ("audio", self.record_audio), ("image", self.draw)):
            selected = [draft for draft in self.current(ids) if step in self.steps(draft)]
            for draft in selected:
                self.working[draft["id"]] = STAGES[step]
            if selected and not self.stopping.is_set():
                work(selected)
            if self.signal.is_set():
                return  # Something changed. Start again from what is saved.
        for identifier in ids:
            self.working.pop(identifier, None)

    def write_text(self, selected):
        language = self.options()["meaning_language"]
        for draft in selected:
            if self.stopping.is_set():
                return
            parts = [part for part in ("answer", "example") if (draft["id"], part) in self.redo]
            replace = {part: self.redo[(draft["id"], part)] for part in parts}
            blank_meaning = not draft["fields"]["answer"].strip() or "answer" in replace
            request = draft
            if blank_meaning:
                request = dict(draft, fields=dict(draft["fields"], answer=""))
            if "example" in replace:
                request = dict(request, fields=dict(request["fields"], example=""))
            translated = language if language and not draft["language"].startswith(language) else ""
            try:
                with self.heavy_gate:
                    written = self.model.write(request, translated, " ".join(replace.values()))
                changed = suggestions.apply_card(self.database, draft["id"], written, self.model.model, replace=replace)
                if not changed:
                    self.fail(draft, "text", "The local AI had nothing new to add.")
            except ValueError as exc:
                self.fail(draft, "text", exc)
            for part in parts:
                self.redo.pop((draft["id"], part), None)

    def write_ipa(self, selected):
        try:
            values = self.pronounce([draft["fields"]["term"] for draft in selected])
        except ValueError as exc:
            for draft in selected:
                self.fail(draft, "ipa", exc)
            return
        for draft, value in zip(selected, values, strict=True):
            with storage.connection(self.database) as db:
                brackets = overview.preferences(db)["ipa_brackets"]
            if not value or not overview.fill_ipa(self.database, draft["id"], draft["fields"]["term"],
                                                  brackets[0] + value + brackets[-1]):
                self.fail(draft, "ipa", "Type it yourself.")

    def record_audio(self, selected):
        provider, wanted = self.audio_runner.provider, self.options()
        with self.heavy_gate, (provider.batch() if isinstance(provider, KokoroProvider) else nullcontext()):
            for draft in selected:
                for slot in self.slots(draft, wanted):
                    if self.stopping.is_set():
                        return
                    try:
                        with storage.connection(self.database) as db:
                            now = drafts.get(db, draft["id"])
                        text = now["fields"][drafts.SPOKEN[slot]]
                        if text != draft["fields"][drafts.SPOKEN[slot]]:
                            break  # Edited meanwhile. The next round records the new text.
                        media.generate_audio(self.database, draft["id"], now["revision"],
                                             provider.recipe(now, text, 1.0), provider, slot)
                    except SpeechEngineError as exc:
                        self.skip_audio = True
                        self.problem = f"Audio could not be recorded. {exc}"
                        self.fail(draft, "audio", exc)
                        return
                    except ValueError as exc:
                        if not str(exc).startswith("Draft changed"):
                            self.fail(draft, "audio", exc)
                self.redo.pop((draft["id"], "audio"), None)

    def draw(self, selected):
        for draft in selected:
            if self.stopping.is_set():
                return
            again = self.redo.pop((draft["id"], "image"), None) is not None
            picture = draft["field_meta"].get("image", {})
            prompt = picture.get("prompt") or draft["fields"]["term"]
            try:
                recipe = self.images.recipe(prompt[:MAX_PROMPT], randrange(2**32) if again else 7)
                with self.heavy_gate:
                    with storage.connection(self.database) as db:
                        now = drafts.get(db, draft["id"])
                    if now["fields"]["answer"] == draft["fields"]["answer"]:
                        overview.keep_revision(self.database, draft["id"], partial(self.attach_picture, draft, recipe))
            except ValueError as exc:
                self.fail(draft, "image", exc)

    def finish_trials(self):
        """New versions that the learner asked for come first. Each waits beside the current card."""
        work = {"image": self.draw_trial, "text": self.adapt_trial, "audio": self.record_trial}
        for draft in drafts.waiting_trials(self.database):
            while (step := drafts.trial_step(draft)) and not (step == "image" and not self.images):
                self.message, self.working = "Making a new version", {draft["id"]: STAGES[step]}
                change = work[step](draft, drafts.trial_of(draft))
                if self.stopping.is_set():
                    return
                drafts.finish_trial(self.database, draft["id"], drafts.trial_of(draft)["id"], change)
                with storage.connection(self.database) as db:
                    draft = drafts.get(db, draft["id"])
        self.working = {}

    def draw_trial(self, draft, trial):
        try:
            with self.heavy_gate:
                digest, recipe_key = media.draw_image(
                    self.database, self.images.recipe(trial["prompt"][:MAX_PROMPT], trial["seed"]), self.images)
            result = {"digest": digest, "recipe_key": recipe_key}
        except ValueError as exc:
            result = {"error": str(exc)}
        return lambda _, now: now.update(result)

    def adapt_trial(self, draft, trial):
        """The local AI writes an example for a description that the learner changed."""
        try:
            if not self.model:
                raise ValueError("No local AI model is installed.")
            with self.heavy_gate:
                shown = dict(draft, fields={**draft["fields"], **trial.get("text", {})})
                written = self.model.adapt(shown, trial["prompt"])
        except ValueError:
            return lambda _, now: now.pop("adapt", None)  # The page asks the learner to check the example.
        source = {"source": "local-model", "model": self.model.model, "style": suggestions.CARD_STYLE}
        return lambda current, now: drafts.adapt(current, now, written, source)

    def record_trial(self, draft, trial):
        """Read out only the text that the new version changes."""
        provider = self.audio_runner and self.audio_runner.provider
        new, entries = dict(draft, fields={**draft["fields"], **trial["text"]}), {}
        with self.heavy_gate, (provider.batch() if isinstance(provider, KokoroProvider) else nullcontext()):
            for slot in drafts.unspoken(draft):
                entries[slot] = entry = {"text": new["fields"][drafts.SPOKEN[slot]]}
                if not self.speaks(draft, slot):
                    continue
                try:
                    if not provider:
                        raise ValueError("No voice is set up.")
                    digest, recipe_key = media.record_text(self.database, provider.recipe(new, entry["text"], 1.0), provider, slot)
                    entry.update(digest=digest, recipe_key=recipe_key)
                except ValueError as exc:
                    entry["error"] = str(exc)
        return lambda _, now: now.update(audio={**now.get("audio", {}), **entries})

    def speaks(self, draft, slot):
        """Whether changed text needs a recording: the card has one now, or would get one by the settings."""
        if self.media_blocked():
            return False
        if any(asset["slot"] == slot for asset in draft["assets"]):
            return True
        wanted = self.options()
        translated = wanted["meaning_language"] and not draft["language"].startswith(wanted["meaning_language"])
        return bool(self.audio_runner and wanted["auto_audio"] and not draft["field_meta"].get(slot, {}).get("manual_lock")
                    and not (slot == "audio_meaning" and translated))

    def attach_picture(self, draft, recipe, revision):
        with storage.connection(self.database) as db:
            now = drafts.get(db, draft["id"])["field_meta"].get("image", {}).get("prompt")
        if now == draft["field_meta"].get("image", {}).get("prompt"):  # Otherwise the next round draws the new one.
            media.generate_image(self.database, draft["id"], revision, recipe, self.images)

    def close(self):
        self.stopping.set()
        self.signal.set()
        if self.audio_runner:
            self.audio_runner.stop()
            if isinstance(self.audio_runner.provider, KokoroProvider):
                self.audio_runner.provider.interrupt_batch()
        if self.thread:
            self.thread.join(timeout=5)


class Sender:
    """Send one confirmed selection: a fresh Anki read, final checks, then small groups of cards."""

    def __init__(self, database, reader, runner, anki_lock=None):
        self.database, self.reader, self.runner = database, reader, runner
        self.anki_lock = anki_lock or Lock()
        self.lock = Lock()
        self.stopped = Event()
        self.thread = None
        self.phase = None
        self.ids, self.problems, self.error = [], [], None
        self.destination, self.deck_made = None, False
        self.progress = None
        self.on_done = None

    def active(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, selections, destination):
        """The destination is the exact profile and deck the learner confirmed."""
        with self.lock:
            if self.active():
                raise ValueError("Cards are already being added.")
            self.phase, self.ids, self.problems, self.error = "checking", [], [], None
            self.destination, self.deck_made = destination, False
            self.stopped.clear()
            self.thread = Thread(target=self.run, args=(selections,), name="sender", daemon=True)
            self.thread.start()

    def run(self, selections):
        try:
            with self.anki_lock:
                self.deliver(selections)
        except AnkiReadError as exc:
            self.error = f"{'Adding cards stopped' if self.ids else 'Nothing was added'}. {overview.plain(str(exc))}"
        except (ValueError, OSError, sqlite3.Error) as exc:
            self.error = f"Adding cards stopped. {exc}"
        finally:
            try:
                reuse.tidy(self.database, [draft_id for draft_id, _ in selections])
            except sqlite3.Error:
                pass  # The next start of the app removes them.
            if self.error and self.deck_made and not self.ids:
                self.error += f" The new deck “{self.destination['name']}” was made and is empty."
            self.phase = "done"
            if self.on_done:
                self.on_done()  # The next cards move up and need preparing.

    def deck(self, selections):
        """Check everything against a fresh read first, so a refused export leaves no empty deck behind."""
        wanted = self.destination
        with storage.connection(self.database) as db:
            binding = sync.get_binding(db)
        if not binding or (binding["profile"], binding["source"]) != (wanted["profile"], wanted["source"]):
            raise AnkiProfileMismatch("Active profile does not match the confirmed profile.")
        new = wanted["kind"] == "new"
        request = decks.prepare(self.database, self.reader, wanted["name"], new_only=True) if new else None
        if not new:
            exports.fresh_read(self.database, self.reader)
        with storage.connection(self.database) as db:
            refused = [(draft_id, reason) for draft_id, revision in selections
                       if (reason := confirmation.refusal(db, self.reader, drafts.get(db, draft_id), revision))]
        self.problems += refused
        selections = [item for item in selections if item[0] not in dict(refused)]
        if not new or not selections:
            return wanted["deck_id"], selections
        self.check_stopped()
        state = decks.create(self.database, self.reader, request, new_only=True)
        if state == "cancelled":
            raise ValueError(decks.TAKEN)
        if state != "confirmed":
            raise ValueError("Anki did not confirm the new deck, so no cards were added. Try again with another deck name.")
        self.deck_made = True
        with storage.connection(self.database) as db:
            deck_id = decks.get(db, request)["deck_id"]
        if binding["included_decks"] is not None:
            sync.include_deck(self.database, deck_id)
            exports.fresh_read(self.database, self.reader)
        return deck_id, selections

    def rounds(self, selections):
        """A second card for a word is compared with a collection that already holds the first, so it needs its own round."""
        result, seen = [], {}
        with storage.connection(self.database) as db:
            chosen = [(drafts.get(db, draft_id), revision) for draft_id, revision in selections]
        for draft, revision in sorted(chosen, key=lambda item: bool(item[0]["purpose"])):
            number = seen[draft["term_id"]] = seen.get(draft["term_id"], 0) + 1
            if number > len(result):
                result.append([])
            result[number - 1].append((draft["id"], revision))
        return result

    def deliver(self, selections):
        deck_id, selections = self.deck(selections)
        rounds = self.rounds(selections)
        for number, part in enumerate(rounds):
            if number and (self.stopped.is_set() or self.runner.error):
                self.problems += [(draft_id, "It was not sent. Add it again when you are ready.")
                                  for left in rounds[number:] for draft_id, _ in left]
                return
            self.deliver_round(deck_id, part)

    def deliver_round(self, deck_id, selections):
        selections, problems = overview.ready_to_send(self.database, selections, deck_id)
        self.problems += problems
        outcomes = exports.prepare(self.database, self.reader, selections)
        self.problems += [(draft_id, error) for draft_id, identifier, error in outcomes if identifier is None]
        with storage.connection(self.database) as db:
            prepared = [(draft_id, exports.delivery_row(db, identifier)) for draft_id, identifier, _ in outcomes if identifier]
        confirmed = (self.destination["source"], deck_id, self.destination["name"])
        if any((item["source"], item["snapshot"]["deck"]["id"], item["snapshot"]["deck"]["name"]) != confirmed
               for _, item in prepared if item["state"] == "ready"):
            for _, item in prepared:
                if item["state"] == "ready":
                    exports.cancel(self.database, item["id"])
            raise ValueError("The deck changed in Anki after you confirmed. Nothing was added.")
        ids = [item["id"] for _, item in prepared if item["state"] == "ready"]
        self.ids = self.ids + ids
        self.problems += [(draft_id, "It was already handled. Reload the page.") for draft_id, item in prepared
                          if item["state"] != "ready"]
        if ids:
            self.check_stopped()
            self.phase = "sending"
            self.runner.start(ids)
            if self.stopped.is_set():
                self.runner.stop()  # The stop came while the runner was starting.
            self.runner.thread.join()

    def status(self):
        if self.phase is None:
            return None
        with storage.connection(self.database) as db:
            rows = [exports.delivery_row(db, identifier) for identifier in list(self.ids)]
            problems = [{"id": draft_id, "word": drafts.get(db, draft_id)["fields"]["term"], "reason": reason}
                        for draft_id, reason in list(self.problems)]
            words = {state: [drafts.get(db, row["draft_id"])["fields"]["term"] for row in rows if row["state"] == state]
                     for state in ("confirmed", "uncertain")}
            done = self.phase == "done"
            for row in rows if done else []:
                if row["state"] not in ("confirmed", "uncertain"):
                    last = row["attempts"][-1].get("reason") if row["attempts"] else None
                    problems.append({"id": row["draft_id"], "word": drafts.get(db, row["draft_id"])["fields"]["term"],
                                     "reason": last or "It was not sent. Add it again when you are ready."})
        grouped = {}
        for problem in problems:
            grouped.setdefault(overview.plain(problem["reason"]), []).append(problem["word"])
        problems = [{"words": words, "reason": reason} for reason, words in grouped.items()]
        added = sum(row["state"] == "confirmed" for row in rows)
        if self.progress is None or self.progress[0] != (self.phase, added):
            self.progress = ((self.phase, added), monotonic())
        return {"slow": monotonic() - self.progress[1] > SLOW_SECONDS, "active": self.active(), "phase": self.phase, "total": len(rows), "added": added,
                "destination": self.destination, "added_words": words["confirmed"], "unsure_words": words["uncertain"],
                "problems": problems, "error": self.error or self.runner.error}

    def dismiss(self):
        with self.lock:
            if not self.active():
                self.phase = None

    def check_stopped(self):
        if self.stopped.is_set():
            raise ValueError("You stopped it. Nothing was added.")

    def stop(self):
        self.stopped.set()
        self.runner.stop()

    def close(self):
        self.stop()
        if self.thread:
            self.thread.join(timeout=30)
