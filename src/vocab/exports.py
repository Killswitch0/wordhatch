"""Durable text-note delivery. Remote writes require an explicit enabled client."""

from html import escape
from datetime import datetime
from unicodedata import normalize
import hashlib
import json
import re
import sqlite3
from collections import Counter
from threading import Event, Lock, Thread
from uuid import uuid4

from . import drafts, registry, storage, sync, media
from .anki import AnkiReadError, AnkiPreDispatchError, AnkiRPCError, MediaOperationEnded, AnkiProfileMismatch

# Cards that share one fresh read, one duplicate check and one creation request. Smaller is slower.
# Larger leaves more cards to check if the connection breaks in the middle.
GROUP = 20


def html_text(text):
    value = escape(normalize("NFC", text), quote=False)
    value = re.sub(r"\[(?=sound:|latex\]|\$\$?\]|anki:)", "&#91;", value, flags=re.IGNORECASE)
    return value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def delivery_row(db, delivery_id):
    row = db.execute("SELECT * FROM delivery WHERE id = ?", (delivery_id,)).fetchone()
    if not row:
        raise ValueError("Unknown export intent.")
    return dict(row, snapshot=json.loads(row["snapshot_json"]), attempts=json.loads(row["attempts_json"]),
                media_bindings=json.loads(row["media_json"]))


DELIVERY_FILTERS = {
    "all": "1",
    "ready": "state='ready'",
    "recovery": "state IN ('sending','uncertain') AND COALESCE(json_extract(attempts_json,'$[#-1].event'),'')!='dismissed from active review'",
    "confirmed": "state='confirmed'",
    "closed": "state IN ('rejected','cancelled')",
}


def list_deliveries(database, group=None, page=0, *, state="all", limit=100):
    if state not in DELIVERY_FILTERS:
        raise ValueError("Unknown delivery filter.")
    with storage.connection(database) as db:
        return [delivery_row(db, row["id"]) for row in db.execute(
            """SELECT id FROM delivery WHERE (? IS NULL OR group_id=?)
               AND (""" + DELIVERY_FILTERS[state] + """) ORDER BY id DESC LIMIT ? OFFSET ?""",
            (group, group, limit, max(page, 0)*100))]


def group_ready(database, group):
    with storage.connection(database) as db:
        return [row["id"] for row in db.execute(
            "SELECT id FROM delivery WHERE group_id=? AND state='ready' ORDER BY id", (group,))]


def card_fields(draft, mapping, names):
    """Place each part of a card in its note field. The preview uses this too."""
    fields = {field: "" for field in names}
    fields[mapping["term"]] = html_text(draft["fields"]["term"])
    fields[mapping["answer"]] = html_text(draft["fields"]["answer"])
    if mapping.get("ipa"):
        fields[mapping["ipa"]] = html_text(draft["fields"]["ipa"])
    if draft["fields"]["example"]:
        if mapping.get("example"):
            fields[mapping["example"]] = html_text(draft["fields"]["example"])
        else:
            fields[mapping["answer"]] += "<br>" + html_text(draft["fields"]["example"])
    attachments = []
    for asset in draft["assets"]:
        slot = asset["slot"]
        if slot in ("audio_meaning", "audio_example") and not mapping.get(slot):
            continue  # This note type has no place for it.
        if (asset["kind"], asset["format"]) not in (("audio", "wav"), ("image", "png")):
            raise ValueError("This media format has not been enabled for export.")
        name = f"vocab_{asset['digest']}.{asset['format']}"
        if mapping.get(slot):
            fields[mapping[slot]] = media_markup(slot, name)
        else:
            fields[mapping["answer"]] += "<br>" + media_markup(slot, name)
        attachments.append({"digest": asset["digest"], "name": name, "format": asset["format"],
                            "byte_count": asset["byte_count"], "slot": slot})
    return fields, attachments


