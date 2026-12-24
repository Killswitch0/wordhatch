import json
from uuid import uuid4

import pytest

from vocab import drafts, registry, storage, suggestions


@pytest.fixture
def database(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save_batch(database, str(uuid4()), b"bank", {
        "language": "en", "mode": "lines",
        "context": {"sentence": "The canoe reached the bank.", "notes": "synthetic private note"},
    })
    registry.process_pending(database)
    return database


class FakeModel:
    def __init__(self, output=None, available=True):
        self.calls = []
        self.output = output or {"value": "land beside a river", "uncertain": False}
        self.available = available

    def request(self, method, path, payload):
        self.calls.append((method, path, payload))
        if method == "GET":
            return {"data": [{"id": "ai/fixture"}] if self.available else []}
        return {"choices": [{"message": {"content": json.dumps(self.output)}}]}


def test_explicit_local_suggestion_keeps_context_and_provenance(database):
    draft = drafts.list_drafts(database)[0]
    assert draft["fields"]["example"] == "The canoe reached the bank."
    fake = FakeModel()
    provider = suggestions.ModelRunnerProvider("ai/fixture", "fixture-1", fake.request)
    suggestion_id = suggestions.generate(database, provider, draft["id"], draft["revision"],
                                         "answer", "River context", "en")
    payload = fake.calls[1][2]
    assert "synthetic private note" not in json.dumps(payload)
    assert "River context" in json.dumps(payload) and "tools" not in payload
    with storage.connection(database) as db:
        assert drafts.get(db, draft["id"])["fields"]["answer"] == ""
    suggestions.resolve(database, draft["id"], suggestion_id, draft["revision"], "accept")
    with storage.connection(database) as db:
        current = drafts.get(db, draft["id"])
    assert current["fields"]["answer"] == fake.output["value"]
    assert current["field_meta"]["answer"]["model"] == "ai/fixture"
    assert current["fields"]["example"] == draft["fields"]["example"]


@pytest.mark.parametrize("output", [
    {"value": "guess", "uncertain": True},
    {"value": "valid", "uncertain": False, "action": "export"},
    {"value": ["bad"], "uncertain": False},
])
def test_invalid_model_output_rejected(database, output):
    draft = drafts.list_drafts(database)[0]
    fake = FakeModel(output)
    provider = suggestions.ModelRunnerProvider("ai/fixture", "fixture-1", fake.request)
    with pytest.raises(ValueError):
        suggestions.generate(database, provider, draft["id"], draft["revision"], "answer", "", "")
    with storage.connection(database) as db:
        assert not suggestions.for_draft(db, draft["id"])


def test_uninstalled_model_does_not_send_input(database):
    draft = drafts.list_drafts(database)[0]
    fake = FakeModel(available=False)
    provider = suggestions.ModelRunnerProvider("ai/fixture", "fixture-1", fake.request)
    with pytest.raises(ValueError, match="not listed"):
        suggestions.generate(database, provider, draft["id"], draft["revision"], "answer", "", "")
    assert len(fake.calls) == 1


def test_stale_suggestion_does_not_replace_manual_edit(database):
    draft = drafts.list_drafts(database)[0]
    fake = FakeModel()
    provider = suggestions.ModelRunnerProvider("ai/fixture", "fixture-1", fake.request)
    suggestion_id = suggestions.generate(database, provider, draft["id"], draft["revision"], "answer", "", "")
    revision = drafts.update(database, draft["id"], draft["revision"],
                             dict(draft["fields"], answer="manual correction"), [], {})
    with pytest.raises(ValueError, match="stale"):
        suggestions.resolve(database, draft["id"], suggestion_id, revision, "accept")
    with storage.connection(database) as db:
        assert drafts.get(db, draft["id"])["fields"]["answer"] == "manual correction"
