"""Send finished decks again, for example to another Anki profile. Nothing is made anew.

A deck is what the confirmed exports say it is, so there is no second list to keep in step. The old cards and their
receipts stay as they are. Copies exist only while they are sent, and those that did not arrive are removed again.
"""

import json

from . import drafts, registry, storage, sync

COPY = "copy_of"  # In field_meta: the exported card that this one repeats.


def label(purpose):
    """A card that was added again after a deletion is the plain card of its word in any other profile."""
    return "" if purpose == registry.AGAIN else purpose


def as_copy(draft):
    """The exported card as it would be sent now. Its deck and note type belong to the earlier profile."""
    purpose = label(draft["purpose"])
    reason = None if not purpose else "Another meaning from an earlier deck." if draft["reason"] == registry.AGAIN_REASON else draft["reason"]
    return dict(draft, purpose=purpose, reason=reason, target={})


def present(db):
    """A test whether a card, given as (word, label), must stay out of the profile in use."""
    here = storage.encode(sync.profile_sources(db))
    sent, notes = set(), {}
    for row in db.execute("""SELECT COALESCE(t.merged_into,t.id) AS word,d.purpose,e.remote_note_id AS note FROM delivery e
                             JOIN draft d ON d.id=e.draft_id JOIN term t ON t.id=d.term_id
                             WHERE e.state='confirmed' AND e.source IN (SELECT value FROM json_each(?))""", (here,)):
        sent.add((row["word"], label(row["purpose"])))
        notes.setdefault(row["word"], set()).add(row["note"])
    waiting = {(row["word"], label(row["purpose"])) for row in db.execute(
        """SELECT COALESCE(t.merged_into,t.id) AS word,d.purpose FROM draft d JOIN term t ON t.id=d.term_id
           WHERE d.state IN ('draft','approved')""")}
    seen = {row[0] for row in db.execute(
        """SELECT DISTINCT COALESCE(t.merged_into,t.id) FROM observation o JOIN term t ON t.id=o.term_id
           WHERE o.source IN (SELECT value FROM json_each(?))""", (here,))}
    ignored = {row[0] for row in db.execute("SELECT id FROM term WHERE ignored_at IS NOT NULL")}

    def test(word, purpose):
        if word in ignored or (word, purpose) in sent or (word, purpose) in waiting:
            return True
        if word in seen:
            found = sync.matching_observations(db, word)
            # Another meaning may join the word's own card from here. Beside a foreign note it could be there twice.
            if found and (not purpose or any(row["current"] and row["note_id"] not in notes.get(word, ()) for row in found)):
                return True
        return bool(registry.offline_anki_evidence(db, word))
    return test


def decks(database, only=None):
    """Every deck that got cards from here, newest first, with the cards that the profile in use does not have yet."""
    with storage.connection(database) as db:
        result, names, here = {}, sync.source_names(db), sync.profile_sources(db)
        for row in db.execute(
                """SELECT e.source,json_extract(e.snapshot_json,'$.deck.name') AS name,e.confirmed_at,d.id,d.purpose,
                          json_extract(e.snapshot_json,'$.profile') AS profile,root.id AS word,root.display
                   FROM delivery e JOIN draft d ON d.id=e.draft_id JOIN term t ON t.id=d.term_id
                   JOIN term root ON root.id=COALESCE(t.merged_into,t.id) WHERE e.state='confirmed' ORDER BY d.id"""):
            key = row["source"], row["name"]
            if only and key != only:
                continue
            deck = result.setdefault(key, {"source": row["source"], "name": row["name"], "cards": {}, "last": "",
                                           "profile": names.get(row["source"], row["profile"]), "here": row["source"] in here})
            deck["cards"][row["word"], label(row["purpose"])] = row["id"], row["display"]  # The newest version of a card counts.
            deck["last"] = max(deck["last"], row["confirmed_at"])
        stays_out = present(db)
        for deck in result.values():
            cards = deck.pop("cards")
            deck.update(total=len(cards), words=[word for _, word in cards.values()][:6],
                        missing=[draft_id for key, (draft_id, _) in cards.items() if not stays_out(*key)])
        return sorted(result.values(), key=lambda deck: deck["last"], reverse=True)


def deck(database, source, name):
    found = decks(database, (source, name))
    if not found:
        raise ValueError("Choose one of the decks on this page.")
    return found[0]


def copy(database, ids):
    """Open copies of exported cards with all their text and media, as (card, revision)."""
    result = []
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        stays_out = present(db)
        for old_id in ids:
            old = as_copy(drafts.get(db, old_id))
            term = registry.canonical_term(db, old["term_id"])
            if stays_out(term["id"], old["purpose"]):
                continue
            draft_id = registry.create_draft(db, term, old["purpose"], old["reason"])
            registry.copy_card(db, old_id, draft_id)
            meta = {name: value for name, value in old["field_meta"].items() if name != "describe"}
            if "image" in meta:
                meta["image"] = {name: value for name, value in meta["image"].items() if name != "trial"}
            db.execute("UPDATE draft SET field_meta_json=? WHERE id=?", (storage.encode({**meta, COPY: old_id}), draft_id))
            result.append((draft_id, drafts.get(db, draft_id)["revision"]))
    return result


def tidy(database, ids=None):
    """Remove copies that were not sent. The originals can be sent again at any time. Unclear ones stay protected.
    Without ids, after a restart, only copies that never reached Anki's door."""
    kept = ("sending", "uncertain") if ids is not None else ("sending", "uncertain", "rejected", "confirmed")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        for row in db.execute(
                f"""SELECT id FROM draft WHERE state IN ('draft','approved') AND json_extract(field_meta_json,'$.{COPY}') IS NOT NULL
                    AND (:ids IS NULL OR id IN (SELECT value FROM json_each(:ids)))
                    AND NOT EXISTS (SELECT 1 FROM delivery e WHERE e.draft_id=draft.id
                                    AND e.state IN (SELECT value FROM json_each(:kept)))""",
                {"ids": None if ids is None else json.dumps(list(ids)), "kept": json.dumps(kept)}).fetchall():
            storage.cancel_ready(db, row["id"])
            db.execute("""UPDATE draft SET state='rejected',approved_revision=NULL,revision=revision+1,updated_at=?
                          WHERE id=?""", (storage.now(), row["id"]))
