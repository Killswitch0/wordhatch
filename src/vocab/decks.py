"""Explicit deck creation with a durable preview and reconciliation."""

from itertools import count
import json
import unicodedata
from uuid import uuid4

from . import exports, storage, sync
from .anki import AnkiReadError, AnkiPreDispatchError, AnkiProfileMismatch


TAKEN = "Anki already has a deck with this name. Choose another name."


def paths(name):
    parts = name.split("::")
    # Anki drops double quotes from deck names, so the result would have another name.
    if (not name or len(name) > 255 or any(not part or part != part.strip() or ":" in part or '"' in part
                                          for part in parts)
            or any(unicodedata.category(char).startswith("C") for char in name)):
        raise ValueError("Use a deck name of up to 255 characters without quotes or single colons. "
                         "Write :: to put it inside another deck.")
    return ["::".join(parts[:index]) for index in range(1, len(parts) + 1)]


def get(db, identifier):
    row = db.execute("SELECT * FROM deck_creation WHERE id=?", (identifier,)).fetchone()
    if not row:
        raise ValueError("Unknown deck creation.")
    return dict(row, snapshot=json.loads(row["snapshot_json"]), attempts=json.loads(row["attempts_json"]))


def list_requests(database):
    with storage.connection(database) as db:
        return [get(db, row["id"]) for row in db.execute("SELECT id FROM deck_creation ORDER BY id DESC")]


def evidence(snapshot, name):
    by_name = {deck["name"]: deck for deck in snapshot.decks.values()}
    result = []
    for path in paths(name):
        different_case = [key for key in by_name if key.casefold() == path.casefold() and key != path]
        if different_case:
            raise ValueError("A differently cased deck path already exists.")
        deck = by_name.get(path)
        if deck and deck["kind"] != "normal":
            raise ValueError("A path component is a filtered deck.")
        result.append({"path": path, "id": deck["id"] if deck else None})
    return result


def matches_preview(item, observed):
    return all(current["path"] == expected["path"] and
               (expected["id"] is None or current["id"] == expected["id"])
               for expected, current in zip(item["snapshot"]["paths"], observed, strict=True))


def suggest(names, base):
    """A name that no deck uses yet, whatever its capitals."""
    taken = {name.casefold() for name in names}
    return next(name for number in count(1) if (name := base if number == 1 else f"{base} ({number})").casefold()
                not in taken)


def prepare(database, reader, name, *, new_only=False):
    """With new_only, an existing deck is an error and never a destination."""
    name = unicodedata.normalize("NFC", name)
    paths(name)
    snapshot = exports.fresh_read(database, reader)
    observed = evidence(snapshot, name)
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        binding = sync.get_binding(db)
        if binding["profile"] != snapshot.profile:
            raise ValueError("Collection binding changed.")
        if db.execute("SELECT 1 FROM settings WHERE key='restore_review_required' AND value_json='true'").fetchone():
            raise ValueError("Review restored data before creating decks.")
        existing = db.execute("""SELECT id FROM deck_creation WHERE source=? AND name=?
                                 AND state IN ('ready','sending','uncertain')""",
                              (binding["source"], name)).fetchone()
        if existing:
            if not new_only or get(db, existing["id"])["state"] != "ready":
                return existing["id"]
            db.execute("UPDATE deck_creation SET state='cancelled' WHERE id=?", (existing["id"],))
        if new_only and observed[-1]["id"]:
            raise ValueError(TAKEN)
        if observed[-1]["id"] and not all(part["id"] for part in observed):
            raise ValueError("An existing path is missing a parent deck. Refresh before proceeding.")
        state = "confirmed" if observed[-1]["id"] else "ready"
        return db.execute("""INSERT INTO deck_creation(request_id,source,name,snapshot_json,state,deck_id,created_at)
                             VALUES (?,?,?,?,?,?,?)""",
                          (uuid4().hex, binding["source"], name,
                           storage.encode({"profile": binding["profile"], "revision": binding["revision"],
                                           "paths": observed}), state, observed[-1]["id"], storage.now())).lastrowid


def finish(database, identifier, state, event, deck_id=None, **details):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        item = get(db, identifier)
        if item["state"] == "confirmed":
            return "confirmed"
        if item["state"] not in ("ready", "sending", "uncertain"):
            return item["state"]
        attempts = item["attempts"] + [{"event": event, "at": storage.now(), **details}]
        db.execute("UPDATE deck_creation SET state=?,deck_id=?,attempts_json=? WHERE id=?",
                   (state, deck_id, storage.encode(attempts), identifier))
    return state


def has_cards(snapshot, deck_id):
    return any(deck_id in (card["deck"]["id"], (card["homeDeck"] or {}).get("id")) for card in snapshot.cards.values())


