import io
from uuid import uuid4

import pytest

from vocab import drafts, library, registry, storage
from vocab.parsing import parse_batch
from vocab.web import create_app
from test_capture import BASE, form


def test_file_preview_and_explicit_confirmation(tmp_path):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    raw = b'term,sentence\r\n"take off","The plane\r\ntook off."\r\n,missing\r\n"<script>bad()</script>",example'
    response = client.post("/captures", base_url=BASE, data={
        **form(client), "mode": "csv", "header": "yes", "column_term": "1",
        "column_sentence": "2", "language": "en", "file": (io.BytesIO(raw), "fixture.csv"),
    }, content_type="multipart/form-data")
    assert response.status_code == 303
    batch = storage.recent(database)[0]
    assert batch["raw"] == raw and batch["confirmed_at"] is None
    registry.process_pending(database)
    assert not registry.inbox(database)
    preview = client.get(response.headers["Location"], base_url=BASE).get_data(as_text=True)
    assert "3 words found" in preview and "&lt;script&gt;" in preview
    assert client.get(f"/batches/{batch['batch_id']}/original", base_url=BASE).data == raw
    assert client.post(f"/batches/{batch['batch_id']}/confirm", base_url=BASE,
                       data=form(client)).status_code == 303
    rows = registry.inbox(database)
    assert len(rows) == 3
    assert any(row["decision"]["category"] == "review" for row in rows)
    assert storage.recent(database)[0]["state"] == "partial"
    assert "The plane" in next(row["context_json"] for row in rows if row["raw_form"] == "take off")


