"""Cards written by an external AI. The learner carries the text from any AI chat, or describer.py exchanges it with Claude Code or Codex.

The app writes a request, and reads the answer like any other paste. This module decides what an answer may change.
The learner's own text, descriptions, pictures and approved cards change only after an explicit choice.
"""

import json
from pathlib import Path
import re

from . import drafts, registry, storage
from .drafts import same
from .identity import case_collision, normalize
from .parsing import parse_batch

PROMPT = Path(__file__).with_name("ai-prompt.md").read_text(encoding="utf-8")
REQUEST = "ai_request"  # The words of the last request, to notice what an answer forgot or added.
CHOICES = {"skip": "Leave it out", "use": "Use it on this card", "separate": "Make a separate card", "add": "Add it"}
REDO = """
Some items already have a card and need a new version of it. Only for these items, the following replaces the rule to copy my example. The example and the picture must show the same thing or scene, because I remember them together.

- With a `rejected_image_prompt`: the picture drawn from it did not show the meaning well. `problem` may say what was wrong, or what the new picture should show. Find out why. If the old description was already right, the image model cannot draw this subject this way, so take another subject instead of more words. Otherwise add the missing proof or replace what could be misread. Write a clearly different `image_prompt`. Write a new `example` about exactly what the new picture shows.
- With an `image_prompt`: I chose this picture myself. Copy the `image_prompt` unchanged. If my example already fits this picture, copy the example unchanged too. Otherwise write a new `example` about exactly what the picture shows.
- Keep my word in the same sense in both cases. Copy the meaning unchanged, unless it contradicts the new picture. Do not copy `rejected_image_prompt` or `problem` into your answer.
"""
HINT = re.compile(r"\s*[(\[\t:;=–—]|\s+-\s")
LABEL = 120


def key(word, language):
    return normalize(word, language).key


# The request

def entry(card):
    """One card as a line of the request, and what to look for in the answer."""
    fields, hint = card["fields"], card["field_meta"].get("describe", {}).get("hint")
    details = {"id": card["id"], "word": f"{fields['term']} ({hint})" if hint else fields["term"],
               "meaning": fields["answer"] or (not hint and card["purpose"]), "example": fields["example"]}
    word = {"word": fields["term"], "key": key(fields["term"], card["language"]), "card": card["id"]}
    if drafts.redescribed(card["field_meta"]):
        mark = card["field_meta"]["describe"]
        if "fit" in mark:
            details.update(drafts.trial_of(card).get("text", {}), image_prompt=mark["fit"])
            details["meaning"] = details.pop("answer", details["meaning"])
        else:
            details.update(rejected_image_prompt=mark["old"], problem=mark["problem"])
        word["redo"] = mark.get("id", True)
    return (json.dumps({name: value for name, value in details.items() if value}, ensure_ascii=False),
            word)


def message(entries, meaning_language="", redo=False):
    note = (f"\nWrite each new `meaning` as a short translation into the language with the code {meaning_language}.\n"
            if meaning_language else "")
    if redo:
        note += REDO
    return PROMPT + note + "\n" + "\n".join(entries) + "\n"


def request(database, lines, cards, meaning_language=""):
    """The master prompt with these words. Cards carry their number and text, so the answer finds them again."""
    with storage.connection(database) as db:
        language = registry.study_language(db)
        chosen = [drafts.get(db, draft_id) for draft_id in cards]
        entries, words = [], []
        for draft in chosen:
            if draft["state"] not in ("draft", "approved"):
                raise ValueError(f"{draft['fields']['term']} is not an open card any more. Reload the page.")
            line, word = entry(draft)
            entries.append(line)
            words.append(word)
        for line in lines:
            word = HINT.split(line, maxsplit=1)[0].strip() or line
            entries.append(line)
            words.append({"word": line, "key": key(word, language)})
        if not words:
            raise ValueError("Type or tick at least one word first.")
        storage.set_setting(db, REQUEST, words)
    return message(entries, meaning_language), len(words)


def is_request(text):
    return PROMPT.splitlines()[0] in text


def expected(card, word):
    """Whether the card still waits for the answer to this very question."""
    if not word.get("redo"):
        return True
    return drafts.redescribed(card["field_meta"]) and card["field_meta"]["describe"].get("id", True) == word["redo"]


def asked(db, batch):
    """Words of the last request that no other answer has brought back yet. An answer from describer.py knows its own."""
    own = json.loads(batch["options_json"]).get("asked")
    if own is not None:
        cards = [(word, drafts.get(db, word["card"])) for word in own]
        return [word for word, card in cards if (expected(card, word) if word.get("redo")
                                                 else card["state"] in ("draft", "approved"))]
    row = db.execute("SELECT value_json FROM settings WHERE key=?", (REQUEST,)).fetchone()
    return [word for word in (json.loads(row[0]) if row else []) if word.get("batch") in (None, batch["id"])]


