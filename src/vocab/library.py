"""Find words in the Library and say where each one stands."""

import json
import unicodedata

from . import describer, drafts, overview, registry, storage, sync
from .parsing import CONTEXT_FIELDS

SIZES = (25, 50, 100, 200)
VIEWS = ("list", "cards")
SORTS = {
    "newest": ("Newest first", "first_met DESC,id DESC"),
    "oldest": ("Oldest first", "first_met,id"),
    "az": ("A to Z", "display COLLATE NOCASE,id"),
    "za": ("Z to A", "display COLLATE NOCASE DESC,id"),
}
DEFAULTS = {"view": "list", "size": "50", "sort": "newest"}
# The everyday filters are always visible. The others wait under "More filters".
STATES = {
    "all": ("All", "1"),
    "current": ("In Anki", "current"),
    "pending": ("Your cards", "open"),
    "attention": ("Needs attention", """review OR unsure OR (open AND (id IN (SELECT value FROM json_each(:failed))
        OR trim(json_extract(fields_json,'$.answer'))='' OR EXISTS (SELECT 1 FROM draft_asset WHERE draft_id=card_id AND stale)))"""),
    "former": ("Deleted in Anki", "former"),
}
MORE_STATES = {
    "approved": ("Approved", "open AND card_state='approved'"),
    "exported": ("Added from here", "exported"),
    "imported": ("Imported Anki words", "imported"),
    "unknown": ("Not found in Anki", "NOT current AND NOT former"),
    "none": ("No card here", "card_id IS NULL OR card_state='rejected'"),
    "ignored": ("Ignored", "ignored_at IS NOT NULL"),
}
NO_ASSET = "card_id IS NOT NULL AND card_state!='rejected' AND NOT EXISTS (SELECT 1 FROM draft_asset WHERE draft_id=card_id AND slot='{}')"
NO_TEXT = "card_id IS NOT NULL AND card_state!='rejected' AND trim(COALESCE(json_extract(fields_json,'$.{}'),''))=''"
MISSING = {
    "image": ("a picture", NO_ASSET.format("image")),
    "audio": ("audio", NO_ASSET.format("audio")),
    "answer": ("a meaning", NO_TEXT.format("answer")),
    "example": ("an example", NO_TEXT.format("example")),
}
DAYS = {"1": "Last 24 hours", "7": "Last 7 days", "30": "Last 30 days", "90": "Last 3 months", "365": "Last 12 months"}

# One row per word. Merged spellings count for the word they were merged into, and the newest open card comes first.
# Without the cast, SQLite cannot index the joins, and 10,000 words take 10 seconds.
WORDS = """
CREATE TEMP TABLE word AS
WITH member AS MATERIALIZED (SELECT id,CAST(COALESCE(merged_into,id) AS INTEGER) AS root FROM term),
met AS MATERIALIZED (SELECT m.root,count(*) AS encounters,min(o.encountered_at) AS first_met,max(o.encountered_at) AS last_met,
               max(o.state='review') AS review,
               max(o.state='decided' AND COALESCE(json_extract(b.options_json,'$.historical_anki'),0)=1
                   AND COALESCE(json_extract(o.decision_json,'$.action'),'')!='skip') AS imported
        FROM occurrence o JOIN member m ON m.id=o.term_id JOIN batch b ON b.id=o.batch_id
        WHERE o.state!='superseded' GROUP BY m.root),
seen AS MATERIALIZED (SELECT m.root,max(o.id) AS latest,
                max(o.source=:source AND o.ended_scan IS NULL AND s.config_revision=:revision) AS current
         FROM observation o JOIN member m ON m.id=o.term_id JOIN scan s ON s.id=o.last_scan
         WHERE o.source IN (SELECT value FROM json_each(:here)) GROUP BY m.root),
card AS MATERIALIZED (SELECT m.root,d.id,d.state,d.fields_json,sum(d.state IN ('draft','approved')) OVER whole AS pending,
                max(d.state='exported') OVER whole AS exported,
                row_number() OVER (PARTITION BY m.root ORDER BY d.state IN ('draft','approved') DESC,
                                   d.state='exported' DESC,d.id DESC) AS place
         FROM draft d JOIN member m ON m.id=d.term_id WINDOW whole AS (PARTITION BY m.root)),
unsure AS MATERIALIZED (SELECT DISTINCT m.root FROM delivery e JOIN draft d ON d.id=e.draft_id JOIN member m ON m.id=d.term_id
           WHERE e.state IN ('sending','uncertain'))
SELECT t.id,t.display,t.key,t.language,t.ignored_at,COALESCE(met.first_met,t.created_at) AS first_met,met.last_met,
       COALESCE(met.encounters,0) AS encounters,COALESCE(met.review,0) AS review,COALESCE(met.imported,0) AS imported,
       COALESCE(seen.current,0) AS current,
       COALESCE(NOT seen.current AND last.end_reason IN ('removed_note','changed_field'),0) AS former,
       last.end_reason,card.id AS card_id,card.state AS card_state,card.fields_json,
       COALESCE(card.pending,0) AS pending,COALESCE(card.exported,0) AS exported,COALESCE(card.pending,0)>0 AS open,
       unsure.root IS NOT NULL AS unsure
FROM term t LEFT JOIN met ON met.root=t.id LEFT JOIN seen ON seen.root=t.id
LEFT JOIN observation last ON last.id=seen.latest LEFT JOIN card ON card.root=t.id AND card.place=1
LEFT JOIN unsure ON unsure.root=t.id
WHERE t.merged_into IS NULL
"""
IN_DECK = """id IN (SELECT COALESCE(t.merged_into,t.id) FROM observation o JOIN term t ON t.id=o.term_id,json_each(o.decks_json) c
             WHERE o.ended_scan IS NULL AND o.source=:source AND
             (:deck IN (json_extract(c.value,'$.path'),json_extract(c.value,'$.home.name'))
              OR substr(json_extract(c.value,'$.path'),1,length(:deck)+2)=:deck||'::'))"""


