"""Optional local glossary. Suggestions are explicit, per-field, and versioned."""

import csv
import io
import sqlite3

from . import drafts, storage
from .identity import normalize

MAX_GLOSSARY_BYTES = 4 * 1024 * 1024


def import_glossary(database, raw, source_name, language):
    source_name = source_name.strip()
    language = language.strip().lower()
    if not source_name or len(source_name) > 200 or not normalize("word", language).key:
        raise ValueError("Provide a glossary source label and study language.")
    if not raw or len(raw) > MAX_GLOSSARY_BYTES:
        raise ValueError("Choose a UTF-8 TSV glossary of up to 4 MiB.")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter="\t", strict=True)
        if not reader.fieldnames or not {"term", "answer"} <= set(reader.fieldnames):
            raise ValueError("The TSV needs term and answer headers, with optional example.")
        entries = []
        for index, row in enumerate(reader, 2):
            identity = normalize(row.get("term") or "", language)
            answer, example = row.get("answer") or "", row.get("example") or ""
            if (None in row or not identity.key or identity.warning or not answer.strip()
                    or any(len(value) > 32_768 for value in (identity.display, answer, example))):
                raise ValueError(f"Invalid glossary row {index}.")
            entries.append((identity.language, identity.key, identity.display, answer, example))
            if len(entries) > 40_000:
                raise ValueError("Glossary exceeds 40,000 rows.")
    except (UnicodeError, csv.Error) as exc:
        raise ValueError("Invalid UTF-8 TSV glossary.") from exc
    if not entries:
        raise ValueError("Glossary has no vocabulary entries.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT id FROM glossary_import WHERE source_name=? AND language=? AND raw=?",
                              (source_name, language, raw)).fetchone()
        if existing:
            return existing["id"]
        identifier = db.execute(
            """INSERT INTO glossary_import(source_name,language,raw,imported_at)
               VALUES (?,?,?,?)""", (source_name, language, raw, storage.now())
        ).lastrowid
        db.executemany("""INSERT INTO glossary_entry(import_id,language,key,display,answer,example)
                          VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                       [(identifier, *entry) for entry in entries])
        return identifier


def suggestions(db, draft):
    return [dict(row) for row in db.execute(
        """SELECT g.*, i.source_name, i.imported_at FROM glossary_entry g
           JOIN glossary_import i ON i.id=g.import_id WHERE g.language=? AND g.key=?
           ORDER BY g.id LIMIT 30""", (draft["language"], draft["key"]))]


def apply(database, draft_id, revision, entry_id, field):
    if field not in ("answer", "example"):
        raise ValueError("Choose a supported suggestion field.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = drafts.get(db, draft_id)
        if draft["state"] not in ("draft", "approved") or draft["revision"] != revision:
            raise ValueError("Draft changed. Review the current revision.")
        storage.guard_term_edits(db, draft["term_id"])
        suggestion = next((entry for entry in suggestions(db, draft) if entry["id"] == entry_id), None)
        if not suggestion or not suggestion[field].strip():
            raise ValueError("This glossary suggestion is unavailable.")
        apply_fields(db, draft, suggestion, [field])


def apply_fields(db, draft, suggestion, selected_fields):
    draft_id = draft["id"]
    storage.cancel_ready(db, draft_id)
    fields, meta = draft["fields"], draft["field_meta"]
    for field in selected_fields:
        fields[field] = suggestion[field]
        meta[field] = {"source": "glossary", "entry_id": suggestion["id"],
                       "source_name": suggestion["source_name"], "at": storage.now(),
                       "manual_lock": False}
    drafts.mark_stale(db, draft_id, selected_fields)
    db.execute("""UPDATE draft SET fields_json=?,field_meta_json=?,state='draft',
                  approved_revision=NULL,revision=revision+1,updated_at=? WHERE id=?""",
               (storage.encode(fields), storage.encode(meta), storage.now(), draft_id))


def unique_fill(db, draft_id, revision, include_example):
    draft = drafts.get(db, draft_id)
    if (draft["state"] not in ("draft", "approved") or draft["revision"] != revision):
        raise ValueError("Draft changed. Review the current revision.")
    if draft["ignored_at"]:
        raise ValueError("Vocabulary is ignored.")
    if draft["purpose"]:
        raise ValueError("Choose a glossary meaning for this separate purpose individually.")
    if draft["fields"]["answer"].strip() or draft["field_meta"].get("answer", {}).get("manual_lock"):
        raise ValueError("Answer already present or manually edited.")
    storage.guard_term_edits(db, draft["term_id"])
    entries = suggestions(db, draft)
    if not entries:
        raise ValueError("No matching glossary entry.")
    if len(entries) != 1:
        raise ValueError("Multiple glossary entries. Choose the intended meaning.")
    selected_fields = ["answer"]
    if (include_example and entries[0]["example"].strip() and not draft["fields"]["example"].strip()
            and not draft["field_meta"].get("example", {}).get("manual_lock")):
        selected_fields.append("example")
    return draft, entries[0], selected_fields


def preview_fill(database, selections, include_example=False):
    proposals, skipped = [], []
    with storage.connection(database) as db:
        for draft_id, revision in dict.fromkeys(selections):
            try:
                draft, suggestion, fields = unique_fill(db, draft_id, revision, include_example)
            except ValueError as exc:
                skipped.append((draft_id, str(exc)))
                continue
            proposals.append({"draft_id": draft_id, "revision": revision, "entry_id": suggestion["id"],
                              "term": draft["fields"]["term"], "source": suggestion["source_name"],
                              "fields": {field: suggestion[field] for field in fields}})
    return proposals, skipped


def fill_batch(database, selections, include_example=False):
    outcomes = []
    for draft_id, revision, entry_id in dict.fromkeys(selections):
        try:
            with storage.connection(database) as db:
                db.execute("BEGIN IMMEDIATE")
                draft, suggestion, fields = unique_fill(db, draft_id, revision, include_example)
                if suggestion["id"] != entry_id:
                    raise ValueError("Glossary evidence changed. Preview the fill again.")
                apply_fields(db, draft, suggestion, fields)
            outcomes.append((draft_id, "Glossary fields saved for review"))
        except ValueError as exc:
            outcomes.append((draft_id, str(exc)))
        except sqlite3.Error:
            outcomes.append((draft_id, "Storage interrupted the fill. Completed drafts are saved; review and retry remaining drafts."))
            break
    return outcomes


def imports(database):
    with storage.connection(database) as db:
        return db.execute("""SELECT i.id,i.source_name,i.language,i.imported_at,count(g.id) AS entries
                             FROM glossary_import i LEFT JOIN glossary_entry g ON g.import_id=i.id
                             GROUP BY i.id ORDER BY i.id DESC""").fetchall()
