"""The one confirmation before cards go to Anki.

It is built from a live look at Anki, and built again when the learner confirms. Any difference in the
profile, decks, note type or cards gives another fingerprint, and then nothing is sent.
"""

import hashlib
import unicodedata

from . import decks, drafts, exports, overview, reuse, storage, sync


def refusal(db, reader, draft, revision):
    """Why this card cannot be sent now, or None."""
    if draft["revision"] != revision:
        return "It changed just now. Check it and add it again."
    status = overview.anki_status(db, reader)
    if status.get("unreadable") or status.get("unsure_decks"):
        return "Review unresolved Anki notes or ambiguous deck coverage in Anki mapping before export."
    kind, message = overview.card_state(db, draft)
    if kind != "ready":
        return message
    target = overview.card_target(db, draft)
    if not target:
        return "Choose a note type for this language in Anki setup."
    try:
        _, attachments = exports.card_fields(draft, target["mapping"], [])
    except ValueError as exc:
        return str(exc)
    if attachments and not reader.allow_media:
        return "Media export awaits media validation or explicit enablement."
    return None


def left_out(db, term_ids):
    """Count words from the same pastes that stay out because this profile or the learner already has them."""
    rows = db.execute(
        """SELECT DISTINCT t.id,t.ignored_at FROM occurrence o JOIN term a ON a.id=o.term_id
           JOIN term t ON t.id=COALESCE(a.merged_into,a.id)
           WHERE o.state!='superseded' AND t.id NOT IN (SELECT value FROM json_each(:terms)) AND o.batch_id IN (
               SELECT batch_id FROM occurrence WHERE state!='superseded'
               AND term_id IN (SELECT id FROM term WHERE COALESCE(merged_into,id) IN (SELECT value FROM json_each(:terms))))""",
        {"terms": storage.encode(sorted(term_ids))}).fetchall()
    from .registry import offline_anki_evidence
    return sum(bool(row["ignored_at"] or sync.matching_observations(db, row["id"]) or sync.receipts(db, row["id"])
                    or offline_anki_evidence(db, row["id"])) for row in rows)


def describe_type(record):
    return {"id": record["id"], "name": record["name"], "fields": [field["name"] for field in record["fields"]],
            "templates": [template["name"] for template in record["templates"]]}


def build(database, reader, selections, *, batch=None, deck=None):
    """With a batch, plan an automatic export: its cards may not be finished yet, so none are listed.
    With a deck from reuse.py, the cards are exported ones that will be copied."""
    from .registry import canonical_term
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
        if not binding:
            raise ValueError("Connect Anki first.")
        checked = drafts.catalog(db)["finished_at"]
        if not checked:
            raise ValueError(f"The Anki profile {binding['profile']} is still being checked. Nothing was added. "
                             "Try again in a moment.")
        cards, problems, used, terms = [], [], {}, set()
        for draft_id, revision in dict.fromkeys(selections):
            draft = drafts.get(db, draft_id)
            if deck:
                draft = reuse.as_copy(draft)
            reason = refusal(db, reader, draft, revision)
            if reason:
                problems.append({"word": draft["fields"]["term"], "reason": overview.plain(reason)})
                continue
            cards.append({"id": draft_id, "revision": revision, "word": draft["fields"]["term"]})
            terms.add(canonical_term(db, draft["term_id"])["id"])
            note_type = overview.card_target(db, draft)["note_type_id"]
            used[note_type] = used.get(note_type, 0) + 1
        if batch:
            target = overview.destination(db)["target"]
            if not target:
                raise ValueError("Choose a note type in Anki setup first.")
            used = {target["note_type_id"]: 0}
            status = overview.anki_status(db, reader)
            if status.get("unreadable") or status.get("unsure_decks"):
                raise ValueError("First decide about the unclear Anki notes or decks shown on this page.")
            if db.execute("SELECT 1 FROM settings WHERE key='restore_review_required' AND value_json='true'").fetchone():
                raise ValueError("First check the restored backup against Anki.")
        elif not cards:
            raise ValueError("Nothing can be added now. " + (problems[0]["reason"] if problems else
                                                             "Tick at least one ready card."))
        duplicates = deck["total"] - len(deck["missing"]) if deck else left_out(db, terms)
        made_here = {row["deck_id"] for row in db.execute(
            "SELECT deck_id FROM deck_creation WHERE source=? AND state='confirmed'", (binding["source"],))}
    live_decks, live_types = reader.read_destination(binding["profile"], sorted(used))
    note_types = [dict(describe_type(record), count=used[identifier])
                  for identifier, record in sorted(live_types.items())]
    facts = {"source": binding["source"], "profile": binding["profile"], "note_types": note_types,
             "cards": [[card["id"], card["revision"]] for card in cards], "batch": batch,
             "from": [deck["source"], deck["name"]] if deck else None,
             "decks": sorted([deck["id"], deck["name"], deck["kind"]] for deck in live_decks.values())}
    choices = sorted((dict(id=deck["id"], name=deck["name"], made_here=deck["id"] in made_here)
                      for deck in live_decks.values() if deck["kind"] == "normal"
                      and (binding["included_decks"] is None or deck["id"] in binding["included_decks"])),
                     key=lambda deck: deck["name"].casefold())
    names = [deck["name"] for deck in live_decks.values()]
    return {"profile": binding["profile"], "source": binding["source"], "cards": cards, "problems": problems,
            "duplicates": duplicates, "note_types": note_types, "decks": choices, "names": names, "checked": checked,
            "suggested": decks.suggest(names, deck["name"] if deck else "New vocabulary " + storage.now()[:10]), "deck": deck,
            "several": any(len(item["templates"]) > 1 for item in note_types),
            "fingerprint": hashlib.sha256(storage.encode(facts).encode()).hexdigest()}


def choose(plan, form):
    """Turn the learner's choice into one exact destination. There is no fallback deck."""
    result = {"profile": plan["profile"], "source": plan["source"]}
    if form.get("destination") == "new":
        name = unicodedata.normalize("NFC", form.get("deck_name", "").strip())
        decks.paths(name)
        if name.casefold() in {taken.casefold() for taken in plan["names"]}:
            raise ValueError(decks.TAKEN)
        return dict(result, kind="new", name=name, deck_id=None)
    if form.get("destination") == "existing":
        deck = next((deck for deck in plan["decks"] if deck["id"] == form.get("deck_id")), None)
        if not deck:
            raise ValueError("Choose one of your decks, or make a new one.")
        if form.get("confirm_existing") != "yes":
            raise ValueError(f"Tick the box to confirm that the cards go into “{deck['name']}”.")
        return dict(result, kind="existing", name=deck["name"], deck_id=deck["id"])
    raise ValueError("Choose where the cards go.")