def reconcile(database, reader, identifier, *, new_only=False):
    with storage.connection(database) as db:
        item = get(db, identifier)
        binding = sync.get_binding(db)
    if item["state"] not in ("sending", "uncertain"):
        return item["state"]
    if not binding or binding["source"] != item["source"] or binding["profile"] != item["snapshot"]["profile"]:
        return finish(database, identifier, "uncertain", "source mismatch", reason=exports.other_profile(item))
    try:
        snapshot = exports.fresh_read(database, reader)
        observed = evidence(snapshot, item["name"])
        provisional = next((attempt["deck_id"] for attempt in reversed(item["attempts"])
                            if attempt["event"] == "remote response"), None)
        if not matches_preview(item, observed) or (provisional and observed[-1]["id"] != provisional):
            return finish(database, identifier, "uncertain", "deck identity changed")
        if all(part["id"] for part in observed):
            # AnkiConnect answers with the existing deck when a name was taken a moment ago.
            if new_only and has_cards(snapshot, observed[-1]["id"]):
                return finish(database, identifier, "cancelled", "deck already has cards")
            return finish(database, identifier, "confirmed", "exact path observed", observed[-1]["id"])
    except AnkiProfileMismatch as exc:
        return finish(database, identifier, "uncertain", "profile mismatch", reason=str(exc))
    except (ValueError, AnkiReadError):
        pass
    return finish(database, identifier, "uncertain", "path outcome unknown")


def create(database, reader, identifier, *, new_only=False):
    with storage.connection(database) as db:
        item = get(db, identifier)
        binding = sync.get_binding(db)
    if item["state"] in ("sending", "uncertain"):
        return reconcile(database, reader, identifier, new_only=new_only)
    if item["state"] != "ready":
        return item["state"]
    if not reader.allow_writes:
        raise ValueError("Anki mutation is disabled.")
    if not binding or binding["source"] != item["source"] or binding["revision"] != item["snapshot"]["revision"]:
        raise ValueError("Collection binding changed. Preview again.")
    snapshot = exports.fresh_read(database, reader)
    observed = evidence(snapshot, item["name"])
    if observed[-1]["id"]:
        if new_only:
            raise ValueError(TAKEN)
        if not all(part["id"] for part in observed) or not matches_preview(item, observed):
            raise ValueError("Deck path or parent identity changed. Preview again.")
        return finish(database, identifier, "confirmed", "existing exact path", observed[-1]["id"])
    if observed != item["snapshot"]["paths"]:
        raise ValueError("Parent deck structure changed. Preview again.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        binding = sync.get_binding(db)
        current = get(db, identifier)
        if current["state"] != "ready":
            return current["state"]
        if (binding["source"] != item["source"] or binding["revision"] != item["snapshot"]["revision"]
                or binding["profile"] != snapshot.profile):
            raise ValueError("Collection binding changed.")
        attempts = current["attempts"] + [{"event": "sending", "at": storage.now()}]
        db.execute("UPDATE deck_creation SET state='sending',attempts_json=? WHERE id=?",
                   (storage.encode(attempts), identifier))
    try:
        result = reader.create_deck(snapshot.profile, snapshot.session, item["name"])
        with storage.connection(database) as db:
            db.execute("BEGIN IMMEDIATE")
            current = get(db, identifier)
            attempts = current["attempts"] + [{"event": "remote response", "at": storage.now(),
                                               "deck_id": result["id"]}]
            db.execute("UPDATE deck_creation SET attempts_json=? WHERE id=?", (storage.encode(attempts), identifier))
    except AnkiPreDispatchError:
        return finish(database, identifier, "ready", "proven not dispatched")
    except (AnkiReadError, OSError):
        return finish(database, identifier, "uncertain", "deck creation outcome unknown")
    return reconcile(database, reader, identifier, new_only=new_only)


def cancel(database, identifier):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("UPDATE deck_creation SET state='cancelled' WHERE id=? AND state='ready'",
                      (identifier,)).rowcount != 1:
            raise ValueError("Only an unsent deck request can be cancelled.")

def cancel_noncreation(database, reader, identifier, reason):
    reason = reason.strip()
    if not reason or len(reason) > 2000:
        raise ValueError("Enter a reason of up to 2,000 characters.")
    with storage.connection(database) as db:
        item = get(db, identifier)
        binding = sync.get_binding(db)
        if item["state"] != "uncertain":
            raise ValueError("Only uncertain deck requests can be closed this way.")
        exports.check_recovery_binding(item, binding)
        exports.check_noncreation_wait(item)
    snapshot = exports.fresh_read(database, reader)
    observed = evidence(snapshot, item["name"])
    if observed[-1]["id"] or not matches_preview(item, observed):
        raise ValueError("Deck path exists or its parent identity changed. Inspect before proceeding.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        current = get(db, identifier)
        if current != item or sync.get_binding(db) != binding:
            raise ValueError("Recovery evidence changed. Review again.")
        attempts = current["attempts"] + [{"event": "verified noncreation", "at": storage.now(), "reason": reason}]
        db.execute("UPDATE deck_creation SET state='cancelled',attempts_json=? WHERE id=?",
                   (storage.encode(attempts), identifier))
    return "cancelled"