def snapshot_content(db, draft_id, revision, marker):
    draft = drafts.get(db, draft_id)
    if draft["state"] != "approved" or draft["approved_revision"] != revision or draft["revision"] != revision:
        raise ValueError("Approve the current draft revision first.")
    if db.execute("SELECT 1 FROM settings WHERE key='restore_review_required' AND value_json='true'").fetchone():
        raise ValueError("Review restored data and reconcile previous exports first.")
    error = drafts.approval_error(db, draft)
    if error:
        raise ValueError(error)
    binding = sync.get_binding(db)
    scan = sync.latest_scan(db)
    if (not binding or not scan or scan["state"] != "complete"
            or scan["config_revision"] != binding["revision"]):
        raise ValueError("A complete current mapping is required before export.")
    if scan["counts"].get("unresolved") or scan["counts"].get("scope_unknown"):
        raise ValueError("Review unresolved Anki notes or ambiguous deck coverage in Anki mapping before export.")
    if not draft["target"].get("deck_id"):
        raise ValueError("Choose the deck for this card first.")
    selected_catalog = drafts.catalog(db)
    drafts.validate_target(selected_catalog, draft["target"], binding=binding, language=draft["language"])
    target = draft["target"]
    deck = next(d for d in selected_catalog["decks"] if d["id"] == target["deck_id"])
    note_type = next(t for t in selected_catalog["note_types"] if t["id"] == target["note_type_id"])
    mapping = target["mapping"]
    other_intent = db.execute(
        """SELECT 1 FROM delivery e JOIN draft d ON d.id=e.draft_id
           WHERE d.term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
           AND d.id!=? AND e.state IN ('sending','uncertain')""",
        (draft["term_id"], draft["term_id"], draft_id),
    ).fetchone()
    if other_intent:
        raise ValueError("Resolve the earlier uncertain export for this vocabulary.")
    observations = sync.observations(db, draft["term_id"])
    receipts = sync.receipts(db, draft["term_id"])
    if receipts and not (draft["purpose"] and draft["reason"]):
        raise ValueError("Vocabulary has a confirmed export receipt.")
    current_ids = {row["note_id"] for row in observations if row["current"]}
    fields, attachments = card_fields(draft, mapping, note_type["fields"])
    payload = {"noteType": {"id": note_type["id"]}, "deck": {"id": deck["id"]},
               "fields": fields, "tags": [*(normalize("NFC", tag) for tag in draft["tags"]), marker],
               "duplicates": {"allow": bool(draft["purpose"] and draft["reason"] and current_ids),
                              "scope": "collection"},
               "rejectEmptyQuestions": True}
    content = {"profile": binding["profile"], "source": binding["source"],
            "binding_revision": binding["revision"], "policy": registry.policy(db),
            "term_id": draft["term_id"], "revision": revision, "purpose": draft["purpose"],
            "reason": draft["reason"], "deck": deck, "note_type": note_type,
            "observation_evidence": [[row["id"], row["ended_scan"]] for row in observations],
            "receipt_evidence": [row["id"] for row in receipts],
            "imported_observation_evidence": [row["id"] for row in registry.offline_anki_evidence(db, draft["term_id"])],
            "related_terms": registry.related_ids(db, draft["term_id"]),
            "known_note_ids": sorted(current_ids), "marker": marker, "payload": payload,
            "media": attachments}
    resolutions = scan["coverage"].get("note_resolutions")
    if resolutions:
        content["note_resolutions"] = resolutions
    return content


def fresh_read(database, reader):
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
    if not binding:
        raise ValueError("Select a collection and vocabulary mappings first.")
    snapshot = reader.read_snapshot(binding["profile"])
    sync.refresh(database, reader, snapshot=snapshot, expected_binding=binding)
    return snapshot


def marker_matches(snapshot, marker):
    return [note for note in snapshot.notes.values() if marker in note["tags"]]


def check_validation(reader, snapshot, contents):
    """Ask Anki about several notes at once. Returns None or the reason for each."""
    reasons = {index: "Media export awaits media validation or explicit enablement. Remove attachments for text-only export."
               for index, content in enumerate(contents) if content.get("media") and not reader.allow_media}
    asked = [index for index in range(len(contents)) if index not in reasons]
    for start in range(0, len(asked), 100):
        part = asked[start:start + 100]
        results = reader.validate_notes(snapshot.profile, snapshot.session, [contents[index]["payload"] for index in part])
        for index, result in zip(part, results, strict=True):
            if isinstance(result, AnkiRPCError):
                reasons[index] = str(result)
            elif not result["valid"]:
                reasons[index] = "Anki note validation rejected this payload."
            elif set(result["duplicateNoteIds"]) - set(contents[index]["known_note_ids"]):
                reasons[index] = "Anki found an unacknowledged duplicate."
    return [reasons.get(index) for index in range(len(contents))]


def prepare(database, reader, selections):
    """Freeze approved selections after a complete read and remote read-only validation."""
    snapshot = fresh_read(database, reader)
    markers = {tag for note in snapshot.notes.values() for tag in note["tags"]}
    group_id = str(uuid4())
    outcomes, checked = {}, []
    for draft_id, revision in dict.fromkeys(selections):
        try:
            with storage.connection(database) as db:
                existing = db.execute("SELECT id FROM delivery WHERE draft_id=? AND revision=?",
                                      (draft_id, revision)).fetchone()
                if existing:
                    outcomes[draft_id, revision] = (existing["id"], None)
                    continue
                operation = uuid4().hex
                content = snapshot_content(db, draft_id, revision, "vocabop" + operation)
            for asset in content["media"]:
                media.read_bytes(database, asset)
            if content["marker"] in markers:
                raise ValueError("Operation marker already exists. Inspect before proceeding.")
            checked.append((draft_id, revision, operation, content))
        except ValueError as exc:
            outcomes[draft_id, revision] = (None, str(exc))
    try:
        reasons = check_validation(reader, snapshot, [content for *_, content in checked])
    except AnkiReadError as exc:
        reasons = [str(exc)] * len(checked)
    for (draft_id, revision, operation, content), reason in zip(checked, reasons, strict=True):
        try:
            if reason:
                raise ValueError(reason)
            with storage.connection(database) as db:
                db.execute("BEGIN IMMEDIATE")
                existing = db.execute("SELECT id FROM delivery WHERE draft_id=? AND revision=?",
                                      (draft_id, revision)).fetchone()
                if existing:
                    identifier = existing["id"]
                else:
                    if snapshot_content(db, draft_id, revision, content["marker"]) != content:
                        raise ValueError("Approval evidence changed during preview.")
                    identifier = db.execute(
                        """INSERT INTO delivery(operation_uuid,draft_id,revision,source,group_id,
                                                snapshot_json,state,created_at)
                           VALUES (?,?,?,?,?,?,'ready',?)""",
                        (operation, draft_id, revision, content["source"], group_id,
                         storage.encode(content), storage.now()),
                    ).lastrowid
            outcomes[draft_id, revision] = (identifier, None)
        except (ValueError, sqlite3.IntegrityError) as exc:
            outcomes[draft_id, revision] = (None, str(exc))
    return [(draft_id, *outcomes[draft_id, revision]) for draft_id, revision in dict.fromkeys(selections)]


