from concurrent.futures import ThreadPoolExecutor
import sqlite3
from uuid import uuid4

import pytest

from vocab import registry, storage


def capture(database, text, identifier=None, language="en"):
    identifier = identifier or str(uuid4())
    assert storage.save(database, identifier, text, language)
    registry.process_pending(database)
    return identifier


def count(database, table):
    with storage.connection(database) as db:
        return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "registry.sqlite3"
    storage.initialize(path)
    return path


def test_old_probe_migrates_without_losing_bytes(tmp_path):
    database = tmp_path / "registry.sqlite3"
    raw = "  café\r\nTake off\n"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE capture_probe (id TEXT PRIMARY KEY, raw_text TEXT NOT NULL)")
        db.execute("INSERT INTO capture_probe VALUES (?, ?)", ("old-id", raw))
    storage.initialize(database)
    assert storage.save(database, "old-id", raw)
    registry.process_pending(database)
    assert storage.recent(database)[0]["raw"] == raw.encode()
    assert count(database, "occurrence") == 2
    assert count(database, "draft") == 2
    assert list(tmp_path.glob("registry.sqlite3.before-*"))
    storage.initialize(database)
    assert count(database, "batch") == 1


def test_failed_upgrade_rolls_back_and_keeps_backup(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    capture(database, "migration fixture")
    original = storage.MIGRATIONS
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for path in sorted(original.glob("[0-9][0-9][0-9]_*.sql")):
        (migrations / path.name).write_text(path.read_text())
    with storage.connection(database) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
    (migrations / f"{version + 1:03d}_broken.sql").write_text(
        "CREATE TABLE synthetic_failed_migration (id INTEGER); INSERT INTO nonexistent_table VALUES (1);")
    monkeypatch.setattr(storage, "MIGRATIONS", migrations)
    with pytest.raises(sqlite3.Error):
        storage.initialize(database)
    with storage.connection(database) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == version
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='synthetic_failed_migration'").fetchone()
    assert storage.recent(database)[0]["raw_text"] == "migration fixture"
    backups = list(tmp_path.glob(f"registry.sqlite3.before-{version + 1}-*"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_batch_retry_and_intentional_repaste(database):
    raw = "bank\n BANK \n\ntake off\nTAKE   OFF"
    request_id = capture(database, raw)
    capture(database, raw, request_id)
    assert not storage.save(database, request_id, "other")
    assert count(database, "occurrence") == 4
    assert count(database, "draft") == 2
    capture(database, raw)
    assert count(database, "occurrence") == 8
    assert count(database, "draft") == 2


def test_related_forms_require_review_both_batch_directions(database):
    capture(database, "run\nran\nchildren\nchild\ntook off\ntake off\nanalyze\nanalyse")
    rows = registry.inbox(database)
    assert len(rows) == 8
    assert all(row["decision"]["category"] == "possible" for row in rows)
    assert count(database, "term") == 8
    assert count(database, "draft") == 4


def test_regular_forms_warn_against_persisted_history_in_both_directions(database):
    capture(database, "walked\nboxes\nturn off")
    storage.initialize(database)
    capture(database, "walking\nbox\nturned off")
    rows = {row["raw_form"]: row for row in registry.inbox(database)}
    for surface in ("walking", "box", "turned off"):
        assert rows[surface]["decision"]["category"] == "possible"
        assert "possible regular inflection" in rows[surface]["decision"]["reason"]
    assert count(database, "draft") == 3
    assert count(database, "term") == 6


def test_regular_forms_in_same_batch_require_review(database):
    capture(database, "walking\nwalked")
    assert all(row["decision"]["category"] == "possible" for row in registry.inbox(database))
    assert count(database, "draft") == 1


def test_ignore_and_reopen(database):
    capture(database, "bank")
    term_id = registry.inbox(database)[0]["term_id"]
    registry.set_ignored(database, term_id, True)
    capture(database, "BANK")
    assert registry.inbox(database)[0]["decision"]["reason"] == "Ignored by you."
    registry.set_ignored(database, term_id, False)
    capture(database, "bank")
    assert registry.inbox(database)[0]["decision"]["action"] == "attach"
    with storage.connection(database) as db:
        assert db.execute("SELECT count(*) FROM draft WHERE state = 'draft'").fetchone()[0] == 1


def test_interrupt_then_reprocess(database, monkeypatch):
    raw = "\n".join(f"word {i}" for i in range(205))
    assert storage.save(database, str(uuid4()), raw)
    original = registry.insert_occurrence
    calls = 0

    def interrupted(*args):
        nonlocal calls
        calls += 1
        if calls == 150:
            raise RuntimeError("synthetic interruption")
        return original(*args)

    monkeypatch.setattr(registry, "insert_occurrence", interrupted)
    assert "RuntimeError" in registry.process_pending(database)
    assert storage.recent(database)[0]["state"] == "partial"
    assert storage.recent(database)[0]["raw_text"] == raw
    assert count(database, "occurrence") == 100
    monkeypatch.setattr(registry, "insert_occurrence", original)
    storage.initialize(database)
    registry.confirm_batch(database, storage.recent(database)[0]["batch_id"])
    registry.process_pending(database)
    assert count(database, "occurrence") == 205
    assert count(database, "draft") == 205


def test_cooperative_stop_leaves_batch_resumable_after_committed_chunk(database):
    storage.save(database, str(uuid4()), "\n".join(f"synthetic word {i}" for i in range(205)))
    checks = 0
    def stop():
        nonlocal checks
        checks += 1
        return checks == 3
    registry.process_pending(database, stop)
    assert count(database, "occurrence") == 100
    assert storage.recent(database)[0]["state"] == "processing"
    registry.process_pending(database)
    assert count(database, "occurrence") == 205 and count(database, "draft") == 205
    assert storage.recent(database)[0]["state"] == "complete"


def test_concurrent_batch_processing(database):
    for text in ("  child ", "CHILD"):
        assert storage.save(database, str(uuid4()), text)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: registry.process_pending(database), range(2)))
    assert count(database, "term") == 1
    assert count(database, "occurrence") == 2
    assert count(database, "draft") == 1


def test_suspicious_formatting_and_distinct_languages(database):
    capture(database, "US\nus\nco\u200boperate\nrésumé\nresume")
    decisions = {row["raw_form"]: row["decision"] for row in registry.inbox(database)}
    assert decisions["us"]["category"] == "possible"
    assert decisions["co\u200boperate"]["category"] == "review"
    assert decisions["résumé"]["category"] == decisions["resume"]["category"] == "new"
    capture(database, "resume", language="fr")
    assert registry.inbox(database)[0]["decision"]["category"] == "new"


def test_false_regular_pair_warnings_do_not_create_review(database):
    capture(database, "the\nthing\nnew\nnews")
    assert all(row["decision"]["category"] == "new" for row in registry.inbox(database))