def test_delimited_lists_and_reinterpretation(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    raw = b'"by the way, friend",take off\nlook up'
    options = {"language": "en", "mode": "comma"}
    assert storage.save_batch(database, str(uuid4()), raw, options, confirm=False)
    first = storage.recent(database)[0]["batch_id"]
    registry.confirm_batch(database, first)
    registry.process_pending(database)
    assert {row["raw_form"] for row in registry.inbox(database)} == {
        "by the way, friend", "take off", "look up"}
    assert storage.save_batch(database, str(uuid4()), raw, {"language": "en", "mode": "lines"},
                              confirm=False, parent_batch_id=first)
    second = storage.recent(database)[0]["batch_id"]
    registry.confirm_batch(database, second)
    registry.process_pending(database)
    with storage.connection(database) as db:
        assert db.execute("SELECT count(*) FROM occurrence WHERE state = 'superseded'").fetchone()[0] == 3
        assert db.execute("SELECT count(*) FROM occurrence WHERE batch_id = ?", (second,)).fetchone()[0] == 2


def test_invalid_bytes_and_bad_quote_are_recoverable(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    assert storage.save_batch(database, str(uuid4()), b'\xff\xfe', {"language": "en", "mode": "lines"}, "file")
    assert storage.save_batch(database, str(uuid4()), b'first\n"unclosed',
                              {"language": "en", "mode": "comma"}, "file")
    registry.process_pending(database)
    assert all(batch["state"] == "partial" for batch in storage.recent(database))
    assert registry.inbox(database)[0]["raw_form"] == "first"
    with storage.connection(database) as db:
        rows = db.execute("SELECT * FROM batch ORDER BY id").fetchall()
        assert rows[0]["raw"] == b'\xff\xfe'
        assert parse_batch(rows[0]).issues


def test_historical_anki_import_keeps_original_and_invalidates_approval(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "take off")
    registry.process_pending(database)
    draft_id = registry.inbox(database)[0]["decision"]["draft_id"]
    revision = drafts.update(database, draft_id, 1, {"term": "take off", "answer": "depart"}, [], {})
    assert drafts.approve(database, [(draft_id, revision)])[0][1] == "Approved"
    raw = b'<b>take</b>&nbsp;off\n<b>airplane</b>'
    storage.save_batch(database, str(uuid4()), raw, {
        "language": "en", "mode": "lines", "historical_anki": True, "historical_html": True})
    registry.process_pending(database)
    rows = registry.inbox(database)
    historical = next(row for row in rows if row["raw_form"] == "<b>take</b>&nbsp;off")
    assert historical["decision"]["action"] == "observed_import"
    assert not next(row for row in rows if row["raw_form"] == "<b>airplane</b>")["decision"].get("draft_id")
    assert storage.recent(database)[0]["raw"] == raw
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        assert draft["state"] == "draft" and draft["fields"]["answer"] == "depart"
        assert "Anki history" in drafts.approval_error(db, draft)
    storage.save(database, str(uuid4()), "airplane")
    registry.process_pending(database)
    assert registry.inbox(database)[0]["decision"]["category"] == "duplicate"
    registry.set_policy(database, "current-only")
    storage.save(database, str(uuid4()), "airplane")
    registry.process_pending(database)
    assert registry.inbox(database)[0]["decision"]["category"] == "review"
    assert "Current presence unknown" in registry.inbox(database)[0]["decision"]["reason"]


def test_linking_historical_evidence_invalidates_target_approval(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "walk")
    registry.process_pending(database)
    original = registry.inbox(database)[0]
    draft_id = original["decision"]["draft_id"]
    revision = drafts.update(database, draft_id, 1, {"term": "walk", "answer": "move on foot"}, [], {})
    assert drafts.approve(database, [(draft_id, revision)])[0][1] == "Approved"
    storage.save_batch(database, str(uuid4()), b"walked", {"language": "en", "mode": "lines", "historical_anki": True})
    registry.process_pending(database)
    imported = registry.inbox(database)[0]
    registry.resolve_occurrence(database, imported["id"], "link", "Same vocabulary", match_id=original["term_id"])
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        assert draft["state"] == "draft" and draft["revision"] == revision + 1
        assert len(registry.offline_anki_evidence(db, original["term_id"])) == 1
        assert draft["fields"]["answer"] == "move on foot"
    terms = library.search(database, state="imported")["words"]
    assert [term["id"] for term in terms] == [original["term_id"]]
    assert terms[0]["imported"] == 1


def test_historical_text_preview_requires_confirmation(tmp_path):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    response = client.post("/captures", base_url=BASE, data={
        **form(client), "mode": "lines", "language": "en", "historical_anki": "yes",
        "historical_html": "yes", "text": "<b>take</b>&nbsp;off", "identifier": str(uuid4()),
    })
    assert response.status_code == 303 and "/batches/" in response.headers["Location"]
    registry.process_pending(database)
    assert not registry.inbox(database)
    preview = client.get(response.headers["Location"], base_url=BASE).get_data(as_text=True)
    assert "No cards are made" in preview and "Word: take\u00a0off" in preview
    batch_id = storage.recent(database)[0]["batch_id"]
    assert client.post(f"/batches/{batch_id}/confirm", base_url=BASE, data=form(client)).status_code == 303
    assert registry.inbox(database)[0]["decision"]["action"] == "observed_import"


def test_anki_export_headers_and_mapped_column(tmp_path):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    raw = (b'#separator:Tab\r\n#html:true\r\n#guid column:1\r\n#deck column:2\r\n'
           b'#columns:GUID\tDeck\tExpression\tAnswer\r\n'
           b'fixture1\tReading\t<b>take</b>&nbsp;off\tdepart\r\n'
           b'fixture2\tReading\t"look up"\tsearch\r\n')
    response = client.post("/captures", base_url=BASE, data={
        **form(client), "mode": "anki", "language": "en", "column_term": "3",
        "file": (io.BytesIO(raw), "anki-export.txt"),
    }, content_type="multipart/form-data")
    preview = client.get(response.headers["Location"], base_url=BASE).get_data(as_text=True)
    assert "Detected 5 Anki header lines" in preview and "Metadata columns: 1, 2" in preview
    assert "Word: take\u00a0off" in preview
    batch_id = storage.recent(database)[0]["batch_id"]
    assert client.post(f"/batches/{batch_id}/confirm", base_url=BASE, data=form(client)).status_code == 303
    rows = registry.inbox(database)
    assert {row["display"] for row in rows} == {"take off", "look up"}
    assert all(row["decision"]["action"] == "observed_import" for row in rows)
    assert storage.recent(database)[0]["raw"] == raw
    with storage.connection(database) as db:
        assert db.execute("SELECT count(*) FROM draft").fetchone()[0] == 0


def test_anki_export_metadata_column_is_not_vocabulary(tmp_path):
    database = tmp_path / "registry.sqlite3"
    client = create_app(database).test_client()
    text = "#separator:Tab\n#guid column:1\nfixture1\tword"
    response = client.post("/captures", base_url=BASE, data={
        **form(client), "mode": "anki", "language": "en", "column_term": "1", "text": text,
    })
    preview = client.get(response.headers["Location"], base_url=BASE).get_data(as_text=True)
    assert "selected vocabulary column is Anki metadata" in preview
    assert "0 words found" in preview
    batch_id = storage.recent(database)[0]["batch_id"]
    client.post(f"/batches/{batch_id}/confirm", base_url=BASE, data=form(client))
    assert not registry.inbox(database)
    assert storage.recent(database)[0]["state"] == "partial"


def test_competing_reinterpretations_require_latest_batch(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    text = "take off,look up"
    storage.save(database, str(uuid4()), text)
    registry.process_pending(database)
    parent_id = storage.recent(database)[0]["batch_id"]
    for mode in ("comma", "semicolon"):
        storage.save_batch(database, str(uuid4()), text.encode(), {"language": "en", "mode": mode},
                           confirm=False, parent_batch_id=parent_id)
    second, first, _ = storage.recent(database)
    registry.confirm_batch(database, first["batch_id"])
    registry.process_pending(database)
    with pytest.raises(ValueError, match="already reinterpreted"):
        registry.confirm_batch(database, second["batch_id"])
    assert registry.inbox(database)[0]["raw_form"] == "look up"
    assert storage.recent(database)[0]["confirmed_at"] is None
    client = create_app(database).test_client()
    original = client.get(f"/batches/{parent_id}", base_url=BASE).get_data(as_text=True)
    assert "Interpretation superseded by batch" in original


def test_parser_physical_line_and_literal_quotes():
    import json
    raw = b'first\t"a\nb"\r\n"take" off\tb\r\nlater\tc'
    options = {"language": "en", "mode": "tsv", "columns": {"term": 1}}
    batch = {"raw": raw, "options_json": json.dumps(options)}
    parsed = parse_batch(batch)
    assert not parsed.complete
    assert "line 3" in parsed.issues[-1] and "Later" in parsed.issues[-1]
    batch["options_json"] = json.dumps(dict(options, literal_quotes=True))
    parsed = parse_batch(batch)
    assert parsed.complete and parsed.rows[-1][1] == "later"
    assert any(row[1] == '"take" off' for row in parsed.rows)


def test_superseded_unconfirmed_batch_history(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    raw = b"synthetic"
    storage.save_batch(database, str(uuid4()), raw, {"language": "en", "mode": "comma"}, confirm=False)
    first = storage.recent(database)[0]["batch_id"]
    storage.save_batch(database, str(uuid4()), raw, {"language": "en", "mode": "lines"},
                       confirm=False, parent_batch_id=first)
    registry.confirm_batch(database, storage.recent(database)[0]["batch_id"])
    assert storage.capture_history(database)[1]["superseded"]
    client = create_app(database).test_client()
    assert "superseded" in client.get("/history", base_url=BASE).get_data(as_text=True)


def test_reinterpretation_closes_orphans_even_with_row_issue(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    raw = b"first phrase\tfirst gloss\n\tsecond gloss"
    storage.save_batch(database, str(uuid4()), raw, {"language": "en", "mode": "lines"})
    registry.process_pending(database)
    first = storage.recent(database)[0]["batch_id"]
    storage.save_batch(database, str(uuid4()), raw,
                       {"language": "en", "mode": "tsv", "columns": {"term": 1}},
                       confirm=False, parent_batch_id=first)
    registry.confirm_batch(database, storage.recent(database)[0]["batch_id"])
    registry.process_pending(database)
    assert storage.recent(database)[0]["state"] == "partial"
    with storage.connection(database) as db:
        assert db.execute("SELECT count(*) FROM draft WHERE state='rejected'").fetchone()[0] >= 1


def test_incomplete_reinterpretation_preserves_unread_drafts(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    raw = b'first phrase\tfirst gloss\n"bad" quote\tbroken\nlater phrase'
    storage.save_batch(database, str(uuid4()), raw, {"language": "en", "mode": "lines"})
    registry.process_pending(database)
    first = storage.recent(database)[0]["batch_id"]
    storage.save_batch(database, str(uuid4()), raw,
                       {"language": "en", "mode": "tsv", "columns": {"term": 1}},
                       confirm=False, parent_batch_id=first)
    registry.confirm_batch(database, storage.recent(database)[0]["batch_id"])
    registry.process_pending(database)
    assert storage.recent(database)[0]["state"] == "partial"
    with storage.connection(database) as db:
        row = db.execute("SELECT d.state FROM draft d JOIN term t ON t.id=d.term_id WHERE t.display='later phrase'").fetchone()
        assert row["state"] == "draft"