def record_attempt(db, item, label, **data):
    attempts = item["attempts"] + [{"at": storage.now(), "event": label, **data}]
    db.execute("UPDATE delivery SET attempts_json=? WHERE id=?",
               (storage.encode(attempts), item["id"]))


def invalidate_ready(db, item, reason):
    record_attempt(db, item, "review required", reason=reason)
    db.execute("UPDATE delivery SET state='cancelled' WHERE id=?", (item["id"],))
    db.execute("""UPDATE draft SET state='draft',approved_revision=NULL,revision=revision+1,
                  updated_at=? WHERE id=? AND revision=? AND state='approved'""",
               (storage.now(), item["draft_id"], item["revision"]))


def confirm(database, item, note, card_ids):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        current = delivery_row(db, item["id"])
        if current["state"] == "confirmed":
            return "confirmed"
        if current["state"] not in ("ready", "sending", "uncertain"):
            raise ValueError("Intent is no longer available for confirmation.")
        draft = drafts.get(db, current["draft_id"])
        if draft["revision"] != current["revision"] or draft["state"] != "approved":
            raise ValueError("Draft changed during delivery. Inspect manually.")
        record_attempt(db, current, "verified", note_id=note["id"], card_ids=card_ids)
        db.execute("""UPDATE delivery SET state='confirmed',remote_note_id=?,confirmed_at=?
                      WHERE id=?""", (note["id"], storage.now(), current["id"]))
        db.execute("UPDATE draft SET state='exported',approved_revision=NULL,updated_at=? WHERE id=?",
                   (storage.now(), draft["id"]))
    return "confirmed"


def mark_uncertain(database, delivery_id, event, **data):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        item = delivery_row(db, delivery_id)
        if item["state"] in ("ready", "sending", "uncertain"):
            record_attempt(db, item, event, **data)
            db.execute("UPDATE delivery SET state='uncertain' WHERE id=?", (delivery_id,))
            return "uncertain"
        return item["state"]


def media_markup(slot, name):
    if slot != "image":
        return "[sound:" + name + "]"
    return '<img src="' + name + '">'


def safe_remote_name(name, format_name):
    return (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_. ()-]{1,255}", name)
            and not name.startswith(".") and name.endswith("." + format_name))


def bound_payload(item):
    content = item["snapshot"]
    payload = json.loads(storage.encode(content["payload"]))
    for asset in content.get("media", []):
        actual = item["media_bindings"].get(asset["digest"])
        if not safe_remote_name(actual, asset["format"]):
            raise ValueError("Media binding is missing.")
        for field, value in payload["fields"].items():
            payload["fields"][field] = value.replace(media_markup(asset["slot"], asset["name"]),
                                                      media_markup(asset["slot"], actual))
    return payload


