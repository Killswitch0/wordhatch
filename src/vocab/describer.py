"""Descriptions from Claude Code or Codex without copy and paste.

`./vocab` keeps a small loop running on the host. It asks the app for a request, gives the text to the assistant and brings
the answer back. A mark on each card says that it still waits, so a restart of either side continues where it was.
A long list is written in parts, side by side. The cards get their text when all parts are there, as one JSON file.
"""

from datetime import datetime, timedelta
import json
import re
from threading import Lock
from uuid import uuid4

from . import assistant, drafts, overview, registry, storage
from .parsing import ANSWER_FIELDS, parse_batch

KEY = "describe"    # The mark on a card, the option of a paste and the saved state of the exchange.
ASSISTANTS = {"claude": "Claude", "codex": "Codex"}  # The names of the commands, in alphabetical order. None is a default.
CHUNK = 10          # Cards in one request. Larger ones saved time only without parallel requests (D27).
PATIENCE = 1200     # Seconds until the words of a silent worker are given to another one. ./vocab stops after 900.
TRIES = drafts.TRIES
PAUSES = (60, 600, 3600, 10800)  # Seconds after each failure of the assistant. Together they outlast most usage limits.
settling = Lock()


def waiting(card):
    return KEY in card["field_meta"] and card["field_meta"][KEY]["tries"] < TRIES


def unwritten_card(card):
    """A card without its text. One that only waits for a better picture description is complete."""
    return KEY in card["field_meta"] and not drafts.redescribed(card["field_meta"])


def load(db):
    row = db.execute("SELECT value_json FROM settings WHERE key=?", (KEY,)).fetchone()
    return json.loads(row[0]) if row else {}


def chosen(db, found=()):
    """The assistant that the learner chose or used last, also while it is not connected. At first, the only one that is.
    None while several are connected and the learner has not chosen: the app does not prefer a provider."""
    return overview.preferences(db).get("assistant") or (found[0] if found and len(found) == 1 else None)


def wanted(db, found=()):
    """Whether new words go to an assistant. A missing one is waited for, so nothing else takes over silently."""
    preferences = overview.preferences(db)
    return bool(preferences.get("describe", True) and (found or preferences.get("assistant")))


def writer(db, found=()):
    """Who writes new cards: claude, codex, local or none. None while the learner still has to choose."""
    if wanted(db, found):
        return chosen(db, found)
    return "local" if overview.preferences(db)["auto_meaning"] else "none"


def set_writer(database, name):
    """The choice in Settings. Without an assistant, cards that already wait are released too."""
    if name not in (*ASSISTANTS, "local", "none"):
        raise ValueError("Choose who writes the cards.")
    with storage.connection(database) as db:
        storage.set_setting(db, "preferences", {**overview.preferences(db), "describe": name in ASSISTANTS,
                                                "auto_meaning": name != "none"})
        choose(db, name)
    if name not in ASSISTANTS:
        restart(database, local=True)


def choose(db, name):
    """Use this assistant from now on, also for cards that already wait. The other one's pause does not count for it."""
    if name in ASSISTANTS and name != overview.preferences(db).get("assistant"):
        storage.set_setting(db, "preferences", {**overview.preferences(db), "assistant": name})
        storage.set_setting(db, KEY, without_pause(load(db)))


def marked(db):
    return [drafts.get(db, row["id"]) for row in db.execute(
        """SELECT id FROM draft WHERE json_extract(field_meta_json,'$.describe') IS NOT NULL AND (state IN ('draft','approved')
           OR (state='exported' AND json_extract(field_meta_json,'$.describe.redo'))) ORDER BY id""").fetchall()]


def write(db, draft_id, meta):
    db.execute("UPDATE draft SET field_meta_json=? WHERE id=?", (storage.encode(meta), draft_id))


def mark(db, card, hint=""):
    if not drafts.fixed_prompt(card["field_meta"]):
        write(db, card["id"], {**card["field_meta"], KEY: {"tries": 0, **({"hint": hint} if hint else {})}})