def fold(text):
    """Compare without capitals, accents and curly apostrophes."""
    if not text.isascii():
        text = "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))
        text = text.replace("’", "'").replace("‘", "'")
    return text.lower() if text.isascii() else text.casefold()


def matcher(query):
    """Rank a word for a search: the word itself, then its meaning, then its example or source. None is no match."""
    wanted = " ".join(fold(query).split())
    parts = wanted.split()

    def rank(names, cards, contexts):
        words = fold(names)
        lines = words.split("\n")
        if wanted in lines:
            return 0
        if any(line.startswith(wanted) for line in lines):
            return 1
        if any(" " + wanted in line for line in lines):
            return 2
        if all(part in words for part in parts):
            return 3
        fields = [json.loads(line) for line in (cards or "").split("\n") if line]
        words += "\n" + fold("\n".join(item.get("answer", "") for item in fields))
        if all(part in words for part in parts):
            return 4
        sources = [json.loads(line) for line in (contexts or "").split("\n") if line and line != "{}"]
        words += "\n" + fold("\n".join([item.get("example", "") for item in fields] + [
            item[name] for item in sources for name in CONTEXT_FIELDS if isinstance(item.get(name), str)]))
        return 5 if all(part in words for part in parts) else None
    return rank


def load_words(db):
    binding = sync.get_binding(db)
    source, revision = (binding["source"], binding["revision"]) if binding else ("", -1)
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute(WORDS, {"here": storage.encode(sync.profile_sources(db)), "source": source, "revision": revision})
    return source