def transfer_media(database, reader, items, session):
    """Put the files of several cards into Anki. Returns the reason for each card that has to wait.

    A file that is already there with the same bytes is used again. An upload never replaces a file: a name
    that is taken gives another name, which is read back, compared and saved with the card.
    """
    profile, source = items[0]["snapshot"]["profile"], items[0]["source"]
    assets = {asset["digest"]: asset for item in items for asset in item["snapshot"].get("media", [])}
    data = {digest: media.read_bytes(database, asset) for digest, asset in assets.items()}
    with storage.connection(database) as db:
        names = {digest: [] for digest in assets}
        for row in db.execute("""SELECT j.key AS digest,j.value AS name FROM delivery e,json_each(e.media_json) j
                                 WHERE e.source=? AND j.key IN (SELECT value FROM json_each(?)) ORDER BY e.id DESC""",
                              (source, storage.encode(sorted(assets)))):
            names[row["digest"]].append(row["name"])
    candidates = {digest: [name for name in dict.fromkeys([*names[digest], asset["name"]])
                           if safe_remote_name(name, asset["format"])] for digest, asset in assets.items()}
    remote = reader.media_get(profile, session, {name: assets[digest]["byte_count"]
                                                 for digest, options in candidates.items() for name in options})
    final = {digest: next(name for name in options if remote[name] == data[digest])
             for digest, options in candidates.items() if any(remote[name] == data[digest] for name in options)}
    compared, failed = set(final), {}

    def settle(stored):
        for name, result in stored.items():
            digest = by_name[name]
            if isinstance(result, Exception):
                failed[digest] = result
            else:
                final[digest] = result

    by_name = {asset["name"]: digest for digest, asset in assets.items()}
    earlier = {}
    for item in items:
        for attempt in item["attempts"]:
            digest = attempt.get("digest")
            if attempt["event"] == "media operation" and digest in assets and digest not in final:
                earlier[assets[digest]["name"]] = (attempt["operation_id"], digest)
    settle(reader.poll_media(earlier))
    ended = {digest: failed.pop(digest) for digest in list(failed)}
    if ended:
        for item in items:
            for digest in {asset["digest"] for asset in item["snapshot"]["media"]} & set(ended):
                with storage.connection(database) as db:
                    record_attempt(db, delivery_row(db, item["id"]), "media operation ended",
                                   digest=digest, reason=str(ended[digest]))
        # The old uploads are over. Look again before a new one, in case they finished in the meantime.
        again = {assets[digest]["name"]: assets[digest]["byte_count"] for digest in ended}
        found = {by_name[name]: name for name, value in reader.media_get(profile, session, again).items()
                 if value == data[by_name[name]]}
        final.update(found)
        compared.update(found)

    def remember(handles):
        with storage.connection(database) as db:
            db.execute("BEGIN IMMEDIATE")
            for name, operation in handles.items():
                owner = next(item for item in items
                             if any(asset["digest"] == by_name[name] for asset in item["snapshot"].get("media", [])))
                record_attempt(db, delivery_row(db, owner["id"]), "media operation",
                               operation_id=operation, digest=by_name[name])

    missing = {asset["name"]: data[digest] for digest, asset in assets.items() if digest not in final}
    if missing:
        settle(reader.media_store(profile, session, missing, on_handles=remember))
    uploaded = {digest: name for digest, name in final.items() if digest not in compared}
    if uploaded:
        for digest, name in uploaded.items():
            if not safe_remote_name(name, assets[digest]["format"]):
                raise AnkiReadError("Anki returned an unsafe media filename.")
        stored = reader.media_get(profile, session, {name: assets[digest]["byte_count"] for digest, name in uploaded.items()})
        if any(stored[name] != data[digest] for digest, name in uploaded.items()):
            raise AnkiReadError("Remote media bytes could not be verified.")
    waiting = {}
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        for item in items:
            needed = [asset["digest"] for asset in item["snapshot"].get("media", [])]
            if delivery_row(db, item["id"])["state"] != "ready":
                waiting[item["id"]] = "Intent changed during media transfer."
                continue
            problem = next((failed[digest] for digest in needed if digest in failed), None)
            if problem:
                waiting[item["id"]] = str(problem)
            db.execute("UPDATE delivery SET media_json=? WHERE id=?",
                       (storage.encode({**item["media_bindings"],
                                        **{digest: final[digest] for digest in needed if digest in final}}), item["id"]))
    return waiting


def verify_snapshot(database, reader, item, snapshot, *, media_checked=False):
    """Compare the note in Anki with the frozen card. Skip the media only if its bytes were just compared."""
    content = item["snapshot"]
    matches = marker_matches(snapshot, content["marker"])
    if len(matches) != 1:
        return mark_uncertain(database, item["id"], "marker missing or ambiguous")
    note = matches[0]
    try:
        payload = bound_payload(item)
        names = {item["media_bindings"][asset["digest"]]: asset for asset in content.get("media", [])}
        if names and not media_checked:
            found = reader.media_get(content["profile"], snapshot.session,
                                     {name: asset["byte_count"] for name, asset in names.items()})
            if any(found[name] is None or hashlib.sha256(found[name]).hexdigest() != asset["digest"]
                   for name, asset in names.items()):
                raise ValueError("Remote media mismatch.")
    except (ValueError, AnkiReadError):
        return mark_uncertain(database, item["id"], "remote media could not be verified")
    cards = note["cardIds"]
    provisional = next((attempt for attempt in reversed(item["attempts"])
                        if attempt["event"] == "remote response"), None)
    if (note["noteType"]["id"] != payload["noteType"]["id"] or {k: normalize("NFC", v) for k, v in note["fields"].items()} !=
               {k: normalize("NFC", v) for k, v in payload["fields"].items()}
            or {normalize("NFC", t).casefold() for t in note["tags"]} !=
               {normalize("NFC", t).casefold() for t in payload["tags"]} or not cards
            or any(snapshot.cards[identifier]["noteId"] != note["id"]
                   or snapshot.cards[identifier]["deck"]["id"] != payload["deck"]["id"]
                   for identifier in cards)
            or (provisional and (note["id"] != provisional["note_id"]
                                 or set(cards) != set(provisional["card_ids"])))):
        return mark_uncertain(database, item["id"], "remote payload or card mismatch")
    try:
        return confirm(database, item, note, cards)
    except (ValueError, sqlite3.IntegrityError):
        return mark_uncertain(database, item["id"], "local receipt conflict")