def queue(db, batch, term, result, context):
    """Let the new cards of a paste wait for the assistant. One word with two different hints makes two cards."""
    if not json.loads(batch["options_json"]).get(KEY):
        return result
    hint = context.get("hint", "")
    if hint and result["action"] == "attach":
        other = drafts.get(db, result["draft_id"])["field_meta"].get(KEY)
        if other and other.get("hint", "").casefold() != hint.casefold():
            label = " ".join(hint.casefold().split())[:assistant.LABEL]
            draft_id = registry.create_draft(db, term, label, "Another meaning from the same list.")
            result = registry.decision("new", "A separate card for another meaning.", action="prepare",
                                       draft_id=draft_id, policy=registry.policy(db))
    if result["category"] == "new":
        mark(db, drafts.get(db, result["draft_id"]), hint)
    return result


# The exchange with the loop in ./vocab

def due(database):
    """Whether the next request starts a new list."""
    with storage.connection(database) as db:
        state = load(db)
        return ("job" not in state and state.get("retry_at", "") <= storage.now()
                and any(waiting(card) for card in marked(db)))


def later(seconds):
    return (datetime.fromisoformat(storage.now()) + timedelta(seconds=seconds)).isoformat(timespec="microseconds")


def new_job(db):
    """All waiting cards of one language. Their answers become one JSON file."""
    if db.execute("""SELECT 1 FROM batch WHERE state IN ('saved','processing') AND confirmed_at IS NOT NULL
                     AND json_extract(options_json,'$.describe') LIMIT 1""").fetchone():
        return None  # A long paste is still being sorted.
    cards = [card for card in marked(db) if waiting(card)]
    if not cards:
        return None
    language = cards[0]["language"]
    return {"id": str(uuid4()), "language": language, "cards": [card["id"] for card in cards if card["language"] == language],
            "open": {}, "parts": [], "done": []}


def unwritten(db, job):
    return [card for card in marked(db) if waiting(card) and card["id"] in job["cards"] and card["id"] not in job["done"]]


def next_request(database, found=(), worker="1"):
    """(number, assistant, text), or None. A worker that asks again has given up its earlier request."""
    settle(database)
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        state, name, now = load(db), chosen(db, found), storage.now()
        if name not in found or state.get("retry_at", "") > now:
            return None
        job = state.get("job") or new_job(db)
        if not job:
            return None
        taken = {word["card"] for other, request in job["open"].items() if other != worker and request["until"] > now
                 for word in request["words"]}
        cards = [card for card in unwritten(db, job) if card["id"] not in taken][:CHUNK]
        if not cards:
            return None
        choose(db, name)  # From now on the app stays with it, also if the other one is installed later.
        entries, words = zip(*(assistant.entry(card) for card in cards))
        identifier = str(uuid4())
        job["open"][worker] = {"request": identifier, "name": name, "until": later(PATIENCE), "words": words}
        storage.set_setting(db, KEY, {**load(db), "job": job})
        return identifier, name, assistant.message(entries, overview.preferences(db)["meaning_language"],
                                                   redo=any(word.get("redo") for word in words))


def receive(database, identifier, raw):
    """Save the answer before anything else. An answer to an earlier request changes nothing."""
    with storage.connection(database) as db:
        job = load(db).get("job", {"open": {}})
    request = next((item for item in job["open"].values() if item["request"] == identifier), None)
    if request:
        storage.save_batch(database, identifier, raw, {"language": job["language"], "mode": "ai", "asked": request["words"]},
                           confirm=False)
        settle(database)


def described(batch, words):
    """{card: object for the final file} for every requested word that this answer describes, each once."""
    found = {}
    for _, term, details, language in parse_batch(batch).rows:
        word = next((word for word in words if word["card"] not in found and word["key"] == assistant.key(term, language)
                     and details.get("card", word["card"]) == word["card"]), None)
        if word and "image_prompt" in details:
            found[word["card"]] = {"id": word["card"], "word": word["word"],
                                   **{name: details[name] for name in ANSWER_FIELDS if name in details}}
    return found