def compare(db, batch, rows):
    """Return (requested words that are missing, locators of cards nobody asked for).

    Nothing is known to be missing, or None, if the answer belongs to another request.
    """
    if batch["parent_batch_id"]:
        return None, set()
    left, extra = asked(db, batch), set()
    for locator, word, details, language in rows:
        found = next((item for item in left if item.get("card") == details.get("card", -1)), None) or next(
            (item for item in left if item["key"] == key(word, language)), None)
        if found:
            left.remove(found)
        else:
            extra.add(locator)
    elsewhere = len(extra) == len(rows) and "asked" not in json.loads(batch["options_json"])
    return (None, set()) if elsewhere else (left, extra)


def wanted(db, batch, rows):
    """Cards nobody asked for are imported only if the learner chose them."""
    choices = json.loads(batch["options_json"]).get("choices", {})
    _, extra = compare(db, batch, rows)
    return [row for row in rows if row[0] not in extra or choices.get(row[0]) == "add"]


def received(db, batch):
    """Remember which requested words arrived, so that a second part of the answer is compared with the rest."""
    rows = parse_batch(batch).rows
    missing, _ = compare(db, batch, rows)
    waiting = asked(db, batch)
    if missing is not None:
        row = db.execute("SELECT value_json FROM settings WHERE key=?", (REQUEST,)).fetchone()
        storage.set_setting(db, REQUEST, [dict(word, batch=batch["id"]) if word in waiting and word not in missing else word
                                          for word in json.loads(row[0])])


# The answer

def open_cards(db, term_id):
    return [drafts.get(db, row["id"]) for row in db.execute(
        """SELECT id FROM draft WHERE term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
           AND state IN ('draft','approved') ORDER BY id""", (term_id, term_id))]


def generated(card, name="answer"):
    return card["field_meta"].get(name, {}).get("source") == "local-model"


def replaceable(card, name):
    """Blank text, or text from an AI that the learner never changed."""
    meta = card["field_meta"].get(name, {})
    return not meta.get("manual_lock") if not card["fields"][name].strip() else (
        meta.get("source") in ("local-model", "external"))


def fits(card, details, by_number):
    """Whether the card is about the same sense, or has no sense of its own that the learner chose."""
    if same(card["fields"]["answer"], details["meaning"]):
        return True
    mine = card["purpose"] and not by_number
    return not mine and (generated(card) or not card["fields"]["answer"].strip())


def question(card, details, by_number, batch_id):
    """Why the learner has to decide: (reason, choices with the default first). None if nothing of theirs is touched."""
    picture = card["field_meta"].get("image", {})
    if not fits(card, details, by_number):
        if card["field_meta"].get("answer", {}).get("batch") == batch_id:
            return "The answer has two meanings for this word. This is the second one.", ("separate", "skip")
        return (f"Your card has another meaning: “{card['fields']['answer'] or card['purpose']}”",
                ("skip", "use") if by_number else ("skip", "separate", "use"))
    if picture.get("prompt") == details["image_prompt"]:
        return None
    if picture.get("prompt_source") == "manual":
        return "You wrote the picture description of this card yourself.", ("skip", "use")
    if any(asset["slot"] == "image" and asset["provenance"].get("source") != "generated" for asset in card["assets"]):
        return "This card has your own picture.", ("skip", "use")
    if picture.get("manual_lock"):
        return "You removed the picture of this card.", ("skip", "use")
    if card["state"] == "approved":
        return "You already approved this card.", ("skip", "use")
    return None


def fill(db, card, details, batch_id):
    """Put an answer on a card. Text that the learner typed stays, also when they chose to use the description."""
    storage.guard_term_edits(db, card["term_id"])
    fields, meta, changed = card["fields"], card["field_meta"], []
    source = {"source": "external", "batch": batch_id, "at": storage.now(), "manual_lock": False}
    if not same(fields["answer"], details["meaning"]) and replaceable(card, "answer"):
        if details.get("example") and replaceable(card, "example"):
            fields["example"], meta["example"] = details["example"], source
            changed.append("example")
        fields["answer"], meta["answer"] = details["meaning"], source
        changed.append("answer")
    elif details.get("example") and not fields["example"].strip() and replaceable(card, "example"):
        fields["example"], meta["example"] = details["example"], source
        changed.append("example")
    drafts.mark_stale(db, card["id"], changed)
    prompt = details.get("image_prompt")
    if prompt is not None and (prompt != meta.get("image", {}).get("prompt") or not drafts.fixed_prompt(meta)):
        # The description is kept word for word, also when the learner edits it later.
        meta["image"] = {"prompt": prompt, "prompt_source": "external", "imported_prompt": prompt, "batch": batch_id}
        db.execute("""DELETE FROM draft_asset WHERE draft_id=? AND slot='image'
                      AND json_extract(provenance_json,'$.source')!='generated'""", (card["id"],))
        drafts.outdate_picture(db, card["id"], meta["image"])
        meta.pop("describe", None)
    elif not changed:
        return False
    storage.cancel_ready(db, card["id"])
    db.execute("""UPDATE draft SET fields_json=?,field_meta_json=?,state='draft',approved_revision=NULL,
                  revision=revision+1,updated_at=? WHERE id=?""",
               (storage.encode(fields), storage.encode(meta), storage.now(), card["id"]))
    return True


