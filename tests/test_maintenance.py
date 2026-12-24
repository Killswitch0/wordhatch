from io import BytesIO, StringIO
import json
from uuid import uuid4
import zipfile

import pytest

from vocab import drafts, maintenance, registry, storage


def prepared(directory):
    database = directory / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "take off\n  café")
    registry.process_pending(database)
    draft = next(item for item in drafts.list_drafts(database) if item["display"] == "take off")
    revision = drafts.update(database, draft["id"], draft["revision"],
                             {"term": "take off", "answer": "=formula", "example": "fixture"}, ["verb"], {})
    drafts.approve(database, [(draft["id"], revision)])
    return database


def test_backup_restore_fresh_volume(tmp_path):
    original = tmp_path / "original"
    database = prepared(original)
    archive = BytesIO()
    manifest = maintenance.backup(original, archive)
    assert manifest["counts"]["batch"] == 1
    restored = tmp_path / "restored"
    archive.seek(0)
    maintenance.restore(restored, archive)
    destination = restored / "registry.sqlite3"
    assert storage.recent(destination)[0]["raw"] == storage.recent(database)[0]["raw"]
    assert len(drafts.list_drafts(destination, "approved")) == 1
    with storage.connection(destination) as db:
        assert db.execute("SELECT value_json FROM settings WHERE key = 'restore_review_required'").fetchone()[0] == "true"
    archive.seek(0)
    with pytest.raises(ValueError, match="fresh"):
        maintenance.restore(restored, archive)


def test_tampered_backup_rejected(tmp_path):
    source = tmp_path / "original"
    prepared(source)
    good = BytesIO()
    maintenance.backup(source, good)
    good.seek(0)
    corrupt = BytesIO()
    with zipfile.ZipFile(good) as original, zipfile.ZipFile(corrupt, "w") as changed:
        manifest = json.loads(original.read("manifest.json"))
        manifest["sha256"] = "0" * 64
        changed.writestr("manifest.json", json.dumps(manifest))
        changed.writestr("registry.sqlite3", original.read("registry.sqlite3"))
    corrupt.seek(0)
    target = tmp_path / "restored"
    with pytest.raises(ValueError, match="checksum"):
        maintenance.restore(target, corrupt)
    assert not (target / "registry.sqlite3").exists()


def test_portable_jsonl_and_spreadsheet_safe_tsv(tmp_path):
    directory = tmp_path / "original"
    prepared(directory)
    output = StringIO()
    maintenance.portable(directory, output, "jsonl")
    items = [json.loads(line) for line in output.getvalue().splitlines()]
    assert any(record["table"] == "batch" and "base64" in record["record"]["raw"] for record in items)
    tsv = StringIO()
    maintenance.portable(directory, tsv, "tsv")
    assert "'=formula" in tsv.getvalue()
