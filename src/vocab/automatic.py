"""Automatic export of one batch. The learner confirms the profile, deck and note type once, for that batch only.

The permission is saved with the batch id. Before every export it is compared with a live look at Anki, and any
difference ends it. The cards stay in the app, and only the learner can give a new permission.
"""

import json
from time import monotonic

from . import confirmation, describer, drafts, exports, overview, storage, sync
from .anki import AnkiReadError, AnkiRPCError

KEY = "auto_export:"
OPEN = ("armed", "waiting", "sending")
ROUNDS = 3          # Tries without a new card in Anki, or without a newly finished part, before giving up.
PAUSE_SECONDS = 30


class Changed(ValueError):
    """What the learner approved is no longer what is there."""


def records(db):
    """Permissions and results that are still on the page, oldest first."""
    rows = db.execute("SELECT key,value_json FROM settings WHERE key LIKE ?", (KEY + "%",)).fetchall()
    found = [dict(json.loads(row["value_json"]), batch=int(row["key"].removeprefix(KEY))) for row in rows]
    return sorted((item for item in found if item["state"] != "closed"), key=lambda item: item["batch"])


def get(db, batch_id):
    return next((item for item in records(db) if item["batch"] == batch_id), None)


def move(database, batch_id, states, **changes):
    """Change a record only if it is still in one of these states, so a cancel always wins."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        record = get(db, batch_id)
        if not record or record["state"] not in states:
            return None
        record.update(changes)
        storage.set_setting(db, f"{KEY}{batch_id}", {name: value for name, value in record.items() if name != "batch"})
        return record


def arm(database, batch_id, plan, destination, *, pictures=False):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        batch = db.execute("SELECT confirmed_at FROM batch WHERE id=?", (batch_id,)).fetchone()
        if not batch or not batch["confirmed_at"]:
            raise ValueError("Choose a paste that was added.")
        current = get(db, batch_id)
        if current and current["state"] in OPEN:
            raise ValueError("Automatic export is already on for this paste.")
        storage.set_setting(db, f"{KEY}{batch_id}", {
            "state": "armed", "destination": destination, "note_type": plan["note_types"][0],
            "target": overview.destination(db)["target"], "pictures": pictures, "armed_at": storage.now(),
            "rounds": 0, "added": 0, "reason": None, "summary": None})


def dismiss(database, batch_id):
    move(database, batch_id, ("done", "stopped"), state="closed")


def card_ids(db, batch_id):
    """New cards from this batch, including exported ones. Words that already waited from another paste stay out."""
    return [row[0] for row in db.execute(
        """SELECT DISTINCT d.id FROM occurrence o JOIN draft d ON d.id=json_extract(o.decision_json,'$.draft_id')
           WHERE o.batch_id=? AND o.state!='superseded' AND json_extract(o.decision_json,'$.category')='new'
           ORDER BY d.id""", (batch_id,))]


def exported(db, record):
    """{draft: delivery} for cards of this batch that are, or may be, in the approved deck."""
    rows = db.execute("""SELECT id,draft_id FROM delivery WHERE state IN ('confirmed','uncertain')
                         AND draft_id IN (SELECT value FROM json_each(?)) ORDER BY id""",
                      (storage.encode(card_ids(db, record["batch"])),)).fetchall()
    found = {row["draft_id"]: exports.delivery_row(db, row["id"]) for row in rows}
    return {draft_id: item for draft_id, item in found.items()
            if item["snapshot"]["deck"]["name"] == record["destination"]["name"]}


class AutoExport:
    """Works on the preparation thread, after each round of card making."""

    def __init__(self, database, pilot, sender):
        self.database, self.pilot, self.sender = database, pilot, sender
        self.reader = sender.reader
        self.next_try = None
        self.retries = {}  # Batch: how often failed parts were tried again, and when the next time is.

    def open(self):
        with storage.connection(self.database) as db:
            return [record for record in records(db) if record["state"] in OPEN]

    def draft_ids(self):
        with storage.connection(self.database) as db:
            return [identifier for record in records(db) if record["state"] in OPEN
                    for identifier in card_ids(db, record["batch"])]

    def pause(self):
        """Seconds until the next try, or None when only an event can move things on."""
        return None if self.next_try is None else max(0.1, self.next_try - monotonic())

    def later(self):
        self.next_try = monotonic() + PAUSE_SECONDS

    def cancel(self, batch_id):
        if move(self.database, batch_id, ("sending",), cancelled=True):
            self.sender.stop()
        else:
            move(self.database, batch_id, ("armed", "waiting"), state="closed")
        self.pilot.wake()

    def advance(self):
        self.next_try = None
        for record in self.open():
            if self.sender.active():
                return  # Its end wakes this thread again.
            try:
                with storage.connection(self.database) as db:
                    if db.execute("""SELECT 1 FROM settings WHERE key='restore_review_required'
                                     AND value_json='true'""").fetchone():
                        raise Changed("You restored a backup, so the permission is no longer valid.")
                self.settle(record) if record["state"] == "sending" else self.export(record)
            except Changed as exc:
                self.finish(record, str(exc))

    def cards(self, record):
        with storage.connection(self.database) as db:
            ids = card_ids(db, record["batch"])
        return overview.open_drafts(self.database, None, ids=ids)

    def lacks(self, draft, record):
        return self.pilot.needs(draft, pictures=record["pictures"])

    def export(self, record):
        batch_id = record["batch"]
        with storage.connection(self.database) as db:
            state = db.execute("SELECT state FROM batch WHERE id=?", (batch_id,)).fetchone()["state"]
        if state in ("saved", "processing"):
            return
        cards = self.cards(record)
        if any(describer.waiting(card) for card in cards):
            return  # The next answer wakes this thread again.
        if any(self.pilot.steps(card) for card in cards):
            return self.pilot.wake()  # Something is new since the last round.
        failed = [card for card in cards if card["kind"] in ("ready", "meaning", "media") and self.lacks(card, record)]
        tries, due = self.retries.get(batch_id, (0, None))
        if failed and tries < ROUNDS - 1:
            if due is None:
                self.retries[batch_id] = tries, monotonic() + PAUSE_SECONDS
            elif monotonic() >= due:
                self.retries[batch_id] = tries + 1, None
                self.pilot.forget_failures({card["id"] for card in failed})
                return self.pilot.wake()
            return self.later()
        selections = [(card["id"], card["revision"]) for card in cards
                      if card["kind"] == "ready" and not self.lacks(card, record)]
        if not selections:
            left = any(describer.KEY in card["field_meta"] for card in cards)
            return self.finish(record, "The words got no description." if left else None)
        try:
            destination = self.verify(record)
        except Changed:
            raise
        except (AnkiReadError, ValueError) as exc:
            return self.wait(record, overview.plain(str(exc)), offline=bool(self.pilot.watch.problem))
        if destination and move(self.database, batch_id, ("armed", "waiting"), state="sending", reason=None):
            try:
                self.sender.start(selections, destination)
            except ValueError:  # The learner started an export a moment ago. That one goes first.
                move(self.database, batch_id, ("sending",), state="armed")
                self.later()

    def verify(self, record):
        """Compare the permission with Anki as it is now. Returns the exact destination, or None to look again."""
        wanted = record["destination"]
        watch = self.pilot.watch
        watch.check()
        if watch.problem:
            raise AnkiReadError(watch.problem)
        if watch.open != wanted["profile"]:
            raise Changed(f"Anki has the profile {watch.open} open, and you approved {wanted['profile']}.")
        if not self.pilot.anki_lock.acquire(blocking=False):
            self.later()
            return None
        try:
            with storage.connection(self.database) as db:
                binding = sync.get_binding(db)
            if not binding or (binding["profile"], binding["source"]) != (wanted["profile"], wanted["source"]):
                raise Changed("The Anki setup of this profile changed.")
            # A complete read: it refreshes duplicates and settles cards that an earlier try left unsure.
            exports.recheck(self.database, self.reader, exports.fresh_read(self.database, self.reader))
            approved = record["note_type"]
            try:
                live_decks, types = self.reader.read_destination(wanted["profile"], [approved["id"]])
            except AnkiRPCError as exc:
                if exc.code == 1001:
                    raise Changed(f"The note type {approved['name']} is no longer in Anki.") from exc
                raise
            with storage.connection(self.database) as db:
                same_target = overview.destination(db)["target"] == record["target"]
                made = db.execute("""SELECT deck_id FROM deck_creation WHERE source=? AND name=? AND state='confirmed'
                                     AND created_at>=? ORDER BY id DESC LIMIT 1""",
                                  (wanted["source"], wanted["name"], record["armed_at"])).fetchone()
                asked = db.execute("""SELECT 1 FROM deck_creation WHERE source=? AND name=?
                                      AND state IN ('sending','uncertain')""", (wanted["source"], wanted["name"])).fetchone()
            now = confirmation.describe_type(types[approved["id"]])
            if not same_target or now != {name: approved[name] for name in now}:
                raise Changed("The note type or its fields changed.")
        finally:
            self.pilot.anki_lock.release()
        if wanted["kind"] == "new" and not made:
            if not asked and wanted["name"].casefold() in {deck["name"].casefold() for deck in live_decks.values()}:
                raise Changed(f"A deck called “{wanted['name']}” already exists now, and you asked for a new one.")
            return wanted
        deck_id = made["deck_id"] if wanted["kind"] == "new" else wanted["deck_id"]
        deck = live_decks.get(deck_id)
        if not deck or (deck["name"], deck["kind"]) != (wanted["name"], "normal"):
            raise Changed(f"The deck “{wanted['name']}” is not in Anki any more, or its name changed.")
        return dict(wanted, kind="existing", deck_id=deck_id)

    def wait(self, record, reason, *, offline):
        """Keep everything and try again. Only a closed Anki may be waited for without end."""
        rounds = record["rounds"] if offline else record["rounds"] + 1
        if rounds >= ROUNDS:
            return self.finish(record, reason)
        move(self.database, record["batch"], OPEN, state="waiting", rounds=rounds, reason=reason)
        self.later()

    def settle(self, record):
        """An export ended, or the app restarted in the middle of one. Saved deliveries say what happened."""
        with storage.connection(self.database) as db:
            added = sum(item["state"] == "confirmed" for item in exported(db, record).values())
        problem = self.sender.error
        if record.get("cancelled"):
            return self.finish(record, "You stopped it.")
        left = [card for card in self.cards(record) if card["kind"] == "ready" and not self.lacks(card, record)]
        if not left:
            return self.finish(record)
        rounds = 0 if added > record["added"] else record["rounds"] + 1
        if rounds >= ROUNDS:
            return self.finish(record, problem)
        self.pilot.watch.check()
        move(self.database, record["batch"], ("sending",), state="waiting", rounds=rounds, added=added,
             reason=overview.plain(self.pilot.watch.problem or problem or "Some cards did not get through."))
        self.later()

    def finish(self, record, reason=None):
        summary = self.summary(record)
        move(self.database, record["batch"], OPEN, state="stopped" if reason else "done", reason=reason, summary=summary)
        self.sender.dismiss()  # The summary replaces the message about one export.

    def summary(self, record):
        """What happened to every word of the batch, from saved data."""
        sent = dict(self.sender.problems)
        left = {}
        with storage.connection(self.database) as db:
            deliveries = exported(db, record)
            words = db.execute("""SELECT state,json_extract(decision_json,'$.category') AS category,
                                  json_extract(decision_json,'$.action') AS action FROM occurrence
                                  WHERE batch_id=? AND state!='superseded'""", (record["batch"],)).fetchall()
        opened = self.cards(record)
        cards = [card for card in opened if card["kind"] != "known"]
        known = len(opened) - len(cards)
        for card in cards:
            if card["id"] in deliveries and deliveries[card["id"]]["state"] == "uncertain":
                continue
            lacking = self.lacks(card, record)
            if lacking:
                reason = "Could not be finished: no " + ", ".join(PARTS[part] for part in lacking) + "."
            elif card["kind"] != "ready":
                reason = card["message"]
            else:
                reason = sent.get(card["id"]) or self.last_reason(card["id"]) or "Finished, but not added."
            left.setdefault(overview.plain(reason), []).append(card["fields"]["term"])
        names = {state: [self.word(item["draft_id"]) for item in deliveries.values() if item["state"] == state]
                 for state in ("confirmed", "uncertain")}
        return {"words": len(words), "exported": len(names["confirmed"]), "unsure": names["uncertain"],
                "generated": len(names["confirmed"]) + len(names["uncertain"])
                + sum(card["kind"] == "ready" and not self.lacks(card, record) for card in cards
                      if card["id"] not in deliveries),
                "duplicates": known + sum(row["category"] == "duplicate" and row["state"] != "review"
                                           and row["action"] != "describe" for row in words),
                "undecided": sum(row["state"] == "review" for row in words),
                "failed": [{"reason": reason, "words": terms} for reason, terms in left.items()],
                "finished_at": storage.now()}

    def word(self, draft_id):
        with storage.connection(self.database) as db:
            return drafts.get(db, draft_id)["fields"]["term"]

    def last_reason(self, draft_id):
        with storage.connection(self.database) as db:
            row = db.execute("SELECT id FROM delivery WHERE draft_id=? ORDER BY id DESC LIMIT 1", (draft_id,)).fetchone()
            attempts = exports.delivery_row(db, row["id"])["attempts"] if row else []
        return next((attempt["reason"] for attempt in reversed(attempts) if attempt.get("reason")), None)

    def status(self):
        """For the page: each permission with its progress, and each result until it is dismissed."""
        with storage.connection(self.database) as db:
            found = records(db)
        for record in found:
            if record["state"] in OPEN:
                cards = self.cards(record)
                with storage.connection(self.database) as db:
                    sent = sum(item["state"] == "confirmed" for item in exported(db, record).values())
                record["total"] = len(cards) + sent
                record["made"] = sent + sum(card["kind"] == "ready" and not self.lacks(card, record) for card in cards)
        return found


PARTS = {"describe": "description",
         "text": "meaning or example", "ipa": "pronunciation", "audio": "recording", "image": "picture"}
