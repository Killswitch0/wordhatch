from concurrent.futures import ThreadPoolExecutor
import re
import sqlite3
from uuid import uuid4
from threading import Event
from time import perf_counter

import pytest

from vocab import registry, storage
from vocab.web import create_app

BASE = "http://127.0.0.1:8787"


def form(client):
    body = client.get("/", base_url=BASE).get_data(as_text=True)
    return {name: re.search(fr'name="{name}" value="([^"]+)"', body).group(1)
            for name in ("csrf", "identifier")}


def submit(client, text, fields=None):
    return client.post("/captures", base_url=BASE, headers={"Origin": BASE},
                       data={**(fields or form(client)), "text": text})


def test_capture_survives_application_recreation(tmp_path):
    database = tmp_path / "registry.sqlite3"
    first = create_app(database).test_client()
    text = " take off\n  café\n<script>alert(1)</script>"
    fields = form(first)
    assert submit(first, text, fields).status_code == 303
    assert submit(first, text, fields).status_code == 303
    assert submit(first, "changed", fields).status_code == 409
    second = create_app(database).test_client()
    response = second.get("/history", base_url=BASE).get_data(as_text=True)
    assert "take off" in response and "&lt;script&gt;" in response
    assert [row["raw_text"] for row in storage.recent(database)] == [text]


def test_capture_worker_processes_saved_batches_on_start_and_wake(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "first worker fixture")
    completed = Event()
    original = registry.process_pending

    def observe(database, stop_requested):
        original(database, stop_requested)
        completed.set()

    monkeypatch.setattr(registry, "process_pending", observe)
    worker = registry.CaptureWorker(database)
    try:
        assert completed.wait(timeout=3)
        assert storage.recent(database)[0]["state"] == "complete"
        completed.clear()
        client = create_app(database, worker=worker).test_client()
        assert submit(client, "second worker fixture").status_code == 303
        assert completed.wait(timeout=3)
        assert storage.recent(database)[0]["state"] == "complete"
    finally:
        worker.close()
    storage.save(database, str(uuid4()), "third worker fixture")
    completed.clear()
    resumed = registry.CaptureWorker(database)
    try:
        assert completed.wait(timeout=3)
        assert len(registry.inbox(database)) == 3
        assert all(row["state"] == "complete" for row in storage.recent(database))
    finally:
        resumed.close()


def test_capture_history_includes_batches_older_than_recent_list(tmp_path):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    for index in range(102):
        assert storage.save(database, str(uuid4()), f"synthetic batch {index:03d}")
    assert "synthetic batch 000" not in client.get("/", base_url=BASE).get_data(as_text=True)
    response = client.get("/history", base_url=BASE)
    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert "synthetic batch 101" in page and "synthetic batch 000" not in page
    assert ">Next</a>" in page
    older = client.get("/history?page=1", base_url=BASE).get_data(as_text=True)
    assert "synthetic batch 000" in older and "synthetic batch 101" not in older
    assert "Page 2" in older


def test_request_guards_and_health(tmp_path):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    assert client.get("/", base_url="http://example.invalid").status_code == 400
    assert client.get("/health", base_url=BASE).json == {"status": "ready"}
    assert client.post("/captures", base_url=BASE, data={"text": "unsafe"}).status_code == 403
    fields = form(client)
    assert client.post("/captures", base_url=BASE, headers={"Origin": "https://example.invalid"},
                       data={**fields, "text": "unsafe"}).status_code == 403
    assert submit(client, "   ").status_code == 400
    assert storage.recent(database) == []


def test_capture_while_delayed_background_read_runs(tmp_path):
    database = tmp_path / "registry.sqlite3"
    start = perf_counter()
    client = create_app(database).test_client()
    assert client.get("/", base_url=BASE).status_code == 200
    print(f"First usable form: {perf_counter() - start:.3f}s")
    assert submit(client, "synthetic phrase").status_code == 303
    started, release = Event(), Event()

    def delayed_work():
        rows = storage.recent(database)
        started.set()
        assert release.wait(timeout=10)
        return sum(len(row["raw_text"].splitlines()) for row in rows)

    with ThreadPoolExecutor(max_workers=1) as executor:
        worker = executor.submit(delayed_work)
        try:
            assert started.wait(timeout=2)
            text = "\n".join(f"synthetic term {index}" for index in range(4000))
            start = perf_counter()
            assert submit(client, text).status_code == 303
            print(f"4,000-line capture: {perf_counter() - start:.3f}s")
            assert not worker.done()
            assert storage.recent(database)[0]["raw_text"] == text
        finally:
            release.set()
        assert worker.result(timeout=2) == 1


def test_writer_lock(tmp_path):
    with storage.exclusive_writer(tmp_path):
        with pytest.raises(RuntimeError, match="Another vocabulary process"):
            with storage.exclusive_writer(tmp_path):
                pytest.fail("A second writer was admitted")
    with storage.exclusive_writer(tmp_path):
        pass


