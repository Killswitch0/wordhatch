"""Bring an accepted new version of a card to the note that this app made in Anki.

The learner sees each field as it is in Anki now and as it will be, and confirms exactly that. Only these fields are
written. The note, its cards and their review history stay. Writing the same text twice changes nothing more, so after a
lost answer the note is simply read again.
"""

from html import unescape
import re
from unicodedata import normalize

from . import drafts, exports, media, storage, sync
from .anki import AnkiPreDispatchError, AnkiReadError, AnkiRPCError
from .identity import normalize as identify

NOT_APPLIED = (1001, 1002, 1003, 1004, 1005, -32602)
UNSURE = ("Anki did not confirm the change, so the card here is still the old one. Open this page again. "
          "It shows what the note says now.")
FILE = re.compile(r'\[sound:([^\]]+)\]|<img[^>]*\ssrc="([^"]+)"[^>]*>')


class StillRecording(ValueError):
    """The new text is not read out yet, which takes a few seconds."""


def equal(first, second):
    return normalize("NFC", first) == normalize("NFC", second)


def bind(html, assets, names):
    """Use the names that the files have in Anki."""
    for asset in assets:
        html = html.replace(exports.media_markup(asset["slot"], asset["name"]),
                            exports.media_markup(asset["slot"], names.get(asset["digest"], asset["name"])))
    return html


def readable(html, digests):
    """A field for the page: plain text and the files that this app knows."""
    files = [{"digest": digests.get(sound or picture), "image": bool(picture)} for sound, picture in FILE.findall(html)]
    text = re.sub(r"<[^>]*>", "", re.sub(r"<br\s*/?>|</(?:div|p)>", "\n", FILE.sub("", html)))
    return {"text": unescape(text).strip(), "files": [file for file in files if file["digest"]],
            "unknown": any(not file["digest"] for file in files)}


def receipt(db, draft):
    row = db.execute("SELECT id FROM delivery WHERE draft_id=? AND state='confirmed'", (draft["id"],)).fetchone()
    if draft["state"] != "exported" or not row:
        raise ValueError("This card is not in Anki.")
    return exports.delivery_row(db, row["id"])


def plan(database, reader, draft_id):
    """Compare the new version with the note as it is in Anki now. Changes nothing."""
    if not (reader.allow_writes and reader.allow_media):
        raise ValueError("Anki is connected without the right to change notes and add pictures.")
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        item, binding = receipt(db, draft), sync.get_binding(db)
        trial = drafts.check_version(draft, None)
        if drafts.unspoken(draft):
            raise StillRecording("The new text is still being recorded.")
        new = drafts.proposed(db, draft)
    if not binding or binding["source"] != item["source"]:
        raise ValueError(exports.other_profile(item))
    slots = {asset["slot"] for asset in new["assets"]}
    silent = [asset for asset in draft["assets"] if asset["slot"] not in slots and new["fields"][drafts.SPOKEN[asset["slot"]]]]
    if silent:
        error = trial.get("audio", {}).get(silent[0]["slot"], {}).get("error", "")
        raise ValueError(f"The new text has no recording yet, and the old one says something else. {error}".strip())
    content, names = item["snapshot"], item["media_bindings"]
    fields, mapping = content["note_type"]["fields"], draft["target"]["mapping"]
    old_text, old_files = exports.card_fields(draft, mapping, fields)
    new_text, new_files = exports.card_fields(new, mapping, fields)
    session = reader.open_session(content["profile"])
    note = reader.read_note(content["profile"], session, item["remote_note_id"])
    if note is None:
        raise ValueError("This note was deleted in Anki. Check Anki in the Library, then use Add it again.")
    changed = [name for name in fields if new_text[name] != old_text[name]]
    if (note["noteType"].get("id") != content["note_type"]["id"] or content["marker"] not in note["tags"]
            or not {*changed, mapping["term"]} <= set(note["fields"])):
        raise ValueError("The app can't be sure that this is still its own note, because its note type, fields or tags "
                         "were changed in Anki. Save the picture and change the note there.")
    try:
        word = identify(sync.extract_field(note["fields"][mapping["term"]]), draft["language"]).key
    except ValueError:
        word = None
    if word not in {draft["key"], *draft["alias_keys"]}:
        raise ValueError("The word on this note was changed in Anki, so the new version may not fit it.")
    digests = {name: digest for digest, name in names.items()} | {file["name"]: file["digest"] for file in [*old_files, *new_files]}
    changes = []
    for name in changed:
        now, after = note["fields"][name], bind(new_text[name], new_files, names)
        changes.append({"field": name, "now": readable(now, digests), "after": readable(after, digests),
                        "edited": not equal(now, bind(old_text[name], old_files, names)) and not equal(now, after)})
    before = {name: note["fields"][name] for name in changed}
    facts = [item["source"], note["id"], draft["revision"], drafts.version(trial), before, new_text]
    return {"id": draft_id, "word": draft["fields"]["term"], "term_id": draft["term_id"], "profile": content["profile"],
            "item": item, "changes": changes, "session": session, "before": before, "version": drafts.version(trial),
            "revision": draft["revision"], "text": {name: new_text[name] for name in changed},
            "files": [file for file in new_files
                      if any(exports.media_markup(file["slot"], file["name"]) in new_text[name] for name in changed)],
            "fingerprint": drafts.selection_fingerprint(facts)}