def other_profile(item):
    return f"This went to the profile '{item['snapshot']['profile']}'. Open that profile in Anki, then check again."


def reconcile(database, reader, delivery_id, *, snapshot=None):
    with storage.connection(database) as db:
        item = delivery_row(db, delivery_id)
        binding = sync.get_binding(db)
    if item["state"] not in ("sending", "uncertain"):
        return item["state"]
    if not binding or binding["source"] != item["source"]:
        return mark_uncertain(database, delivery_id, "source mismatch", reason=other_profile(item))
    try:
        snapshot = snapshot or reader.read_snapshot(item["snapshot"]["profile"])
        outcome = verify_snapshot(database, reader, item, snapshot)
        if outcome == "confirmed":
            # The receipt survives even if observation publication fails.
            # Publishing this verified read preserves later deletion history.
            try:
                sync.refresh(database, reader, snapshot=snapshot, expected_binding=binding)
            except (ValueError, AnkiReadError, sqlite3.Error):
                pass
        return outcome
    except AnkiProfileMismatch as exc:
        return mark_uncertain(database, delivery_id, "profile mismatch", reason=str(exc))
    except (AnkiReadError, OSError, KeyError, TypeError):
        return mark_uncertain(database, delivery_id, "readback unavailable")


NONCREATION_WAIT_SECONDS = 600


def check_noncreation_wait(item):
    attempts = [a["at"] for a in item["attempts"]
                if a["event"] in ("sending", "restored for reconciliation")]
    # Older uncertain rows may lack a sending timestamp. Use their latest
    # recorded evidence conservatively.
    since = max(attempts or [a["at"] for a in item["attempts"]] or [item["created_at"]])
    if (datetime.fromisoformat(storage.now()) - datetime.fromisoformat(since)).total_seconds() < NONCREATION_WAIT_SECONDS:
        raise ValueError("Wait at least 10 minutes after the last possible dispatch.")


def check_recovery_binding(item, binding):
    if not binding or binding["source"] != item["source"] or binding["profile"] != item["snapshot"]["profile"]:
        raise ValueError("Export belongs to a different collection binding.")


def check_noncreation_snapshot(db, item, snapshot, binding):
    marker = item["snapshot"]["marker"]
    for note in snapshot.notes.values():
        if any(tag.casefold() == marker.casefold() for tag in note["tags"]):
            raise ValueError(f"Operation marker found on note {note['id']}. Reconcile instead.")
    entries, _, issues, _, scope_unknown, _, _ = sync.stage(snapshot, binding)
    if issues or scope_unknown:
        identifiers = sorted(set(issues) | scope_unknown)
        shown = ", ".join(identifiers[:20])
        remaining = f" and {len(identifiers) - 20} more" if len(identifiers) > 20 else ""
        raise ValueError(f"Complete the vocabulary mapping before confirming noncreation. Review note IDs {shown}{remaining}.")
    term = registry.canonical_term(db, item["snapshot"]["term_id"])
    keys = {row["key"] for row in db.execute(
        "SELECT key FROM term WHERE id=? OR merged_into=?", (term["id"], term["id"]))}
    known = set(item["snapshot"]["known_note_ids"])
    for identifier, (identity, *_) in entries.items():
        if identifier not in known and identity.language == term["language"] and identity.key in keys:
            raise ValueError(f"Matching vocabulary found on new note {identifier}. Inspect it before proceeding.")


def recheck(database, reader, snapshot):
    """After a complete read, settle unsure cards that this read proves either way. Nothing is sent.

    A card that arrived is confirmed. A card is free again only if the request belonged to an Anki session
    that has ended, because Anki refuses such a request forever, and the complete read shows no trace of it.
    """
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
        items = [delivery_row(db, row["id"]) for row in db.execute(
            "SELECT id FROM delivery WHERE state='uncertain' AND source=? ORDER BY id", (binding["source"],)).fetchall()]
    for item in items:
        if marker_matches(snapshot, item["snapshot"]["marker"]):
            reconcile(database, reader, item["id"], snapshot=snapshot)
            continue
        sent = next((attempt for attempt in reversed(item["attempts"])
                     if attempt["event"] in ("sending", "restored for reconciliation")), {})
        answered = any(attempt["event"] == "remote response" for attempt in item["attempts"])
        if not sent.get("session") or sent["session"] == snapshot.session or answered:
            continue
        try:
            close_noncreation(database, item, snapshot, binding,
                              "Anki was restarted before this card arrived. A complete check found no trace of it.")
        except ValueError:
            pass  # It stays unsure, with its own reason in the delivery log.