def test_storage_refuses_linked_database_or_lock(tmp_path):
    synthetic = tmp_path / "synthetic-file"
    synthetic.write_bytes(b"fixture data")
    directory = tmp_path / "registry"
    directory.mkdir()
    database = directory / "registry.sqlite3"
    database.symlink_to(synthetic)
    with pytest.raises(ValueError, match="regular file"):
        storage.initialize(database)
    lock = directory / "app.lock"
    lock.symlink_to(synthetic)
    with pytest.raises(ValueError, match="application lock"):
        with storage.exclusive_writer(directory):
            pytest.fail("Symbolic lock admitted")
    assert synthetic.read_bytes() == b"fixture data"
    alias = tmp_path / "alias"
    alias.symlink_to(directory, target_is_directory=True)
    with pytest.raises(ValueError, match="symbolic link"):
        with storage.exclusive_writer(alias):
            pytest.fail("Linked data directory admitted")

def test_failed_save_preserves_form_and_does_not_claim_success(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    fields = form(client)

    def fail(*args):
        raise sqlite3.OperationalError("synthetic storage failure")

    monkeypatch.setattr(storage, "save", fail)
    response = submit(client, "keep this phrase", fields)
    assert response.status_code == 503
    assert "keep this phrase" in response.get_data(as_text=True)
    assert "Could not save" in response.get_data(as_text=True)
    assert storage.recent(database) == []
    assert "Saved." not in client.get("/?saved=unknown", base_url=BASE).get_data(as_text=True)


def test_cli_capture_replay_and_origin_guard(tmp_path):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    body = {"request_id": str(uuid4()), "text": " take off\n bank", "language": "en"}
    headers = {"X-Vocabulary-Capture": "cli"}
    assert client.post("/api/capture", base_url=BASE, json=body).status_code == 403
    assert client.post("/api/capture", base_url=BASE, json=body,
                       headers={**headers, "Origin": "https://example.invalid"}).status_code == 403
    first = client.post("/api/capture", base_url=BASE, json=body, headers=headers)
    second = client.post("/api/capture", base_url=BASE, json=body, headers=headers)
    assert first.status_code == second.status_code == 201 and first.json == second.json
    changed = client.post("/api/capture", base_url=BASE, json=dict(body, text="changed"), headers=headers)
    assert changed.status_code == 409
    assert len(storage.recent(database)) == 1
    assert storage.recent(database)[0]["raw_text"] == body["text"]


def test_expired_capture_token_preserves_input_without_saving(tmp_path):
    database = tmp_path / "registry.sqlite3"
    old = create_app(database).test_client()
    fields = form(old)
    client = create_app(database).test_client()
    result = submit(client, "retained café", {**fields, "language": "fr"})
    assert result.status_code == 403
    body = result.get_data(as_text=True)
    assert "retained café" in body and "app restarted" in body
    assert fields["identifier"] in body
    assert form(client)["csrf"] in body
    assert storage.recent(database) == []


def test_unexpected_batch_failure_does_not_stop_later_processing(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "first broken input")
    storage.save(database, str(uuid4()), "second valid input")
    original = registry.process_batch

    def process(database, batch_id, stop_requested):
        if batch_id == 1:
            raise RuntimeError("private fixture detail")
        return original(database, batch_id, stop_requested)

    monkeypatch.setattr(registry, "process_batch", process)
    errors = registry.process_pending(database)
    assert "RuntimeError" in errors
    with storage.connection(database) as db:
        rows = db.execute("SELECT state,issues_json FROM batch ORDER BY id").fetchall()
        assert [row["state"] for row in rows] == ["partial", "complete"]
        assert "RuntimeError" in rows[0]["issues_json"]
        assert "private fixture detail" not in rows[0]["issues_json"]


def test_transient_capture_lock_is_retried(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "locked fixture")
    original = registry.process_batch
    calls = []

    def process(database, batch_id, stop_requested):
        calls.append(batch_id)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return original(database, batch_id, stop_requested)

    monkeypatch.setattr(registry, "process_batch", process)
    registry.process_pending(database)
    assert storage.recent(database)[0]["state"] == "complete"
    assert len(calls) == 2


def test_main_sigterm_runs_cleanup(tmp_path, monkeypatch):
    import signal
    from vocab import web
    original_handler = signal.getsignal(signal.SIGTERM)
    worker_closed = Event()
    original_close = registry.CaptureWorker.close

    def close(worker):
        original_close(worker)
        worker_closed.set()

    monkeypatch.setattr(web, "Path", lambda _: tmp_path)
    monkeypatch.setattr(registry.CaptureWorker, "close", close)
    monkeypatch.setattr(web, "serve", lambda *args, **kwargs: signal.raise_signal(signal.SIGTERM))
    try:
        with pytest.raises(SystemExit) as exc:
            web.main()
        assert exc.value.code == 0
        assert worker_closed.is_set()
        with storage.exclusive_writer(tmp_path):
            pass
    finally:
        signal.signal(signal.SIGTERM, original_handler)


def test_referrer_policy_preserves_same_origin_form_posts(tmp_path):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    assert client.get("/", base_url=BASE).headers["Referrer-Policy"] == "same-origin"
    assert client.get("/missing", base_url=BASE).headers["Referrer-Policy"] == "same-origin"
    fields = form(client)
    for origin in ("null", "https://example.invalid"):
        denied = client.post("/captures", base_url=BASE, headers={"Origin": origin},
                             data={**fields, "text": "synthetic refused input"})
        assert denied.status_code == 403
        assert denied.headers["Referrer-Policy"] == "same-origin"
    assert storage.recent(database) == []
    assert submit(client, "synthetic accepted input", fields).status_code == 303