def settle(database):
    """Check the saved answers. When no word is missing, import them as one file. Safe to repeat after an interruption."""
    with settling:
        job = check(database)
        if job:
            finish(database, job)


def check(database):
    """Note which words the new answers describe. Return the list once nothing more is expected for it."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        state = load(db)
        job = state.get("job")
        if not job:
            return None
        for worker, request in list(job["open"].items()):
            batch = db.execute("SELECT * FROM batch WHERE request_id=?", (request["request"],)).fetchone()
            if not batch:
                continue
            # Someone who changed their mind made a new mark. The old answer is not for it.
            words = [word for word in request["words"] if assistant.expected(drafts.get(db, word["card"]), word)]
            asked, found = {word["card"] for word in words}, described(batch, words)
            for card in unwritten(db, job):
                if card["id"] in asked and card["id"] not in found:
                    card["field_meta"][KEY]["tries"] += 1
                    write(db, card["id"], card["field_meta"])
            job["done"] += [card for card in found if card not in job["done"]]
            job["parts"].append({"batch": batch["id"], "words": words, "whole": asked == set(found)})
            del job["open"][worker]
            if asked != set(found):
                state["answer"] = batch["id"]
            if state.get("retry_at", "") <= storage.now():
                state = without_pause(state)
        complete = not unwritten(db, job)
        if complete and not job["done"]:
            del state["job"]
        storage.set_setting(db, KEY, state)
        return job if complete and job["done"] else None


def finish(database, job):
    """Build the one JSON file, import it like any pasted answer and remove the parts."""
    batch = storage.batch(database, job["id"])
    if not batch:
        items, words = {}, {}
        with storage.connection(database) as db:
            for part in job["parts"]:
                row = db.execute("SELECT * FROM batch WHERE id=?", (part["batch"],)).fetchone()
                items = {**described(row, part["words"]), **items}
                words.update({word["card"]: word for word in part["words"]})
        order = [card for card in job["cards"] if card in items]
        raw = json.dumps([items[card] for card in order], ensure_ascii=False, indent=2).encode()
        storage.save_batch(database, job["id"], raw, {"language": job["language"], "mode": "ai",
                                                      "asked": [words[card] for card in order]}, confirm=False)
        batch = storage.batch(database, job["id"])
    registry.confirm_batch(database, batch["id"])
    registry.process_pending(database)
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT state FROM batch WHERE id=?", (batch["id"],)).fetchone()["state"] in ("saved", "processing"):
            return
        answered = {row[0] for row in db.execute(
            """SELECT json_extract(decision_json,'$.draft_id') FROM occurrence
               WHERE batch_id=? AND json_type(context_json,'$.image_prompt') IS NOT NULL""", (batch["id"],))}
        left = False
        requested = {word["card"]: word for part in job["parts"] for word in part["words"]}
        for card in marked(db):
            meta = card["field_meta"]
            if not assistant.expected(card, requested.get(card["id"], {})):
                continue  # A newer question about this card waits for its own answer.
            if card["id"] in answered:
                del meta[KEY]
            elif card["id"] in job["cards"]:
                meta[KEY]["tries"], left = TRIES, True
            write(db, card["id"], meta)
        state = {name: value for name, value in load(db).items() if name != "job" and (left or name != "answer")}
        storage.set_setting(db, KEY, {**state, "file": batch["id"]})
        # Everything in these answers is in the file now. An unusable one stays while its words are missing.
        db.executemany("""DELETE FROM batch WHERE id=? AND confirmed_at IS NULL
                          AND id NOT IN (SELECT parent_batch_id FROM batch WHERE parent_batch_id IS NOT NULL)""",
                       [(part["batch"],) for part in job["parts"] if part["whole"] or not left])


def without_pause(state):
    return {name: value for name, value in state.items() if name not in ("failures", "reason", "retry_at")}


def fail(database, identifier, reason):
    """The assistant gave no answer. Try again later, and ask the learner when that does not help."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        state = load(db)
        job = state.get("job", {"open": {}})
        worker = next((worker for worker, item in job["open"].items() if item["request"] == identifier), None)
        if not worker:
            return
        name = job["open"].pop(worker)["name"]
        # Requests that run side by side hit the same limit. Together they count as one failure.
        if name == chosen(db) and state.get("retry_at", "") <= storage.now():
            failures = state.get("failures", 0)
            state = {**without_pause(state), "failures": failures + 1,
                     "reason": re.sub(r"\s+", " ", reason).strip()[:300] or "It gave no answer."}
            if failures < len(PAUSES):
                state["retry_at"] = later(PAUSES[failures])
            else:
                for card in marked(db):
                    if card["id"] not in job["done"]:
                        card["field_meta"][KEY]["tries"] = TRIES
                        write(db, card["id"], card["field_meta"])
        storage.set_setting(db, KEY, state)
    settle(database)


