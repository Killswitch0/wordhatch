"""Local SQLite connections, migrations, and durable raw capture."""

from contextlib import closing, contextmanager
import fcntl
import os
from pathlib import Path
import sqlite3
import stat
import json
from datetime import datetime, timezone

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations"


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@contextmanager
def exclusive_writer(directory: Path):
    if directory.is_symlink():
        raise ValueError("Data directory must not be a symbolic link.")
    directory.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(directory / "app.lock", os.O_WRONLY | os.O_CREAT | os.O_APPEND |
                             os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError as exc:
        raise ValueError("Could not open a regular local application lock.") from exc
    with os.fdopen(descriptor, "a") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError("Application lock must be a regular file.")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another vocabulary process owns this data directory.") from exc
        yield


@contextmanager
def connection(database: Path):
    if database.parent.is_symlink() or database.is_symlink() or (database.exists() and not database.is_file()):
        raise ValueError("Registry database requires a regular file in the local data directory.")
    with closing(sqlite3.connect(database, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA synchronous = FULL")
        with db:
            yield db


def initialize(database: Path):
    database.parent.mkdir(parents=True, exist_ok=True)
    with connection(database) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        migrations = sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))
        versions = [int(path.name[:3]) for path in migrations]
        if versions != list(range(1, len(versions) + 1)) or version > len(versions):
            raise RuntimeError("Unsupported database schema version.")
        existing = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1").fetchone()
        for path in migrations[version:]:
            next_version = int(path.name[:3])
            if existing:
                backup = database.with_name(f"{database.name}.before-{next_version}-{datetime.now(timezone.utc):%Y%m%d%H%M%S%f}")
                backup.touch(exist_ok=False)
                with closing(sqlite3.connect(backup)) as target:
                    db.backup(target)
                    if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise RuntimeError("Migration backup integrity check failed.")
            try:
                db.executescript("BEGIN IMMEDIATE;\n" + path.read_text(encoding="utf-8")
                                 + f"\nPRAGMA user_version = {next_version};")
                if (db.execute("PRAGMA foreign_key_check").fetchone()
                        or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"):
                    raise RuntimeError("Migration integrity check failed.")
                db.commit()
            except BaseException:
                db.rollback()
                raise


def save_batch(database: Path, identifier: str, raw: bytes, options: dict,
               source_kind: str = "text", *, confirm=True, parent_batch_id=None) -> bool:
    serialized = encode(options)
    with connection(database) as db:
        db.execute(
            """INSERT INTO batch(request_id, source_kind, received_at, raw, options_json, state,
                                 confirmed_at, parent_batch_id)
               VALUES (?, ?, ?, ?, ?, 'saved', ?, ?) ON CONFLICT(request_id) DO NOTHING""",
            (identifier, source_kind, now(), raw, serialized, now() if confirm else None, parent_batch_id),
        )
        row = db.execute(
            "SELECT raw, options_json, source_kind, parent_batch_id FROM batch WHERE request_id = ?",
            (identifier,)
        ).fetchone()
        return (row["raw"] == raw and row["options_json"] == serialized
                and row["source_kind"] == source_kind and row["parent_batch_id"] == parent_batch_id)


def save(database: Path, identifier: str, raw_text: str, language="en", options=None) -> bool:
    options = options or {"language": language, "mode": "lines"}
    return save_batch(database, identifier, raw_text.encode("utf-8"), options,
                      confirm=options["mode"] == "lines" and not options.get("historical_anki"))


def batch(database: Path, identifier: str):
    with connection(database) as db:
        return db.execute("SELECT * FROM batch WHERE request_id = ?", (identifier,)).fetchone()


def exists(database: Path, identifier: str) -> bool:
    with connection(database) as db:
        return db.execute(
            "SELECT 1 FROM batch WHERE request_id = ?", (identifier,)
        ).fetchone() is not None


def set_setting(db, key, value):
    db.execute("""INSERT INTO settings(key,value_json,revision) VALUES (?,?,1)
                  ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,revision=settings.revision+1""",
               (key, encode(value)))


def guard_term_edits(db, term_id):
    row = db.execute("SELECT COALESCE(merged_into,id) FROM term WHERE id=?", (term_id,)).fetchone()
    canonical = row[0] if row else term_id
    if db.execute("""SELECT 1 FROM delivery e JOIN draft d ON d.id=e.draft_id
                     WHERE d.term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
                     AND e.state IN ('sending','uncertain')""", (canonical, canonical)).fetchone():
        raise ValueError("Reconcile the uncertain export before editing this term.")


def cancel_ready(db, draft_id):
    db.execute("UPDATE delivery SET state='cancelled' WHERE draft_id=? AND state='ready'", (draft_id,))


def recent(database: Path):
    with connection(database) as db:
        rows = db.execute(
            """SELECT id AS batch_id, request_id AS id, raw, state, received_at, confirmed_at,
                      issues_json FROM batch ORDER BY batch.id DESC LIMIT 20"""
        ).fetchall()
        return [dict(row, raw_text=row["raw"].decode("utf-8", errors="replace"))
                for row in rows]


def capture_history(database: Path, *, limit=100, offset=0):
    with connection(database) as db:
        rows = db.execute("""SELECT id AS batch_id, request_id AS id, source_kind, state,
                                 received_at, confirmed_at, parent_batch_id, length(raw) AS byte_count,
                                 EXISTS (SELECT 1 FROM batch child WHERE child.parent_batch_id=b.id
                                         AND child.confirmed_at IS NOT NULL) AS superseded,
                                 substr(raw,1,2000) AS excerpt, json_array_length(issues_json) AS issue_count,
                                 (SELECT count(*) FROM occurrence o WHERE o.batch_id=b.id) AS encounters
                            FROM batch b ORDER BY b.id DESC LIMIT ? OFFSET ?""", (limit, offset)).fetchall()
        return [dict(row, raw_text=row["excerpt"].decode("utf-8", errors="replace")) for row in rows]
