from uuid import uuid4
import sqlite3

import pytest

from vocab import drafts, glossary, registry, storage


def test_local_suggestions_preserve_manual_revision_and_provenance(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    raw = b"term\tanswer\texample\nbank\triver edge\tWe sat by the bank.\nbank\tfinancial institution\t"
    import_id = glossary.import_glossary(database, raw, "Synthetic glossary", "en")
    assert glossary.import_glossary(database, raw, "Synthetic glossary", "en") == import_id
    storage.save(database, str(uuid4()), "bank")
    registry.process_pending(database)
    draft = drafts.list_drafts(database)[0]
    with storage.connection(database) as db:
        suggestions = glossary.suggestions(db, draft)
    assert len(suggestions) == 2
    glossary.apply(database, draft["id"], draft["revision"], suggestions[0]["id"], "answer")
    with storage.connection(database) as db:
        changed = drafts.get(db, draft["id"])
    assert changed["fields"]["answer"] == "river edge"
    assert changed["field_meta"]["answer"]["source_name"] == "Synthetic glossary"
    revision = drafts.update(database, draft["id"], changed["revision"],
                             {"term": "bank", "answer": "land beside a river", "example": ""}, [], {})
    with pytest.raises(ValueError, match="changed"):
        glossary.apply(database, draft["id"], changed["revision"], suggestions[1]["id"], "answer")
    with storage.connection(database) as db:
        current = drafts.get(db, draft["id"])
    assert current["revision"] == revision and current["fields"]["answer"] == "land beside a river"
    assert current["field_meta"]["answer"]["manual_lock"] is True


def test_invalid_glossary_does_not_change_existing(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    glossary.import_glossary(database, b"term\tanswer\ncat\tanimal", "Synthetic", "en")
    with pytest.raises(ValueError, match="headers"):
        glossary.import_glossary(database, b"wrong\tcolumns\ncat\tbad", "Bad", "en")
    assert len(glossary.imports(database)) == 1


def test_batch_fill_uses_unique_matches_preserves_manual_fields_and_requires_review(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    raw = (b"term\tanswer\texample\ncat\tanimal\tA sample cat.\n"
           b"bank\triver edge\t\nbank\tfinancial institution\t\n"
           b"dog\tcanine\tA sample dog.\n")
    glossary.import_glossary(database, raw, "Synthetic glossary", "en")
    storage.save(database, str(uuid4()), "cat\nbank\ndog")
    registry.process_pending(database)
    rows = {item["display"]: item for item in drafts.list_drafts(database)}
    purpose_id = registry.add_purpose(database, rows["cat"]["term_id"], "figurative", "Different learning purpose")
    cat_revision = drafts.update(database, rows["cat"]["id"], 1,
                                 {"term": "cat", "answer": "", "example": "My original example"}, [], {})
    dog_revision = drafts.update(database, rows["dog"]["id"], 1,
                                 {"term": "dog", "answer": "My definition"}, [], {})
    dog_revision = drafts.update(database, rows["dog"]["id"], dog_revision, {"term": "dog", "answer": ""}, [], {})
    selected = [(rows["cat"]["id"], cat_revision), (rows["dog"]["id"], dog_revision),
                (rows["bank"]["id"], 1), (purpose_id, 1)]
    preview, skipped = glossary.preview_fill(database, selected, include_example=True)
    assert len(preview) == 1 and preview[0]["fields"] == {"answer": "animal"}
    assert len(skipped) == 3 and any("Multiple glossary" in reason for _, reason in skipped)
    result = glossary.fill_batch(database, [(preview[0]["draft_id"], preview[0]["revision"], preview[0]["entry_id"])], True)
    assert result[0][1] == "Glossary fields saved for review"
    with storage.connection(database) as db:
        cat = drafts.get(db, rows["cat"]["id"])
        dog = drafts.get(db, rows["dog"]["id"])
    assert cat["fields"] == {"term": "cat", "ipa": "", "answer": "animal", "example": "My original example"}
    assert cat["state"] == "draft" and cat["field_meta"]["answer"]["source_name"] == "Synthetic glossary"
    assert dog["fields"]["answer"] == "" and dog["field_meta"]["answer"]["manual_lock"]


def test_glossary_batch_preview_rechecks_revision_and_ambiguity(tmp_path):
    from vocab.web import create_app
    from test_capture import BASE, form
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    glossary.import_glossary(database, b"term\tanswer\texample\ncat\tanimal\tExample.\ndog\tcanine\t", "Synthetic", "en")
    storage.save(database, str(uuid4()), "cat\ndog")
    registry.process_pending(database)
    rows = {item["display"]: item for item in drafts.list_drafts(database)}
    selected = [(row["id"], row["revision"]) for row in rows.values()]
    client = create_app(database).test_client()
    preview = client.post("/drafts/glossary-preview", base_url=BASE, data={
        **form(client), "selected": [f"{draft_id}:{revision}" for draft_id,revision in selected], "include_example": "yes",
    })
    assert preview.status_code == 200 and "2 unique blank answers" in preview.get_data(as_text=True)
    proposals, _ = glossary.preview_fill(database, selected, True)
    drafts.update(database, rows["cat"]["id"], 1, {"term": "cat", "answer": "Manual answer"}, [], {})
    glossary.import_glossary(database, b"term\tanswer\ndog\tother sense", "Additional glossary", "en")
    response = client.post("/drafts/glossary-fill", base_url=BASE, data={
        **form(client), "include_example": "yes", "proposals": storage.encode([
            [row["draft_id"], row["revision"], row["entry_id"]] for row in proposals]),
    })
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Draft changed" in html and "Multiple glossary entries" in html
    with storage.connection(database) as db:
        assert drafts.get(db, rows["cat"]["id"])["fields"]["answer"] == "Manual answer"
        assert not drafts.get(db, rows["dog"]["id"])["fields"]["answer"]


def test_interrupted_batch_glossary_fill_preserves_completed_work(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    glossary.import_glossary(database, b"term\tanswer\ncat\tanimal\ndog\tcanine\nfish\taquatic animal", "Synthetic", "en")
    storage.save(database, str(uuid4()), "cat\ndog\nfish")
    registry.process_pending(database)
    proposals, _ = glossary.preview_fill(database, drafts.matching_selections(database, "draft"))
    original = glossary.apply_fields
    calls = 0
    def fail_second(db, draft, entry, fields):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise sqlite3.OperationalError("synthetic storage interruption")
        original(db, draft, entry, fields)
    monkeypatch.setattr(glossary, "apply_fields", fail_second)
    outcomes = glossary.fill_batch(database, [(row["draft_id"], row["revision"], row["entry_id"]) for row in proposals])
    assert len(outcomes) == 2 and "Storage interrupted" in outcomes[-1][1]
    assert sum(bool(draft["fields"]["answer"]) for draft in drafts.list_drafts(database)) == 1
