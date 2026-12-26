"""Durable line processing, vocabulary identity, and local review decisions."""

import json
import hashlib
import sqlite3
import unicodedata
from threading import Event, Thread
from time import sleep
from pathlib import Path

from . import storage
from .identity import KEY_VERSION, HINT_VERSION, normalize, case_collision, related, related_keys
from .parsing import CONTEXT_FIELDS, parse_batch

CHUNK_SIZE = 100


def decision(category, reason, matches=(), action="review", **details):
    return {
        "category": category, "reason": reason, "matches": list(matches),
        "action": action, "key_version": KEY_VERSION, "hint_version": HINT_VERSION,
        "policy": "historical", "coverage": "unknown", **details,
    }


def policy(db):
    row = db.execute("SELECT value_json FROM settings WHERE key = 'duplicate_policy'").fetchone()
    return json.loads(row[0]) if row else "historical"


def study_language(db):
    row = db.execute("SELECT value_json FROM settings WHERE key='study_language'").fetchone()
    return json.loads(row[0]) if row else "en"


def set_study_language(database, language):
    identity = normalize("word", language)
    if not identity.key:
        raise ValueError("Choose a valid study language code.")
    with storage.connection(database) as db:
        db.execute("""INSERT INTO settings(key,value_json,revision) VALUES ('study_language',?,1)
                      ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,
                      revision=settings.revision+1""", (storage.encode(identity.language),))