def place_files(database, reader, wanted):
    """Put pictures and recordings into Anki before the note names them. Nothing there is replaced or deleted."""
    profile, session, files = wanted["item"]["snapshot"]["profile"], wanted["session"], wanted["files"]
    data = {file["digest"]: media.read_bytes(database, file) for file in files}
    names = {file["digest"]: wanted["item"]["media_bindings"].get(file["digest"], file["name"]) for file in files}
    sizes = {file["digest"]: file["byte_count"] for file in files}
    if not files:
        return names
    found = reader.media_get(profile, session, {name: sizes[digest] for digest, name in names.items()})
    missing = {file["name"]: file for file in files if found[names[file["digest"]]] != data[file["digest"]]}
    if missing:
        stored = reader.media_store(profile, session, {name: data[file["digest"]] for name, file in missing.items()})
        for name, file in missing.items():
            if isinstance(stored[name], Exception) or not exports.safe_remote_name(stored[name], file["format"]):
                raise ValueError("Anki did not take the new picture or recording. The note was not changed. Try again.")
            names[file["digest"]] = stored[name]
        again = {names[file["digest"]]: file for file in missing.values()}
        found = reader.media_get(profile, session, {name: file["byte_count"] for name, file in again.items()})
        if any(found[name] != data[file["digest"]] for name, file in again.items()):
            raise ValueError("Anki did not take the new picture or recording. The note was not changed. Try again.")
    return names


def check_unchanged(db, wanted):
    draft = drafts.get(db, wanted["id"])
    if draft["revision"] != wanted["revision"] or draft["state"] != "exported":
        raise ValueError("The card changed here in the meantime. Open it again.")
    drafts.check_version(draft, wanted["version"])
    return draft


def save(database, reader, wanted):
    """Write the confirmed fields, read them back, and only then save the new version here."""
    item, note_id = wanted["item"], wanted["item"]["remote_note_id"]
    profile, session = item["snapshot"]["profile"], wanted["session"]
    names = place_files(database, reader, wanted)
    after = {name: bind(html, wanted["files"], {**item["media_bindings"], **names}) for name, html in wanted["text"].items()}
    note = reader.read_note(profile, session, note_id)
    if note is None or any(note["fields"].get(name) != html for name, html in wanted["before"].items()):
        raise ValueError("The note was changed in Anki just now. The app changed nothing. Look at it again.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        storage.guard_term_edits(db, check_unchanged(db, wanted)["term_id"])
        exports.record_attempt(db, exports.delivery_row(db, item["id"]), "note update requested", note_id=note_id, fields=sorted(after))
        db.execute("UPDATE delivery SET media_json=? WHERE id=?", (storage.encode({**item["media_bindings"], **names}), item["id"]))

    def arrived():
        try:
            now = reader.read_note(profile, session, note_id)
        except AnkiReadError as exc:
            raise ValueError(UNSURE) from exc
        return now is not None and all(equal(now["fields"].get(name, ""), html) for name, html in after.items())

    if any(not equal(note["fields"][name], html) for name, html in after.items()):
        try:
            reader.update_note(profile, session, note_id, after)
        except AnkiPreDispatchError as exc:
            raise ValueError("Anki changed before the note was reached. Nothing was changed. Try again.") from exc
        except AnkiRPCError as exc:
            if exc.code == 1003:
                raise ValueError("This note is open in an Anki editor. Close it there and try again. Nothing was changed.") from exc
            if exc.code in NOT_APPLIED:
                raise ValueError(f"Anki refused the change (code {exc.code}). Nothing was changed.") from exc
        except AnkiReadError:
            pass  # The answer is lost, not necessarily the change. The note itself tells.
    if not arrived():
        raise ValueError(UNSURE)
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        drafts.apply_trial(db, check_unchanged(db, wanted))
        exports.record_attempt(db, exports.delivery_row(db, item["id"]), "note updated", note_id=note_id, fields=sorted(after))