def place(db, batch, locator, identity, term, details):
    """Decide where one card of the answer goes. Called for the preview, which is rolled back, and for the import."""
    chosen = json.loads(batch["options_json"]).get("choices", {}).get(locator)
    again = db.execute("""SELECT id FROM draft WHERE id=? AND json_extract(field_meta_json,'$.describe.redo')
                          AND term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)""",
                       (details.get("card"), term["id"], term["id"])).fetchone()
    if again and "image_prompt" in details:
        card, text = drafts.get(db, again["id"]), details["image_prompt"]
        written = {"answer": details["meaning"], "example": details.get("example")}
        source = {"source": "external", "batch": batch["id"]}
        if "fit" in card["field_meta"]["describe"]:
            trial = drafts.adapt(card, drafts.trial_of(card), written, source)
        elif text:
            trial = drafts.adapt(card, drafts.new_trial(text, "external"), written, source)
        else:
            trial = {"id": "", "error": "The answer says that no picture can show this meaning."}
        drafts.set_trial(db, card["id"], trial)
        return registry.decision("duplicate", "A new picture description for your card.", [term["id"]], "describe",
                                 draft_id=again["id"], policy=registry.policy(db))
    cards = open_cards(db, term["id"])
    by_number = next((card for card in cards if card["id"] == details.get("card")), None)
    if not by_number and (not cards or term["ignored_at"] or case_collision(identity.display, term["display"], identity.key)):
        result = registry.classify(db, identity, term)
        if result["category"] == "new":
            fill(db, drafts.get(db, result["draft_id"]), details, batch["id"])
        return result
    card = by_number or min(cards, key=lambda card: (not same(card["fields"]["answer"], details["meaning"]),
                                                     not fits(card, details, False), card["id"]))
    result = registry.decision("duplicate", "Already waiting in your queue.", [term["id"]], "attach", draft_id=card["id"],
                               policy=registry.policy(db))
    if "image_prompt" not in details:
        return dict(result, reason="Already in your cards. The answer has no picture description for it.")
    ask = question(card, details, bool(by_number), batch["id"])
    if ask:
        chosen = chosen if chosen in ask[1] else ask[1][0]
        result.update(ask=ask[0], choices=ask[1], chosen=chosen)
        if chosen == "skip":
            return result
    try:
        if chosen == "separate":
            label = " ".join(details["meaning"].casefold().split())[:LABEL].rstrip(" .")
            draft_id = registry.create_draft(db, term, label, "Another meaning from an imported answer.")
            fill(db, drafts.get(db, draft_id), details, batch["id"])
            return dict(result, category="new", action="prepare", draft_id=draft_id, reason="A separate card for another meaning.")
        if fill(db, card, details, batch["id"]):
            return dict(result, action="describe", reason="The answer from the AI was added to your card.")
    except ValueError as exc:
        return dict(result, reason=str(exc))
    return dict(result, reason="Your card already has this description.")


def keep(db, draft_id, details, batch_id):
    """The learner kept a word that looked like a duplicate. Its answer was saved and is used now."""
    card = drafts.get(db, draft_id)
    if "image_prompt" in details and not question(card, details, False, batch_id):
        fill(db, card, details, batch_id)


def review(database, batch, choices=None):
    """What this answer does or did, card by card. Before the import it is tried out and rolled back."""
    parsed = parse_batch(batch)
    if choices is not None:
        batch = dict(batch, options_json=storage.encode(dict(json.loads(batch["options_json"]), choices=choices)))
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        missing, extra = compare(db, batch, parsed.rows)
        choices = json.loads(batch["options_json"]).get("choices", {})
        rows = []
        try:
            for locator, word, details, language in parsed.rows:
                if locator in extra:
                    chosen = choices.get(locator, "skip")
                    result = {"category": "extra", "action": "", "ask": "This word was not in your request.",
                              "choices": ("skip", "add"), "chosen": chosen}
                    if chosen == "add":
                        result = {**result, **registry.insert_occurrence(db, batch, locator, word, details, language)}
                else:
                    result = registry.insert_occurrence(db, batch, locator, word, details, language)
                rows.append(dict(details, locator=locator, word=word, result=result))
        finally:
            db.rollback()
    return {"rows": rows, "issues": parsed.issues, "missing": missing or [],
            "new": sum(row["result"]["category"] == "new" for row in rows),
            "described": [row for row in rows if row["result"]["action"] == "describe"],
            "known": [row for row in rows if row["result"]["category"] == "duplicate" and "ask" not in row["result"]
                      and row["result"]["action"] != "describe"],
            "similar": [row for row in rows if row["result"]["category"] in ("possible", "review")],
            "asks": [row for row in rows if "ask" in row["result"]]}


def choose(database, batch_id, choices):
    """Save the learner's answers with the paste, so the import does the same after a restart."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        batch = db.execute("SELECT * FROM batch WHERE id=?", (batch_id,)).fetchone()
        if batch["confirmed_at"] is None:
            if choices:
                options = dict(json.loads(batch["options_json"]), choices=choices)
                db.execute("UPDATE batch SET options_json=? WHERE id=?", (storage.encode(options), batch_id))
            received(db, batch)