# The learner's choices

def ask(database, ids):
    """Let existing cards wait for the assistant. Cards with the learner's own work are left out."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        cards = [card for card in (drafts.get(db, draft_id) for draft_id in ids) if suggested(card)]
        for card in cards:
            mark(db, card)
    return len(cards)


def improve(database, draft_id, problem=""):
    """Ask for another idea: a description with an example that fits it. The card stays until the learner accepts it."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        card = drafts.get(db, draft_id)
        if card["state"] not in ("draft", "approved", "exported"):
            raise ValueError("This card was removed.")
        if waiting(card) and "fit" not in card["field_meta"][KEY]:
            raise ValueError("This card already waits for a description.")
        old = drafts.trial_of(card).get("prompt") or card["field_meta"].get("image", {}).get("prompt", "")
        write(db, draft_id, {**card["field_meta"], KEY: drafts.redo_mark(old=old, problem=" ".join(problem.split())[:300])})


def suggested(card):
    """Whether the picture of this card is still up to the local AI."""
    picture = next((asset for asset in card["assets"] if asset["slot"] == "image"), None)
    own = picture and picture["provenance"].get("source") != "generated"
    return (card["state"] == "draft" and not own and not drafts.fixed_prompt(card["field_meta"])
            and not card["field_meta"].get("image", {}).get("manual_lock"))


def restart(database, *, local=False):
    """Try every waiting card again now, or give them all to the local AI. Finished descriptions are kept and used."""
    with settling, storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        state = without_pause(load(db))
        state.pop("answer", None)
        done = state.get("job", {}).get("done", ())
        for card in marked(db):
            if card["id"] in done:
                continue
            if local:
                del card["field_meta"][KEY]
            else:
                card["field_meta"][KEY]["tries"] = 0
            write(db, card["id"], card["field_meta"])
        storage.set_setting(db, KEY, state)
    settle(database)


def status(database, found=None):
    """What the pages show. Right after a start, found is None, because ./vocab has not said yet what is connected."""
    with storage.connection(database) as db:
        state, cards, name = load(db), marked(db), chosen(db, found or ())
        remembered = overview.preferences(db).get("assistant")
    connected = found is None or name in found
    done = state.get("job", {}).get("done", ())
    options = {item: label + ("" if connected or item in found else " (not connected)")
               for item, label in ASSISTANTS.items() if item in (found or ()) or item == remembered}
    return {"name": ASSISTANTS.get(name, "your AI provider"), "chosen": name, "connected": connected, "ready": name in (found or ()), "options": options,
            "found": {item: ASSISTANTS[item] for item in found or ()}, "done": len(done), "file": state.get("file"),
            "waiting": sum(waiting(card) and card["id"] not in done for card in cards), "reason": state.get("reason"), "answer": state.get("answer"),
            "left": [card["fields"]["term"] for card in cards if not waiting(card)]}