def search(database, query="", *, state="all", missing="", deck="", days="", sort="newest", page=0, size=50,
           working=None, problems=None):
    states = {**STATES, **MORE_STATES}
    if state not in states or missing not in ("", *MISSING) or days not in ("", *DAYS) or sort not in SORTS:
        raise ValueError("Unknown Library filter.")
    problems = problems or {}
    with storage.connection(database) as db:
        source = load_words(db)
        failed = [row["id"] for row in db.execute(
            "SELECT id FROM word WHERE card_id IN (SELECT value FROM json_each(?))", (storage.encode(sorted(problems)),))]
        params = {"source": source, "failed": storage.encode(failed), "deck": deck, "days": f"-{days} days"}
        clauses = ([MISSING[missing][1]] if missing else []) + ([IN_DECK] if deck else []) + (
            ["julianday(first_met)>=julianday('now',:days)"] if days else [])
        if query:
            db.create_function("rank", 3, matcher(query), deterministic=True)
            db.execute("""CREATE TEMP TABLE hit AS SELECT word.*,rank(display||char(10)||key||COALESCE((
                              SELECT char(10)||group_concat(a.display||char(10)||a.key,char(10)) FROM term a WHERE a.merged_into=word.id),''),
                              CASE WHEN pending+exported>1 THEN (SELECT group_concat(d.fields_json,char(10)) FROM draft d
                                   WHERE d.term_id=word.id AND d.state!='rejected') ELSE fields_json END,
                              (SELECT group_concat(o.context_json,char(10)) FROM occurrence o WHERE o.term_id=word.id
                               AND o.state!='superseded' AND o.context_json!='{}')) AS place FROM word""")
            clauses.append("place IS NOT NULL")
        where = " AND ".join(f"({clause})" for clause in clauses) or "1"
        db.execute(f"CREATE TEMP TABLE found AS SELECT * FROM {'hit' if query else 'word'} WHERE {where}", params)
        counts = dict(db.execute("SELECT " + ",".join(
            f"COALESCE(sum({clause}),0) AS '{name}'" for name, (_, clause) in STATES.items()) + " FROM found", params).fetchone())
        chosen = f"FROM found WHERE ({states[state][1]})"
        total = counts[state] if state in counts else db.execute(f"SELECT count(*) {chosen}", params).fetchone()[0]
        pages = max(1, -(-total // size))
        page = max(0, min(page, pages - 1))
        order = ("place," if query else "") + SORTS[sort][1]
        rows = db.execute(f"SELECT * {chosen} ORDER BY {order} LIMIT :size OFFSET :offset",
                          {**params, "size": size, "offset": page * size}).fetchall()
        return {"words": [describe(db, row, working or {}, problems) for row in rows], "counts": counts,
                "total": total, "page": page, "pages": pages, "size": size}


def one(database, term_id, *, working=None, problems=None):
    """The same facts for a single word, plus its whole card."""
    with storage.connection(database) as db:
        term_id = registry.canonical_term(db, term_id)["id"]
        load_words(db)
        row = db.execute("SELECT * FROM word WHERE id=?", (term_id,)).fetchone()
        return dict(describe(db, row, working or {}, problems or {}), can_add_again=registry.gone(db, term_id))


def describe(db, row, working, problems):
    card = drafts.get(db, row["card_id"]) if row["card_id"] else None
    word = dict(row, card=card, clips={}, picture=None, decks=[], fields=card["fields"] if card else {})
    if card:
        clips = {asset["slot"]: asset["digest"] for asset in card["assets"] if not asset["stale"]}
        word.update(picture=clips.pop("image", None), clips=clips)
    if row["current"]:
        word["decks"] = sorted({item["path"] for seen in sync.observations(db, row["id"]) if seen["current"]
                                for item in seen["decks"]})
    word["kind"], word["status"] = status(db, word, working, problems)
    return word


def status(db, word, working, problems):
    """(kind, text). Kinds only choose a color: good, warn, busy or quiet."""
    card = word["card"]
    if word["ignored_at"]:
        return "quiet", "Ignored"
    if word["unsure"]:
        return "warn", "Not sure it reached Anki"
    if word["open"]:
        if describer.waiting(card):
            return "busy", "Waiting for AI descriptions"
        if card["id"] in working:
            return "busy", working[card["id"]]
        if card["id"] in problems:
            return "warn", problems[card["id"]]
        kind, message = overview.card_state(db, card)
        if kind != "ready":
            stale = any(asset["stale"] for asset in card["assets"])
            return "warn", "Needs a meaning" if kind == "meaning" else "Audio or picture is out of date" if stale else message
        return "good", "Approved, not in Anki yet" if card["state"] == "approved" else "Ready to add"
    if word["current"]:
        return "good", "In Anki"
    if word["review"]:
        return "warn", "Needs your answer"
    if word["former"]:
        return "warn", "Deleted in Anki" if word["end_reason"] == "removed_note" else "Changed in Anki"
    if word["exported"]:
        return "quiet", "Added from here" if sync.receipts(db, word["id"]) else "Added to another profile"
    return "quiet", "Card removed" if card else "No card"


def deck_names(db):
    return sorted((deck["name"] for deck in drafts.catalog(db)["decks"] if deck["kind"] == "normal"), key=str.casefold)


def open_cards(database, term_ids):
    """The open cards of these words, as (card, revision)."""
    with storage.connection(database) as db:
        return [(row["id"], row["revision"]) for row in db.execute(
            """SELECT d.id,d.revision FROM draft d JOIN term t ON t.id=d.term_id WHERE d.state IN ('draft','approved')
               AND COALESCE(t.merged_into,t.id) IN (SELECT value FROM json_each(?)) ORDER BY d.id""",
            (storage.encode(sorted(set(term_ids))),))]