def reject_noncreation(database, reader, delivery_id, reason, *, rpc_refusal=False, snapshot=None):
    reason = reason.strip()
    if not reason or len(reason) > 2000:
        raise ValueError("Enter a reason of up to 2,000 characters.")
    with storage.connection(database) as db:
        item = delivery_row(db, delivery_id)
        binding = sync.get_binding(db)
        if item["state"] != "uncertain":
            raise ValueError("Only uncertain deliveries can be closed this way.")
        check_recovery_binding(item, binding)
        if not rpc_refusal:
            check_noncreation_wait(item)
    snapshot = snapshot or fresh_read(database, reader)
    if rpc_refusal and marker_matches(snapshot, item["snapshot"]["marker"]):
        return verify_snapshot(database, reader, item, snapshot)
    return close_noncreation(database, item, snapshot, binding, reason)


def close_noncreation(database, item, snapshot, binding, reason):
    delivery_id = item["id"]
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        current = delivery_row(db, delivery_id)
        if current != item or sync.get_binding(db) != binding:
            raise ValueError("Recovery evidence changed. Review again.")
        check_noncreation_snapshot(db, current, snapshot, binding)
        record_attempt(db, current, "verified noncreation", reason=reason)
        db.execute("UPDATE delivery SET state='rejected' WHERE id=?", (delivery_id,))
        db.execute("""UPDATE draft SET state='draft',approved_revision=NULL,revision=revision+1,
                      updated_at=? WHERE id=? AND revision=?""",
                   (storage.now(), current["draft_id"], current["revision"]))
    return "rejected"


def send(database, reader, delivery_id):
    """Send one card and finish with a complete read."""
    state, reason = send_group(database, reader, [delivery_id], complete=True)[delivery_id]
    if isinstance(reason, Exception):
        raise reason
    return state