def set_policy(database, value):
    if value not in {"historical", "current-only", "all-history"}:
        raise ValueError("Unknown duplicate policy.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        if policy(db) == value:
            return
        if db.execute("SELECT 1 FROM delivery WHERE state IN ('sending','uncertain')").fetchone():
            raise ValueError("Reconcile uncertain exports before changing duplicate policy.")
        db.execute("UPDATE delivery SET state='cancelled' WHERE state='ready'")
        db.execute("""INSERT INTO settings(key, value_json, revision) VALUES ('duplicate_policy', ?, 1)
                      ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
                      revision = settings.revision + 1""", (storage.encode(value),))
        db.execute("""UPDATE draft SET state = 'draft', approved_revision = NULL,
                      revision = revision + 1, updated_at = ? WHERE state = 'approved'""", (storage.now(),))


def claim_term(db, identity):
    db.execute(
        """INSERT INTO term(language, key, display, key_version, hints_json, created_at)
           VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(language, key) DO NOTHING""",
        (identity.language, identity.key, identity.display, KEY_VERSION,
         storage.encode(identity.hints), storage.now()),
    )
    row = db.execute("SELECT * FROM term WHERE language = ? AND key = ?",
                     (identity.language, identity.key)).fetchone()
    return canonical_term(db, row["id"])


def canonical_term(db, term_id):
    visited = set()
    while term_id not in visited:
        visited.add(term_id)
        row = db.execute("SELECT * FROM term WHERE id=?", (term_id,)).fetchone()
        if not row:
            raise ValueError("Unknown vocabulary term.")
        if row["merged_into"] is None:
            return row
        term_id = row["merged_into"]
    raise ValueError("Vocabulary identity redirect cycle.")


def offline_anki_evidence(db, term_id):
    canonical = canonical_term(db, term_id)["id"]
    return db.execute(
        """SELECT o.id,o.encountered_at FROM occurrence o JOIN batch b ON b.id=o.batch_id
           WHERE o.term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
           AND o.state='decided' AND json_extract(b.options_json,'$.historical_anki')=1
           AND COALESCE(json_extract(o.decision_json,'$.action'),'')!='skip'
           ORDER BY o.id DESC""", (canonical, canonical)
    ).fetchall()


def record_offline_observation(db, term):
    # Keep any earlier manual preparation, but require review against the new
    # explicitly imported history. No remote note or deck ID is invented.
    pending = db.execute(
        """SELECT d.id FROM draft d WHERE d.term_id=? AND d.state IN ('draft','approved')
           AND NOT EXISTS (SELECT 1 FROM delivery e WHERE e.draft_id=d.id
                           AND e.state IN ('sending','uncertain'))""", (term["id"],)
    ).fetchall()
    for row in pending:
        storage.cancel_ready(db, row["id"])
        db.execute("""UPDATE draft SET state='draft',approved_revision=NULL,revision=revision+1,
                      updated_at=? WHERE id=? AND state='approved'""", (storage.now(), row["id"]))
    return decision("duplicate", "Imported as previously observed Anki vocabulary. Current presence is unknown.",
                    [term["id"]], "observed_import", coverage="unknown", policy=policy(db))


def related_ids(db, term_id):
    term = canonical_term(db, term_id)
    term_id = term["id"]
    aliases = {row["key"] for row in db.execute("SELECT key FROM term WHERE id=? OR merged_into=?", (term_id, term_id))}
    keys = set().union(*(related_keys(key, term["language"]) for key in aliases)) - aliases
    if not keys:
        return []
    candidates = [row[0] for row in db.execute(
        """SELECT DISTINCT COALESCE(merged_into,id) AS canonical_id FROM term
           WHERE language=? AND key IN (SELECT value FROM json_each(?))
           AND COALESCE(merged_into,id)!=? ORDER BY canonical_id""",
        (term["language"], storage.encode(sorted(keys)), term_id))]
    from .sync import matching_observations
    return [identifier for identifier in candidates if
            db.execute("""SELECT 1 FROM term t WHERE t.id=? AND (t.ignored_at IS NOT NULL
                          OR EXISTS (SELECT 1 FROM occurrence o WHERE o.term_id IN
                                     (SELECT id FROM term WHERE id=t.id OR merged_into=t.id) AND o.state!='superseded')
                          OR EXISTS (SELECT 1 FROM draft d WHERE d.term_id IN
                                     (SELECT id FROM term WHERE id=t.id OR merged_into=t.id) AND d.state!='rejected'))""",
                       (identifier,)).fetchone() or matching_observations(db, identifier)]


def create_draft(db, term, purpose="", reason=None):
    from .drafts import default_target
    db.execute(
        """INSERT INTO draft(term_id, purpose, state, fields_json, reason, updated_at, target_json)
           VALUES (?, ?, 'draft', ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
        (term["id"], purpose, storage.encode({"term": term["display"], "answer": "",
                                             "example": ""}), reason, storage.now(),
         storage.encode(default_target(db, term["language"]))),
    )
    return db.execute(
        """SELECT id FROM draft WHERE term_id = ? AND purpose = ?
           AND state IN ('draft', 'approved')""", (term["id"], purpose)
    ).fetchone()["id"]


def classify(db, identity, term):
    term_id = term["id"]
    selected_policy = policy(db)
    if identity.warning:
        return decision("review", identity.warning, [term_id], policy=selected_policy)
    if case_collision(identity.display, term["display"], identity.key):
        return decision("possible", "Possible acronym or case distinction.", [term_id], policy=selected_policy)
    if term["ignored_at"]:
        return decision("duplicate", "Ignored by you.", [term_id], "restore", policy=selected_policy)
    # Import locally to keep observation publication and term claiming independent.
    from .sync import matching_observations, get_binding, known_elsewhere, receipts as confirmed_receipts
    seen = matching_observations(db, term_id)
    receipts = confirmed_receipts(db, term_id)[::-1]
    if receipts and not seen:
        return decision("duplicate", f"Confirmed Anki export on {receipts[0]['confirmed_at']}.",
                        [term_id], "review", receipt_ids=[row["id"] for row in receipts], policy=selected_policy)
    if seen:
        if any(row["in_scope"] is None for row in seen) and not any(row["in_scope"] is True for row in seen):
            return decision("review", "Anki has matching vocabulary with unknown filtered-deck home membership.",
                            [term_id], coverage="unknown", policy=selected_policy)
        current = [row for row in seen if row["current"]]
        latest = current[0] if current else seen[0]
        label = "Observed in Anki" if current else "Previously observed in Anki"
        if not current and selected_policy == "current-only" and latest["end_reason"] in ("removed_note", "changed_field"):
            return decision("review", f"{label} on {latest['finished_at']}. Review re-add.",
                            [term_id], "readd", policy=selected_policy, coverage="last observed")
        receipt_reason = f" Confirmed Anki export on {receipts[0]['confirmed_at']}." if receipts else ""
        resolution_reason = " Vocabulary field resolved by you." if latest.get("resolution") else ""
        return decision("duplicate", f"{label} on {latest['finished_at']}.{receipt_reason}{resolution_reason}",
                        [term_id], "review", observation_ids=[row["id"] for row in seen],
                        coverage="last observed", policy=selected_policy)
    offline = offline_anki_evidence(db, term_id)
    if offline:
        return decision("review" if selected_policy == "current-only" else "duplicate",
                        f"Previously imported Anki vocabulary on {offline[0]['encountered_at']}. Current presence unknown.",
                        [term_id], "review", policy=selected_policy,
                        imported_observation_ids=[row["id"] for row in offline])
    pending = db.execute(
        """SELECT id FROM draft WHERE term_id = ? AND purpose = ''
           AND state IN ('draft', 'approved')""", (term_id,)
    ).fetchone()
    if pending:
        return decision("duplicate", "Already waiting in your queue.", [term_id],
                        "attach", draft_id=pending["id"], policy=selected_policy)
    # A paste that another profile already answered is not an open question here. A skip still is.
    elsewhere = selected_policy != "all-history" and known_elsewhere(db, term_id)
    previous = db.execute(
        """SELECT 1 FROM occurrence WHERE term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
           AND state != 'superseded' AND (NOT ? OR json_extract(decision_json,'$.action')='skip') LIMIT 1""",
        (term_id, term_id, elsewhere),
    ).fetchone()
    if previous:
        if selected_policy == "all-history":
            return decision("duplicate", "Previously collected under all-history policy.",
                            [term_id], policy="all-history")
        return decision("review", "Previously collected. Review or reopen.", [term_id], policy=selected_policy)
    matches = related_ids(db, term_id)
    if matches:
        reasons = []
        for identifier in matches:
            for row in db.execute("SELECT display,key FROM term WHERE id=? OR merged_into=? ORDER BY id",
                                  (identifier, identifier)):
                relationships = related(identity, normalize(row["key"], identity.language))
                if relationships:
                    reasons.append(f'{row["display"]}: {", ".join(relationships)}')
        return decision("possible", "; ".join(reasons) or "Possible relationship through a merged form.", matches,
                        policy=selected_policy)
    draft_id = create_draft(db, term)
    binding = get_binding(db)
    scan = (db.execute("""SELECT id,state,config_revision,finished_at,counts_json FROM scan
                         WHERE source=? ORDER BY id DESC LIMIT 1""", (binding["source"],)).fetchone()
            if binding else None)
    if scan and scan["state"] == "complete" and scan["config_revision"] == binding["revision"]:
        counts = json.loads(scan["counts_json"])
        partial = counts.get("unresolved") or counts.get("scope_unknown")
        reason = f"New in local history and mapped Anki vocabulary checked on {scan['finished_at']}."
        if partial:
            reason += " Some Anki fields or deck memberships require review."
        return decision("new", reason, action="prepare", draft_id=draft_id, policy=selected_policy,
                        coverage="partial" if partial else "last observed", scan_id=scan["id"],
                        binding_revision=binding["revision"])
    return decision("new", "New in local history. Anki coverage is unknown.",
                    action="prepare", draft_id=draft_id, policy=selected_policy)


def insert_occurrence(db, batch, locator, raw_form, context, language):
    saved = db.execute("SELECT decision_json FROM occurrence WHERE batch_id = ? AND locator = ?",
                       (batch["id"], locator)).fetchone()
    if saved:
        return json.loads(saved[0])
    options = json.loads(batch["options_json"])
    historical = options.get("historical_anki")
    candidate = raw_form
    if historical and (options.get("historical_html") or context.get("anki_html")) and not context.get("parse_issue"):
        from .sync import extract_field
        try:
            candidate = extract_field(raw_form)
        except ValueError as exc:
            context = dict(context, parse_issue=str(exc))
    identity = normalize(candidate, language) if not context.get("parse_issue") else None
    term = claim_term(db, identity) if identity and identity.key else None
    if historical and term and not identity.warning:
        result = record_offline_observation(db, term)
    elif options["mode"] == "ai" and term:
        from .assistant import place
        result = place(db, batch, locator, identity, term, context)
    else:
        result = (classify(db, identity, term) if term else decision(
            "review", context.get("parse_issue") or (identity.warning if identity else None)
            or "No vocabulary found."))
    if term:
        from .describer import queue
        result = queue(db, batch, term, result, context)
    if term and identity.key != term["key"]:
        result["reason"] = f'Merged spelling of {term["display"]}. ' + result["reason"]
    state = "review" if result["category"] in ("possible", "review") else "decided"
    if result["category"] == "new" and result.get("draft_id") and isinstance(context.get("sentence"), str):
        sentence = context["sentence"]
        if sentence.strip() and len(sentence) <= 32_768:
            draft = db.execute("SELECT fields_json,field_meta_json FROM draft WHERE id=?",
                               (result["draft_id"],)).fetchone()
            fields, meta = json.loads(draft["fields_json"]), json.loads(draft["field_meta_json"])
            if not fields["example"]:
                fields["example"] = sentence
                meta["example"] = {"source": "encounter", "at": storage.now(), "manual_lock": False}
                db.execute("UPDATE draft SET fields_json=?,field_meta_json=? WHERE id=?",
                           (storage.encode(fields), storage.encode(meta), result["draft_id"]))
    db.execute(
        """INSERT INTO occurrence(batch_id, locator, raw_form, context_json, encountered_at,
                                  decision_json, state, term_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (batch["id"], locator, raw_form, storage.encode(context), batch["received_at"],
         storage.encode(result), state, term["id"] if term else None),
    )
    if result["category"] == "possible" and term:
        # Earlier new rows in the same batch must also show the relationship.
        for matched_id in result["matches"]:
            rows = db.execute(
                """SELECT id, decision_json FROM occurrence WHERE batch_id = ?
                   AND term_id = ? AND state = 'decided'""", (batch["id"], matched_id)
            ).fetchall()
            for row in rows:
                earlier = json.loads(row["decision_json"])
                if earlier["category"] == "new":
                    earlier.update(category="possible", action="review",
                                   reason=f'Possible relationship to {identity.display}. {result["reason"]}',
                                   matches=[term["id"]])
                    db.execute("UPDATE occurrence SET decision_json = ?, state = 'review' WHERE id = ?",
                               (storage.encode(earlier), row["id"]))
    return result


def process_batch(database: Path, batch_id: int, stop_requested=lambda: False):
    with storage.connection(database) as db:
        batch = db.execute("SELECT * FROM batch WHERE id = ?", (batch_id,)).fetchone()
        if not batch or batch["state"] == "complete" or not batch["confirmed_at"]:
            return
        db.execute("UPDATE batch SET state = 'processing', issues_json = '[]' WHERE id = ?",
                   (batch_id,))
    parsed = parse_batch(batch)
    rows = parsed.rows
    if json.loads(batch["options_json"])["mode"] == "ai":
        from .assistant import wanted
        with storage.connection(database) as db:
            rows = wanted(db, batch, rows)
    for start in range(0, len(rows), CHUNK_SIZE):
        if stop_requested():
            return
        with storage.connection(database) as db:
            db.execute("BEGIN IMMEDIATE")
            for locator, raw, context, language in rows[start:start + CHUNK_SIZE]:
                insert_occurrence(db, batch, locator, raw, context, language)
    with storage.connection(database) as db:
        db.execute("UPDATE batch SET state = ?, issues_json = ? WHERE id = ?",
                   ("partial" if parsed.issues else "complete", storage.encode(parsed.issues), batch_id))
        if batch["parent_batch_id"] and parsed.complete:
            for row in db.execute("SELECT DISTINCT term_id FROM occurrence WHERE batch_id=? AND term_id IS NOT NULL",
                                  (batch["parent_batch_id"],)).fetchall():
                close_orphan_drafts(db, row["term_id"], "Source reinterpreted. Earlier draft retained.")


def process_pending(database: Path, stop_requested=lambda: False):
    with storage.connection(database) as db:
        ids = [row[0] for row in db.execute(
            """SELECT id FROM batch WHERE state IN ('saved', 'processing')
               AND confirmed_at IS NOT NULL ORDER BY id""")]
    errors = []
    for batch_id in ids:
        for attempt in range(3):
            if stop_requested():
                return "; ".join(errors)
            try:
                process_batch(database, batch_id, stop_requested)
                break
            except Exception as exc:
                locked = isinstance(exc, sqlite3.OperationalError) and (
                    getattr(exc, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                    or "database is locked" in str(exc))
                if locked:
                    if attempt < 2:
                        sleep(0.1 * (attempt + 1))
                        continue
                    errors.append("Database busy. Saved batch remains resumable.")
                    break
                error = f"Processing interrupted ({type(exc).__name__}). Original input retained; retry this batch."
                errors.append(error)
                with storage.connection(database) as db:
                    db.execute("UPDATE batch SET state='partial',issues_json=? WHERE id=?",
                               (storage.encode([error]), batch_id))
                break
    return "; ".join(errors)


def confirm_batch(database: Path, batch_id: int):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        batch = db.execute("SELECT * FROM batch WHERE id = ?", (batch_id,)).fetchone()
        if not batch:
            raise ValueError("Unknown batch.")
        if batch["confirmed_at"] is None and batch["parent_batch_id"]:
            parent = batch["parent_batch_id"]
            previous = db.execute("SELECT * FROM batch WHERE id = ?", (parent,)).fetchone()
            if previous["state"] == "processing" or (previous["state"] == "saved" and previous["confirmed_at"]):
                raise ValueError("Wait for the original batch to finish processing.")
            replacement = db.execute("""SELECT id FROM batch WHERE parent_batch_id=?
                AND confirmed_at IS NOT NULL AND id!=? LIMIT 1""", (parent, batch_id)).fetchone()
            if replacement:
                raise ValueError(f"Batch {parent} was already reinterpreted by batch {replacement['id']}. Open that batch before changing its interpretation.")
            term_ids = {canonical_term(db, row["term_id"])["id"] for row in db.execute(
                "SELECT DISTINCT term_id FROM occurrence WHERE batch_id=? AND term_id IS NOT NULL",
                (parent,)).fetchall()}
            for term_id in term_ids:
                storage.guard_term_edits(db, term_id)
                db.execute("""UPDATE delivery SET state='cancelled' WHERE state='ready'
                              AND draft_id IN (SELECT id FROM draft WHERE term_id=?)""", (term_id,))
                db.execute("""UPDATE draft SET state = 'draft', approved_revision = NULL,
                          revision = revision + 1, reason = CASE WHEN purpose='' THEN 'Source reinterpreted. Review draft.' ELSE reason END,
                          updated_at = ? WHERE state IN ('draft', 'approved') AND term_id=?""",
                           (storage.now(), term_id))
            db.execute("UPDATE occurrence SET state = 'superseded' WHERE batch_id = ?", (parent,))
            db.execute("UPDATE batch SET state = 'complete', issues_json = ? WHERE id = ?",
                       (storage.encode(json.loads(previous["issues_json"])
                                       + [f"Interpretation superseded by batch {batch_id}."]), parent))
        if batch["state"] != "complete":
            db.execute("""UPDATE batch SET confirmed_at = COALESCE(confirmed_at, ?),
                          state = 'saved' WHERE id = ?""", (storage.now(), batch_id))


class CaptureWorker:
    def __init__(self, database: Path):
        self.database = database
        self.signal = Event()
        self.stopping = Event()
        self.error = None
        self.thread = Thread(target=self.run, name="capture-worker", daemon=True)
        self.thread.start()
        self.wake()

    def wake(self):
        self.signal.set()

    def run(self):
        while not self.stopping.is_set():
            self.signal.wait()
            self.signal.clear()
            if self.stopping.is_set():
                break
            try:
                self.error = process_pending(self.database, self.stopping.is_set) or None
            except Exception as exc:
                # Uncommitted chunks roll back. The saved batch can resume on
                # another wake or restart, without recreating completed rows.
                self.error = f"Processing unavailable ({type(exc).__name__}). Saved batches can be retried."

    def close(self):
        self.stopping.set()
        self.wake()
        self.thread.join(timeout=5)


INBOX_FILTERS = {
    "all": "1",
    "new": "o.state!='superseded' AND d.state IN ('draft','approved')",
    "review": "o.state='review'",
    "duplicate": "o.state!='superseded' AND json_extract(o.decision_json,'$.category')='duplicate'",
    "ignored": "(CASE WHEN c.id IS NOT NULL THEN c.ignored_at ELSE t.ignored_at END) IS NOT NULL AND o.state!='superseded'",
    "superseded": "o.state='superseded'",
}


def inbox(database: Path, limit=100, *, offset=0, state="all", batch_id=None):
    from .sync import observations
    if state not in INBOX_FILTERS:
        raise ValueError("Unknown inbox filter.")
    with storage.connection(database) as db:
        rows = db.execute(
            """SELECT o.*, COALESCE(c.display,t.display) AS display, COALESCE(c.key,t.key) AS key,
                      t.language, CASE WHEN c.id IS NOT NULL THEN c.ignored_at ELSE t.ignored_at END AS ignored_at,
                      d.state AS draft_state
               FROM occurrence o LEFT JOIN term t ON t.id = o.term_id
               LEFT JOIN term c ON c.id=t.merged_into
               LEFT JOIN draft d ON d.id=json_extract(o.decision_json,'$.draft_id')
               WHERE (? IS NULL OR o.batch_id=?) AND (""" + INBOX_FILTERS[state] + """)
               ORDER BY o.id DESC LIMIT ? OFFSET ?""", (batch_id, batch_id, limit, offset)
        ).fetchall()
        return [dict(row, decision=json.loads(row["decision_json"]),
                     observations=observations(db, row["term_id"]) if row["term_id"] else [])
                for row in rows]


def set_ignored(database: Path, term_id: int, ignored: bool):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        term = canonical_term(db, term_id)
        term_id = term["id"]
        if bool(term["ignored_at"]) == ignored:
            return
        storage.guard_term_edits(db, term_id)
        db.execute("""UPDATE delivery SET state='cancelled' WHERE state='ready'
                      AND draft_id IN (SELECT id FROM draft WHERE term_id=?)""", (term_id,))
        db.execute("UPDATE term SET ignored_at = ? WHERE id = ?",
                   (storage.now() if ignored else None, term_id))
        if ignored:
            db.execute("""UPDATE draft SET state = 'rejected', revision = revision + 1,
                          approved_revision = NULL, reason = CASE WHEN purpose='' THEN 'Ignored' ELSE reason END, updated_at = ?
                          WHERE term_id = ? AND state IN ('draft', 'approved')""",
                       (storage.now(), term_id))
        else:
            from .sync import observations, receipts
            if not (observations(db, term_id) or offline_anki_evidence(db, term_id) or receipts(db, term_id)):
                old = db.execute("""SELECT id FROM draft WHERE term_id=? AND purpose=''
                    AND state='rejected' AND reason='Ignored' ORDER BY id DESC LIMIT 1""",
                                 (term_id,)).fetchone()
                if old:
                    db.execute("""UPDATE draft SET state='draft', revision=revision+1,
                        reason='Reopened by user',updated_at=? WHERE id=?""", (storage.now(), old["id"]))
                elif db.execute("SELECT 1 FROM occurrence WHERE term_id=? AND state!='superseded'", (term_id,)).fetchone():
                    create_draft(db, term, reason="Reopened by user")


def term_detail(database, term_id, *, page=0):
    from .sync import observations, source_names
    with storage.connection(database) as db:
        term = canonical_term(db, term_id)
        term_id = term["id"]
        summary = db.execute("""SELECT count(*) AS encounters,min(encountered_at) AS first_encounter,
                                max(encountered_at) AS last_encounter FROM occurrence WHERE term_id IN
                               (SELECT id FROM term WHERE id=? OR merged_into=?) AND state!='superseded'""",
                             (term_id, term_id)).fetchone()
        occurrences = db.execute("""SELECT * FROM occurrence WHERE term_id IN
                                  (SELECT id FROM term WHERE id=? OR merged_into=?)
                                  ORDER BY id DESC LIMIT 101 OFFSET ?""", (term_id, term_id, max(0,page)*100)).fetchall()
        drafts = db.execute("""SELECT * FROM draft WHERE term_id IN
                              (SELECT id FROM term WHERE id=? OR merged_into=?) ORDER BY id DESC""",
                            (term_id, term_id)).fetchall()
        receipts = db.execute("""SELECT e.* FROM delivery e JOIN draft d ON d.id=e.draft_id
                                 WHERE d.term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
                                 ORDER BY e.id DESC""", (term_id, term_id)).fetchall()
        aliases = db.execute("SELECT id,display,key,merge_history_json FROM term WHERE merged_into=? ORDER BY id",
                             (term_id,)).fetchall()
        observed = observations(db, term_id, every_profile=True)
        profiles = source_names(db)
        imported = offline_anki_evidence(db, term_id)
        current = [observation for observation in observed if observation["current"]]
        return dict(term, gone=gone(db, term_id), observations=observed, profiles=profiles, current_note_count=len({row["note_id"] for row in current}),
                    last_observed=max((row["finished_at"] for row in observed), default=None),
                    encounter_summary=dict(summary), encounter_page=max(0,page), encounter_more=len(occurrences)>100,
                    imported_observations=[dict(row) for row in imported[:100]], imported_count=len(imported),
                    occurrences=[dict(row, decision=json.loads(row["decision_json"]),
                                      context=json.loads(row["context_json"])) for row in occurrences[:100]],
                    drafts=[dict(row, fields=json.loads(row["fields_json"])) for row in drafts],
                    receipts=[dict(row) for row in receipts],
                    aliases=[dict(row, history=json.loads(row["merge_history_json"])) for row in aliases])


def add_purpose(database, term_id, purpose, reason, *, readd=False):
    purpose = unicodedata.normalize("NFC", " ".join(purpose.casefold().split()))
    reason = reason.strip()
    if (not purpose or len(purpose) > 120 or not reason or len(reason) > 1000
            or any(unicodedata.category(char).startswith("C") for char in purpose)):
        raise ValueError("Enter a short purpose and reason.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        term = canonical_term(db, term_id)
        term_id = term["id"]
        if term["ignored_at"]:
            raise ValueError("Restore the term before creating work.")
        storage.guard_term_edits(db, term_id)
        if readd and not gone(db, term_id):
            raise ValueError("Verified historical absence is required for re-add.")
        from .sync import receipts
        if any(row["purpose"] == purpose for row in receipts(db, term_id)) and not readd:
            raise ValueError("This purpose already has an export receipt.")
        return create_draft(db, term, purpose, reason)


def gone(db, term_id):
    """The word was in the open Anki profile, and a complete check shows that its note is no longer there."""
    from .sync import observations, latest_scan
    seen = observations(db, term_id)
    if not seen or any(row["current"] for row in seen) or seen[0]["end_reason"] not in ("removed_note", "changed_field"):
        return False
    scan = latest_scan(db)
    return bool(scan and scan["state"] == "complete" and not scan["counts"].get("unresolved"))


AGAIN = "added again"
AGAIN_REASON = "The word was deleted in Anki."


def copy_card(db, old_id, draft_id):
    """Text, tags and media of an earlier card. The files are shared, not made again."""
    db.execute("""UPDATE draft SET (fields_json,tags_json,field_meta_json)=
                  (SELECT fields_json,tags_json,field_meta_json FROM draft WHERE id=?) WHERE id=?""", (old_id, draft_id))
    db.execute("""INSERT INTO draft_asset(draft_id,slot,digest,recipe_key,provenance_json,stale)
                  SELECT ?,slot,digest,recipe_key,provenance_json,stale FROM draft_asset WHERE draft_id=?""", (draft_id, old_id))


def add_again(database, term_id):
    """Make a new card for a word that was deleted in Anki. The old card and its export stay as history."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        term = canonical_term(db, term_id)
        if term["ignored_at"]:
            raise ValueError("This word is ignored. Stop ignoring it first.")
        storage.guard_term_edits(db, term["id"])
        if not gone(db, term["id"]):
            raise ValueError("The last check did not show that this word is gone from Anki. Check Anki and try again.")
        now, reason = storage.now(), AGAIN_REASON
        waiting = db.execute("""SELECT id,purpose FROM draft WHERE term_id=? AND state IN ('draft','approved')
                                ORDER BY purpose='',id DESC LIMIT 1""", (term["id"],)).fetchone()
        if waiting:
            draft_id = waiting["id"]
            if not waiting["purpose"]:  # An unlabeled card would count as a duplicate of the deleted one.
                storage.cancel_ready(db, draft_id)
                db.execute("""UPDATE draft SET purpose=?,reason=?,state='draft',approved_revision=NULL,revision=revision+1,
                              updated_at=? WHERE id=?""", (AGAIN, reason, now, draft_id))
        else:
            earlier = db.execute("""SELECT * FROM draft WHERE state='exported' AND term_id IN
                                    (SELECT id FROM term WHERE id=? OR merged_into=?) ORDER BY id DESC LIMIT 1""",
                                 (term["id"], term["id"])).fetchone()
            draft_id = create_draft(db, term, earlier["purpose"] if earlier and earlier["purpose"] else AGAIN, reason)
            if earlier:
                copy_card(db, earlier["id"], draft_id)
        for row in db.execute("""SELECT id,decision_json FROM occurrence WHERE state='review' AND term_id IN
                                 (SELECT id FROM term WHERE id=? OR merged_into=?)""", (term["id"], term["id"])).fetchall():
            answer = decision("new", "Added again after it was deleted in Anki.", action="readd", draft_id=draft_id,
                              previous=json.loads(row["decision_json"]),
                              resolution={"action": "readd", "reason": reason, "at": now})
            db.execute("UPDATE occurrence SET state='decided',decision_json=? WHERE id=?", (storage.encode(answer), row["id"]))
        return draft_id


def get_occurrence(database, occurrence_id):
    with storage.connection(database) as db:
        row = db.execute("SELECT * FROM occurrence WHERE id = ?", (occurrence_id,)).fetchone()
        if not row:
            raise ValueError("Unknown encounter.")
        result = json.loads(row["decision_json"])
        matches = []
        identifiers = sorted({canonical_term(db, identifier)["id"] for identifier in result.get("matches", [])}
                             | set(related_ids(db, row["term_id"]) if row["term_id"] else []))
        for identifier in identifiers:
            match = db.execute("SELECT id, display, language FROM term WHERE id = ?", (identifier,)).fetchone()
            if match:
                matches.append(dict(match))
        return dict(row, decision=result, context=json.loads(row["context_json"]), matches=matches,
                    context_version=hashlib.sha256(row["context_json"].encode()).hexdigest())


def edit_context(database, occurrence_id, version, values):
    if any(name not in CONTEXT_FIELDS or not isinstance(value, str) or len(value) > 32_768
           for name, value in values.items()):
        raise ValueError("Each context field must contain up to 32,768 characters.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT state,context_json FROM occurrence WHERE id=?", (occurrence_id,)).fetchone()
        if not row or row["state"] == "superseded":
            raise ValueError("Select an active encounter.")
        if hashlib.sha256(row["context_json"].encode()).hexdigest() != version:
            raise ValueError("Source context changed. Review the saved and submitted values.")
        context = json.loads(row["context_json"])
        changes = {name: context.get(name) for name, value in values.items() if value != context.get(name, "")}
        if not changes:
            return
        context.setdefault("context_edits", []).append({"at": storage.now(), "previous": changes})
        for name in changes:
            if values[name]:
                context[name] = values[name]
            else:
                context.pop(name, None)
        db.execute("UPDATE occurrence SET context_json=? WHERE id=?", (storage.encode(context), occurrence_id))


def resolve_occurrence(database, occurrence_id, action, reason, *, corrected="", match_id=None,
                       acknowledged_ids=None):
    reason = reason.strip()
    if len(reason) > 1000:
        raise ValueError("Use a reason of up to 1,000 characters.")
    if action == "correct" and not reason:
        raise ValueError("A reason is required for correction.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM occurrence WHERE id = ?", (occurrence_id,)).fetchone()
        if not row or row["state"] == "superseded":
            raise ValueError("Select an active encounter.")
        old = json.loads(row["decision_json"])
        context = json.loads(row["context_json"])
        old_term_id = row["term_id"]
        old_canonical_id = canonical_term(db, old_term_id)["id"] if old_term_id else None
        if old_term_id:
            storage.guard_term_edits(db, old_term_id)
        current_matches = {canonical_term(db, identifier)["id"] for identifier in old.get("matches", [])}
        current_matches.update(related_ids(db, old_term_id) if old_term_id else [])
        if action in ("link", "keep") and acknowledged_ids is not None and set(acknowledged_ids) != current_matches:
            raise ValueError("Matching evidence changed. Review the new matches.")
        term_id = old_term_id
        if action == "link":
            if match_id not in current_matches:
                raise ValueError("Choose a listed matching term.")
            term_id = match_id
            batch = db.execute("SELECT options_json FROM batch WHERE id=?", (row["batch_id"],)).fetchone()
            if json.loads(batch["options_json"]).get("historical_anki"):
                result = record_offline_observation(db, canonical_term(db, term_id))
                result.update(action="link", reason="Linked historical Anki evidence to existing vocabulary. Current presence is unknown.")
            else:
                result = decision("duplicate", "Linked to existing vocabulary.", [match_id], "link")
                pending = db.execute("SELECT id FROM draft WHERE term_id=? AND purpose='' AND state IN ('draft','approved')",
                                     (term_id,)).fetchone()
                if pending:
                    result["draft_id"] = pending["id"]
        elif action == "correct":
            batch = db.execute("SELECT options_json FROM batch WHERE id = ?", (row["batch_id"],)).fetchone()
            identity = normalize(corrected, json.loads(batch["options_json"])["language"])
            if not identity.key or identity.warning:
                raise ValueError("Enter a valid corrected term.")
            term = claim_term(db, identity)
            term_id = term["id"]
            db.execute("UPDATE occurrence SET term_id = NULL WHERE id = ?", (occurrence_id,))
            result = (record_offline_observation(db, term) if json.loads(batch["options_json"]).get("historical_anki")
                      else classify(db, identity, term))
            context["corrected_form"] = corrected
        elif action == "keep":
            from .sync import observations
            if not term_id:
                raise ValueError("Correct this unresolved encounter first.")
            term = canonical_term(db, term_id)
            term_id = term["id"]
            if term["ignored_at"] or observations(db, term_id) or offline_anki_evidence(db, term_id):
                raise ValueError("Use a labeled purpose for previously observed vocabulary.")
            draft_id = create_draft(db, term, reason=reason)
            result = decision("new", "Kept after review.", sorted(current_matches), "keep",
                              draft_id=draft_id, acknowledged_matches=sorted(current_matches))
            db.execute("UPDATE draft SET reason = ? WHERE id = ?", (reason, draft_id))
            from .assistant import keep
            keep(db, draft_id, context, row["batch_id"])
        elif action == "skip":
            result = decision("review", "Skipped this encounter.", old.get("matches", ()), "skip")
        else:
            raise ValueError("Unknown review action.")
        if action in ("correct", "keep"):
            from .describer import queue
            batch = db.execute("SELECT options_json FROM batch WHERE id=?", (row["batch_id"],)).fetchone()
            result = queue(db, batch, term, result, context)
        result.update(previous=old, resolution={"action": action, "reason": reason, "at": storage.now()})
        state = "review" if result["category"] in ("review", "possible") and action != "skip" else "decided"
        db.execute("""UPDATE occurrence SET term_id = ?, decision_json = ?, context_json = ?, state = ?
                      WHERE id = ?""", (term_id, storage.encode(result), storage.encode(context), state, occurrence_id))
        if old_term_id and (old_term_id != term_id or action == "skip"):
            db.execute("""UPDATE delivery SET state='cancelled' WHERE state='ready'
                          AND draft_id IN (SELECT id FROM draft WHERE term_id=?)""", (old_canonical_id,))
            db.execute("""UPDATE draft SET state = 'draft', approved_revision = NULL,
                          revision = revision + 1, reason = CASE WHEN purpose='' THEN 'Encounter changed. Review draft.' ELSE reason END,
                          updated_at = ? WHERE term_id = ? AND state IN ('draft','approved')""",
                       (storage.now(), old_canonical_id))
            close_orphan_drafts(db, old_term_id, "Encounter changed. Earlier draft retained.")


def close_orphan_drafts(db, term_id, reason):
    canonical = canonical_term(db, term_id)["id"]
    if db.execute("""SELECT 1 FROM occurrence WHERE term_id IN
                     (SELECT id FROM term WHERE id=? OR merged_into=?) AND state!='superseded'
                     AND COALESCE(json_extract(decision_json,'$.action'),'')!='skip'""",
                  (canonical, canonical)).fetchone():
        return
    from .sync import observations
    if observations(db, canonical):
        return
    if db.execute("""SELECT 1 FROM delivery e JOIN draft d ON d.id=e.draft_id
                     WHERE d.term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
                     AND e.state IN ('confirmed','sending','uncertain')""", (canonical, canonical)).fetchone():
        return
    for row in db.execute("SELECT id FROM draft WHERE term_id=? AND state IN ('draft','approved')",
                          (canonical,)).fetchall():
        storage.cancel_ready(db, row["id"])
    db.execute("""UPDATE draft SET state='rejected',approved_revision=NULL,revision=revision+1,
                  reason=CASE WHEN purpose='' THEN ? ELSE reason END,updated_at=? WHERE term_id=? AND state IN ('draft','approved')""",
               (reason, storage.now(), canonical))


def merge_preview(db, source_id, target_id):
    source, target = canonical_term(db, source_id), canonical_term(db, target_id)
    if (source["id"] != source_id or target["id"] != target_id or source_id == target_id
            or source["language"] != target["language"]):
        raise ValueError("Choose two distinct canonical terms in the same language.")
    open_drafts = [dict(row) for row in db.execute(
        """SELECT id,term_id,purpose,revision,state FROM draft WHERE term_id IN (?,?)
           AND state IN ('draft','approved') ORDER BY id""", (source_id, target_id))]
    source_purposes = {row["purpose"] for row in open_drafts if row["term_id"] == source_id}
    target_purposes = {row["purpose"] for row in open_drafts if row["term_id"] == target_id}
    aliases = [row[0] for row in db.execute(
        "SELECT id FROM term WHERE merged_into IN (?,?) ORDER BY id", (source_id, target_id))]
    evidence = [list(row) for row in db.execute(
        """SELECT id,term_id,note_id,ended_scan FROM observation WHERE term_id IN
           (SELECT id FROM term WHERE id IN (?,?) OR merged_into IN (?,?)) ORDER BY id""",
        (source_id, target_id, source_id, target_id))]
    receipts = [row[0] for row in db.execute(
        """SELECT e.id FROM delivery e JOIN draft d ON d.id=e.draft_id
           WHERE e.state='confirmed' AND d.term_id IN
           (SELECT id FROM term WHERE id IN (?,?) OR merged_into IN (?,?)) ORDER BY e.id""",
        (source_id, target_id, source_id, target_id))]
    facts = {"source": dict(source), "target": dict(target), "drafts": open_drafts,
             "aliases": aliases, "conflicts": sorted(source_purposes & target_purposes),
             "observations": evidence, "receipts": receipts}
    facts["fingerprint"] = hashlib.sha256(storage.encode(facts).encode()).hexdigest()
    return facts


def merge_terms(database, source_id, target_id, fingerprint, reason):
    reason = reason.strip()
    if not reason or len(reason) > 1000:
        raise ValueError("Enter a reason for merging these identities.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        preview = merge_preview(db, source_id, target_id)
        if preview["fingerprint"] != fingerprint:
            raise ValueError("Merge evidence changed. Preview again.")
        if preview["conflicts"]:
            raise ValueError("Resolve conflicting open purposes before merging.")
        storage.guard_term_edits(db, source_id)
        storage.guard_term_edits(db, target_id)
        now = storage.now()
        for draft in preview["drafts"]:
            storage.cancel_ready(db, draft["id"])
            db.execute("""UPDATE draft SET term_id=?,state='draft',approved_revision=NULL,
                          revision=revision+1,reason=COALESCE(reason,'Merged vocabulary. Review prepared fields.'),
                          updated_at=? WHERE id=?""", (target_id, now, draft["id"]))
        hints = sorted(set(json.loads(preview["source"]["hints_json"]))
                       | set(json.loads(preview["target"]["hints_json"])))
        db.execute("UPDATE term SET hints_json=? WHERE id=?", (storage.encode(hints), target_id))
        for alias in db.execute("SELECT * FROM term WHERE id=? OR merged_into=?", (source_id, source_id)).fetchall():
            history = json.loads(alias["merge_history_json"])
            history.append({"at": now, "reason": reason, "target_id": target_id,
                            "previous_target": alias["merged_into"]})
            db.execute("UPDATE term SET merged_into=?,merge_history_json=? WHERE id=?",
                       (target_id, storage.encode(history), alias["id"]))
        # Preserve original occurrence and evidence IDs. A warning limited to
        # the identities now explicitly merged has been resolved by the user.
        for row in db.execute("""SELECT id,decision_json FROM occurrence WHERE state='review'
                                AND term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)""",
                              (target_id, target_id)).fetchall():
            old = json.loads(row["decision_json"])
            matches = old.get("matches", [])
            if matches and all(canonical_term(db, identifier)["id"] == target_id for identifier in matches):
                new = decision("duplicate", "Learner merged these vocabulary identities.", [target_id],
                               "merge", previous=old, resolution={"at": now, "reason": reason, "action": "merge"})
                db.execute("UPDATE occurrence SET state='decided',decision_json=? WHERE id=?",
                           (storage.encode(new), row["id"]))