def refused(database, item):
    """Anki never got the request, so the card is free again."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        current = delivery_row(db, item["id"])
        if current["state"] not in ("sending", "uncertain"):
            return current["state"]
        record_attempt(db, current, "proven not dispatched")
        db.execute("UPDATE delivery SET state='rejected' WHERE id=?", (item["id"],))
        db.execute("""UPDATE draft SET state='draft',approved_revision=NULL,revision=revision+1,
                      updated_at=? WHERE id=? AND revision=?""",
                   (storage.now(), current["draft_id"], current["revision"]))
    return "rejected"


def claim(database, item, session):
    """Take a card for sending, unless anything it was approved on has changed."""
    content = item["snapshot"]
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        current = delivery_row(db, item["id"])
        if current["state"] != "ready":
            return current["state"]
        if snapshot_content(db, current["draft_id"], current["revision"], content["marker"]) != content:
            invalidate_ready(db, current, "Delivery evidence changed. Review and approve again.")
            return "cancelled"
        if session:
            record_attempt(db, current, "sending", session=session)
            db.execute("UPDATE delivery SET state='sending' WHERE id=?", (item["id"],))
    return None


def send_group(database, reader, ids, *, complete=False):
    """Send several cards with one fresh read. Each has its own frozen content, marker and outcome.

    Returns {id: (state, error)}. At most one creation is requested for a frozen card, and an unsure
    outcome is never sent again.
    """
    results = {}
    with storage.connection(database) as db:
        items = {identifier: delivery_row(db, identifier) for identifier in ids}
        binding = sync.get_binding(db)
    for identifier, item in items.items():
        if item["state"] in ("sending", "uncertain"):
            results[identifier] = (reconcile(database, reader, identifier), None)
        elif item["state"] != "ready":
            results[identifier] = (item["state"], None)
        elif not binding or binding["source"] != item["source"] or binding["profile"] != item["snapshot"]["profile"]:
            results[identifier] = ("blocked", ValueError("Export belongs to a different collection binding."))
        elif not reader.allow_writes:
            results[identifier] = ("blocked", ValueError("Anki mutation is disabled."))

    def waiting():
        return [items[identifier] for identifier in items if identifier not in results]

    def attempt(step, item):
        """A problem with one card is no reason to hold back the others."""
        try:
            outcome = step()
            if outcome:
                results[item["id"]] = (outcome, None)
        except (ValueError, sqlite3.IntegrityError) as exc:
            results[item["id"]] = ("blocked", exc)

    try:
        if any(item["snapshot"].get("media") for item in waiting()):
            session = reader.open_session(binding["profile"])
            for item in waiting():
                if not reader.allow_media and item["snapshot"].get("media"):
                    results[item["id"]] = ("blocked", ValueError("Media export awaits media validation or explicit enablement."))
                else:
                    attempt(lambda item=item: claim(database, item, None), item)
            if waiting():
                for identifier, reason in transfer_media(database, reader, waiting(), session).items():
                    results[identifier] = ("blocked", MediaOperationEnded(reason))
        if not waiting():
            return results
        snapshot = fresh_read(database, reader)
        for item in waiting():
            with storage.connection(database) as db:
                items[item["id"]] = item = delivery_row(db, item["id"])
            if marker_matches(snapshot, item["snapshot"]["marker"]):
                results[item["id"]] = (verify_snapshot(database, reader, item, snapshot), None)
        chosen, payloads = [], {}
        for item in waiting():
            attempt(lambda item=item: payloads.update({item["id"]: bound_payload(item)}), item)
        chosen = waiting()
        reasons = check_validation(reader, snapshot, [dict(item["snapshot"], payload=payloads[item["id"]]) for item in chosen])
        for item, reason in zip(chosen, reasons, strict=True):
            if reason:
                results[item["id"]] = ("blocked", ValueError(reason))
            else:
                # The last look before the claim. Every later request carries this collection session.
                attempt(lambda item=item: claim(database, item, snapshot.session), item)
    except (AnkiReadError, OSError) as exc:
        error = exc if isinstance(exc, AnkiReadError) else ValueError(str(exc))
        for item in waiting():
            with storage.connection(database) as db:
                sending = delivery_row(db, item["id"])["state"] == "sending"
            # Nothing was dispatched yet, so a claimed card is simply free again.
            results[item["id"]] = (refused(database, item), None) if sending else ("blocked", error)
        return results
    chosen = waiting()
    if not chosen:
        return results
    create(database, reader, snapshot, chosen, payloads, results)
    created = [item["id"] for item in chosen if item["id"] not in results]
    if created and not complete:
        try:
            with storage.connection(database) as db:
                current = [delivery_row(db, identifier) for identifier in created]
            observed = reader.read_operations(snapshot, [item["snapshot"]["marker"] for item in current])
            for item in current:
                if verify_snapshot(database, reader, item, observed, media_checked=True) == "confirmed":
                    results[item["id"]] = ("confirmed", None)
        except (AnkiReadError, OSError, KeyError, TypeError, ValueError):
            pass
    for identifier in created:
        if identifier not in results:
            results[identifier] = (reconcile(database, reader, identifier), None)
    return results


def create(database, reader, snapshot, chosen, payloads, results):
    """Request the notes once and record what Anki answered for each. Cards without a result were created."""
    try:
        answers = reader.create_notes(snapshot.profile, snapshot.session, [payloads[item["id"]] for item in chosen])
    except AnkiPreDispatchError:
        results.update({item["id"]: (refused(database, item), None) for item in chosen})
        return
    except AnkiRPCError as exc:
        answers = [exc] * len(chosen)
    except (AnkiReadError, OSError, sqlite3.Error, ValueError):
        results.update({item["id"]: (mark_uncertain(database, item["id"], "creation outcome uncertain"), None)
                        for item in chosen})
        return
    after = None
    for item, answer in zip(chosen, answers, strict=True):
        if not isinstance(answer, AnkiRPCError):
            note_id, card_ids = answer
            with storage.connection(database) as db:
                db.execute("BEGIN IMMEDIATE")
                record_attempt(db, delivery_row(db, item["id"]), "remote response", note_id=note_id, card_ids=card_ids)
    for item, answer in zip(chosen, answers, strict=True):
        if not isinstance(answer, AnkiRPCError):
            continue
        state = mark_uncertain(database, item["id"], "Anki creation error", code=answer.code)
        if answer.code in (1001, 1002, 1003, 1004, 1005, -32602):
            reason = ("Close the open Anki editor and approve again." if answer.code == 1003 else
                      f"Anki refused creation (code {answer.code}). Review and approve again.")
            try:
                after = after or fresh_read(database, reader)
                state = reject_noncreation(database, reader, item["id"], reason, rpc_refusal=True, snapshot=after)
            except (AnkiReadError, ValueError, OSError, sqlite3.Error):
                pass
        results[item["id"]] = (state, None)


def cancel(database, delivery_id):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        item = delivery_row(db, delivery_id)
        if item["state"] != "ready":
            raise ValueError("Only an unsent ready intent can be cancelled.")
        db.execute("UPDATE delivery SET state='cancelled' WHERE id=?", (delivery_id,))
        db.execute("""UPDATE draft SET state='draft',approved_revision=NULL,revision=revision+1,
                      updated_at=? WHERE id=? AND revision=?""",
                   (storage.now(), item["draft_id"], item["revision"]))


def recover_interrupted(database):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        for item in db.execute("SELECT id FROM delivery WHERE state='sending'").fetchall():
            delivery = delivery_row(db, item["id"])
            record_attempt(db, delivery, "application restarted during delivery")
        db.execute("UPDATE delivery SET state='uncertain' WHERE state='sending'")
        for row in db.execute("SELECT id,attempts_json FROM deck_creation WHERE state='sending'").fetchall():
            attempts = json.loads(row["attempts_json"]) + [{"at": storage.now(), "event": "application restarted during deck creation"}]
            db.execute("UPDATE deck_creation SET state='uncertain',attempts_json=? WHERE id=?",
                       (storage.encode(attempts), row["id"]))


def groups(database, ids):
    """Cards for the same word never share a group, so the second one is checked against the first."""
    with storage.connection(database) as db:
        terms = {identifier: registry.canonical_term(db, delivery_row(db, identifier)["snapshot"]["term_id"])["id"]
                 for identifier in dict.fromkeys(ids)}
    group = []
    for identifier, term in terms.items():
        if len(group) == GROUP or term in {terms[other] for other in group}:
            yield group
            group = []
        group.append(identifier)
    if group:
        yield group


def send_selected(database, reader, ids, stop_requested=lambda: False, on_result=lambda result: None):
    results = []
    for group in groups(database, ids):
        if stop_requested():
            break
        halt = False
        for identifier, (state, error) in send_group(database, reader, group).items():
            if state == "blocked":
                with storage.connection(database) as db:
                    item = delivery_row(db, identifier)
                    if item["state"] in ("ready", "cancelled", "rejected"):
                        record_attempt(db, item, "blocked", reason=str(error))
                halt = halt or (isinstance(error, AnkiReadError) and not isinstance(error, MediaOperationEnded))
            halt = halt or state == "uncertain"
            results.append((identifier, state))
            on_result(results[-1])
        if halt:
            break
    if any(state in ("confirmed", "uncertain") for _, state in results):
        try:
            # A lost reply is not a lost card. Look right away, so only truly unclear cards stay unsure.
            recheck(database, reader, fresh_read(database, reader))
        except (AnkiReadError, ValueError, OSError, sqlite3.Error):
            pass  # Confirmed receipts remain durable; refresh can be retried.
        with storage.connection(database) as db:
            results = [(identifier, delivery_row(db, identifier)["state"] if state == "uncertain" else state)
                       for identifier, state in results]
    return results


class ExportRunner:
    """One active explicit selection. Durable intents remain resumable on restart."""
    def __init__(self, database, reader):
        self.database = database
        self.reader = reader
        self.lock = Lock()
        self.stop_requested = Event()
        self.thread = None
        self.selected = []
        self.results = []
        self.error = None

    def start(self, ids):
        if not self.reader.allow_writes:
            raise ValueError("Anki mutation is disabled.")
        ids = list(dict.fromkeys(ids))
        if not ids or len(ids) > 20_000:
            raise ValueError("Select between 1 and 20,000 ready intents.")
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError("An export is already running.")
            with storage.connection(self.database) as db:
                if any(delivery_row(db, identifier)["state"] != "ready" for identifier in ids):
                    raise ValueError("Select ready intents only.")
            self.selected, self.results, self.error = ids, [], None
            self.stop_requested.clear()
            self.thread = Thread(target=self.run, args=(ids,), name="export-worker", daemon=True)
            try:
                self.thread.start()
            except RuntimeError as exc:
                self.thread = None
                self.error = "Could not start export worker. Ready intents can be resumed."
                raise ValueError(self.error) from exc

    def run(self, ids):
        try:
            def report(result):
                with self.lock:
                    self.results.append(result)
            send_selected(self.database, self.reader, ids, self.stop_requested.is_set, report)
        except Exception as exc:
            with self.lock:
                self.error = f"Export interrupted ({type(exc).__name__}). Inspect durable intents before resuming."

    def stop(self):
        self.stop_requested.set()

    def create_deck(self, identifier):
        from . import decks
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError("Stop or finish the active export first.")
            return decks.create(self.database, self.reader, identifier)

    def reject_noncreation(self, identifier, reason, *, deck=False):
        from . import decks
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError("Stop or finish the active export first.")
            resolve = decks.cancel_noncreation if deck else reject_noncreation
            return resolve(self.database, self.reader, identifier, reason)

    def status(self):
        with self.lock:
            active = bool(self.thread and self.thread.is_alive())
            selected = list(self.selected)
            error = self.error
            results = dict(self.results)
        with storage.connection(self.database) as db:
            states = {}
            for start in range(0, len(selected), 500):
                chunk = selected[start:start+500]
                placeholders = ",".join("?" for _ in chunk)
                states.update((row["id"], row["state"]) for row in db.execute(
                    f"SELECT id,state FROM delivery WHERE id IN ({placeholders})", chunk))
        counts = Counter(states.values())
        blocked = sum(state == "ready" and results.get(identifier) == "blocked" for identifier, state in states.items())
        return {"active": active, "total": len(selected),
                "confirmed": counts["confirmed"], "ready": counts["ready"] - blocked,
                "uncertain": counts["uncertain"], "sending": counts["sending"],
                "blocked": blocked, "cancelled": counts["cancelled"], "rejected": counts["rejected"],
                "error": error}

    def close(self):
        self.stop()
        if self.thread:
            self.thread.join(timeout=30)


def acknowledge_restore(database, reader):
    fresh_read(database, reader)
    with storage.connection(database) as db:
        scan = sync.latest_scan(db)
        if not scan or scan["state"] != "complete" or scan["counts"].get("unresolved"):
            raise ValueError("Complete the collection mapping before acknowledging the restore.")
        db.execute("UPDATE settings SET value_json='false',revision=revision+1 WHERE key='restore_review_required'")


def dismiss(database, delivery_id):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        item = delivery_row(db, delivery_id)
        if item["state"] != "uncertain":
            raise ValueError("Only uncertain outcomes can be dismissed.")
        if not item["attempts"] or item["attempts"][-1]["event"] != "dismissed from active review":
            record_attempt(db, item, "dismissed from active review")
