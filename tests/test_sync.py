from uuid import uuid4

import pytest

from anki_fixture import PROFILE, SyntheticAnki
from vocab.anki import AnkiReadClient, AnkiReadError
from vocab import registry, storage, sync
from vocab.web import create_app
from test_capture import BASE, form


MAPPINGS = {
    "11": {"field": "Expression", "language": "en", "mode": "text"},
    "12": {"exclude": True},
}


def setup(tmp_path, fake):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    sync.bind(database, PROFILE, MAPPINGS)
    reader = AnkiReadClient(fake.exchange)
    return database, reader


def test_large_collection_and_new_capture(tmp_path):
    fake = SyntheticAnki(4000)
    database, reader = setup(tmp_path, fake)
    sync.refresh(database, reader)
    with storage.connection(database) as db:
        scan = sync.latest_scan(db)
        assert scan["counts"] == {"notes": 4000, "cards": 4001, "mapped": 3998,
                                   "excluded": 1, "unresolved": 1, "terms": 3997}
    text = "\n".join([f"synthetic word {index}" for index in range(4, 14)]
                     + [f"novel word {index}" for index in range(5)])
    assert storage.save(database, str(uuid4()), text)
    registry.process_pending(database)
    rows = registry.inbox(database)
    assert sum(row["decision"]["category"] == "duplicate" for row in rows) == 10
    assert sum(row["decision"]["category"] == "new" for row in rows) == 5
    assert all(row["decision"]["coverage"] == "partial" for row in rows if row["decision"]["category"] == "new")
    with storage.connection(database) as db:
        assert db.execute("SELECT count(*) FROM draft").fetchone()[0] == 5


def test_new_decision_records_dated_complete_or_unknown_coverage(tmp_path):
    fake = SyntheticAnki(2)
    database, reader = setup(tmp_path, fake)
    scan_id = sync.refresh(database, reader)
    registry.set_policy(database, "current-only")
    storage.save(database, str(uuid4()), "first novel")
    registry.process_pending(database)
    result = registry.inbox(database)[0]["decision"]
    assert result["category"] == "new" and result["coverage"] == "last observed"
    assert result["scan_id"] == scan_id and result["policy"] == "current-only"
    assert "mapped Anki vocabulary checked on" in result["reason"]
    fake.disabled.add("notes.getMany")
    with pytest.raises(AnkiReadError):
        sync.refresh(database, reader)
    storage.save(database, str(uuid4()), "second novel")
    registry.process_pending(database)
    assert registry.inbox(database)[0]["decision"]["coverage"] == "unknown"


def test_mapping_preview_preserves_choices_and_rejects_stale_field(tmp_path):
    fake = SyntheticAnki()
    database, reader = setup(tmp_path, fake)
    sync.bind(database, PROFILE, {"11": {"field": "Expression", "language": "de", "mode": "text"},
                                  "12": {"exclude": True}}, included_decks=["2"])
    sync.refresh(database, reader)
    with storage.connection(database) as db:
        previous = sync.get_binding(db)
    client = create_app(database, anki_reader=reader).test_client()
    preview = client.post("/anki/preview", base_url=BASE, data={**form(client), "profile": PROFILE})
    html = preview.get_data(as_text=True)
    assert 'value="Expression" selected' in html and 'value="__exclude__" selected' in html
    assert 'name="scope_deck" value="2" checked' in html and 'id="language_11" value="de"' in html
    bad = client.post("/anki/mapping", base_url=BASE, data={
        **form(client), "profile": PROFILE, "field_11": "No longer exists", "language_11": "en",
        "mode_11": "text", "field_12": "__exclude__",
    })
    assert bad.status_code == 409
    with storage.connection(database) as db:
        assert sync.get_binding(db) == previous
        assert sync.latest_scan(db)["state"] == "complete"


def test_proposed_mapping_preview_is_read_only_and_stale_save_is_rejected(tmp_path):
    fake = SyntheticAnki(4)
    database, reader = setup(tmp_path, fake)
    scan_id = sync.refresh(database, reader)
    with storage.connection(database) as db:
        prior = sync.get_binding(db)
    client = create_app(database, anki_reader=reader).test_client()
    choices = {"profile": PROFILE, "field_11": "Gloss", "language_11": "en", "mode_11": "text",
               "field_12": "__exclude__", "binding_revision": prior["revision"]}
    preview = client.post("/anki/mapping", base_url=BASE, data={**form(client), **choices, "action": "preview"})
    html = preview.get_data(as_text=True)
    assert preview.status_code == 200 and "Nothing is saved yet" in html
    assert "3 mapped · 1 excluded · 0 unresolved" in html
    assert "Vocabulary · fixture gloss" in html and 'value="Gloss" selected' in html
    with storage.connection(database) as db:
        assert sync.get_binding(db) == prior and sync.latest_scan(db)["id"] == scan_id
    sync.bind(database, PROFILE, MAPPINGS, included_decks=["1"])
    response = client.post("/anki/mapping", base_url=BASE, data={**form(client), **choices, "action": "save"})
    assert response.status_code == 409 and "changed in another tab" in response.get_data(as_text=True)
    with storage.connection(database) as db:
        assert sync.get_binding(db)["included_decks"] == ["1"]


def test_rename_move_edit_and_deletion_keep_observations(tmp_path):
    fake = SyntheticAnki(8)
    database, reader = setup(tmp_path, fake)
    sync.refresh(database, reader)
    old_note_id = "9007199254740993"
    note = fake.notes[old_note_id]
    fake.decks[0]["name"] = "Books"
    for card in fake.cards.values():
        if card["deck"]["id"] == "1":
            card["deck"]["name"] = "Books"
    note["fields"]["Expression"] = "take flight"
    removed_id = "9007199254740997"
    for card_id in fake.notes[removed_id]["cardIds"]:
        del fake.cards[card_id]
    del fake.notes[removed_id]
    sync.refresh(database, reader)
    with storage.connection(database) as db:
        records = db.execute("SELECT * FROM observation WHERE note_id = ? ORDER BY id",
                             (old_note_id,)).fetchall()
        assert len(records) == 2 and records[0]["end_reason"] == "changed_field"
        assert "Books" in records[1]["decks_json"]
        assert db.execute("SELECT end_reason FROM observation WHERE note_id = ?",
                          (removed_id,)).fetchone()[0] == "removed_note"
    assert storage.save(database, str(uuid4()), "synthetic word 4")
    registry.process_pending(database)
    assert "Previously observed" in registry.inbox(database)[0]["decision"]["reason"]


def test_failed_scan_preserves_prior_intervals(tmp_path):
    fake = SyntheticAnki(8)
    database, reader = setup(tmp_path, fake)
    scan_id = sync.refresh(database, reader)
    fake.disabled.add("notes.getMany")
    with pytest.raises(AnkiReadError):
        sync.refresh(database, reader)
    with storage.connection(database) as db:
        assert sync.latest_scan(db)["state"] == "failed"
        assert db.execute("SELECT count(*) FROM observation WHERE ended_scan IS NOT NULL").fetchone()[0] == 0
        assert db.execute("SELECT DISTINCT last_scan FROM observation").fetchone()[0] == scan_id


def test_restart_marks_unpublished_scan_failed_and_keeps_previous_coverage(tmp_path):
    fake = SyntheticAnki(8)
    database, reader = setup(tmp_path, fake)
    complete_id = sync.refresh(database, reader)
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
        interrupted_id = db.execute("INSERT INTO scan(source,started_at,state,config_revision) VALUES (?,?,'running',?)",
                                    (binding["source"], storage.now(), binding["revision"])).lastrowid
    sync.recover_interrupted(database)
    with storage.connection(database) as db:
        scan = sync.latest_scan(db)
        assert scan["id"] == interrupted_id and scan["state"] == "failed"
        assert scan["coverage"]["error"] == "InterruptedScan" and scan["finished_at"]
        assert scan["last_complete"]
        assert {row[0] for row in db.execute("SELECT DISTINCT last_scan FROM observation")} == {complete_id}
    sync.refresh(database, reader)
    with storage.connection(database) as db:
        assert sync.latest_scan(db)["state"] == "complete"


def test_field_projection_is_inert_and_conservative():
    assert sync.extract_field("<b>take</b>&nbsp;off [sound:a.mp3]<script>bad()</script>") == "take\u00a0off"
    assert sync.extract_field("A {{c1::child::hint}} reads.", "cloze") == "child"
    for raw in ("<div>first</div><div>second</div>", "{{c1::{{c2::nested}}}}",
                "<img src='https://example.invalid/a.png'>", "{{c1::}}"):
        with pytest.raises(ValueError):
            sync.extract_field(raw, "cloze")


def test_note_resolution_is_bound_to_field_and_scope(tmp_path):
    fake = SyntheticAnki(4)
    database, reader = setup(tmp_path, fake)
    note_id = list(fake.notes)[3]
    raw = "<div>first</div><div>second</div>"
    fake.notes[note_id]["fields"]["Expression"] = raw
    scan_id = sync.refresh(database, reader)
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
        detail = sync.latest_scan(db)["coverage"]["issue_details"][note_id]
        assert detail["fingerprint"] and detail["preview"] == raw
    client = create_app(database, anki_reader=reader).test_client()
    html = client.get("/anki", base_url=BASE).get_data(as_text=True)
    assert "Notes without a clear word" in html and "&lt;div&gt;first&lt;/div&gt;" in html
    response = client.post(f"/anki/notes/{note_id}/resolve", base_url=BASE, data={
        **form(client), "action": "term", "revision": binding["revision"], "scan_id": scan_id,
        "term": "second", "reason": "The relevant vocabulary is the second line.",
    })
    assert response.status_code == 303
    assert storage.save(database, str(uuid4()), "second")
    registry.process_pending(database)
    encounter = registry.inbox(database)[0]
    assert encounter["decision"]["category"] == "duplicate"
    assert "resolved by you" in encounter["decision"]["reason"]
    with storage.connection(database) as db:
        assert sync.latest_scan(db)["counts"]["unresolved"] == 0
        observation = sync.observations(db, encounter["term_id"])[0]
        assert observation["raw_form"] == raw and observation["resolution"]["term"] == "second"
    fake.notes[note_id]["fields"]["Expression"] = "<div>third</div><div>fourth</div>"
    scan_id = sync.refresh(database, reader)
    with storage.connection(database) as db:
        current = sync.get_binding(db)
        scan = sync.latest_scan(db)
        assert scan["counts"]["unresolved"] == 1 and not scan["coverage"]["note_resolutions"]
        assert sync.observations(db, encounter["term_id"])[0]["end_reason"] == "coverage_unknown"
    current = sync.set_note_resolution(database, note_id, "exclude", current["revision"], scan_id,
                                       reason="This is a non-vocabulary prompt.")
    sync.refresh(database, reader)
    with storage.connection(database) as db:
        scan = sync.latest_scan(db)
        assert scan["counts"]["unresolved"] == 0
        assert scan["coverage"]["note_resolutions"][note_id]["action"] == "exclude"
    sync.set_note_resolution(database, note_id, "restore", current["revision"])
    sync.refresh(database, reader)
    with storage.connection(database) as db:
        assert sync.latest_scan(db)["counts"]["unresolved"] == 1
        assert not sync.get_binding(db)["note_resolutions"]


def test_note_review_rejects_stale_scan_or_unknown_scope(tmp_path):
    fake = SyntheticAnki(4)
    database, reader = setup(tmp_path, fake)
    note_id = list(fake.notes)[3]
    scan_id = sync.refresh(database, reader)
    with storage.connection(database) as db:
        revision = sync.get_binding(db)["revision"]
    sync.refresh(database, reader)
    with pytest.raises(ValueError, match="latest complete scan"):
        sync.set_note_resolution(database, note_id, "exclude", revision, scan_id, reason="Blank")
    unknown_id = list(fake.notes)[0]
    fake.notes[unknown_id]["fields"]["Expression"] = ""
    filtered = fake.cards[fake.notes[unknown_id]["cardIds"][1]]
    filtered["homeDeck"] = None
    binding = sync.bind(database, PROFILE, MAPPINGS, included_decks=["2"])
    scan_id = sync.refresh(database, reader)
    with storage.connection(database) as db:
        detail = sync.latest_scan(db)["coverage"]["issue_details"][unknown_id]
        assert not detail.get("fingerprint")
    with pytest.raises(ValueError, match="deck scope"):
        sync.set_note_resolution(database, unknown_id, "exclude", binding["revision"], scan_id, reason="Blank")


def test_bulk_note_exclusion_is_atomic_and_refreshes_once(tmp_path):
    fake = SyntheticAnki(5)
    database, reader = setup(tmp_path, fake)
    note_ids = list(fake.notes)[3:5]
    fake.notes[note_ids[1]]["fields"]["Expression"] = ""
    scan_id = sync.refresh(database, reader)
    with storage.connection(database) as db:
        revision = sync.get_binding(db)["revision"]
    with pytest.raises(ValueError, match="deck scope"):
        sync.set_note_resolutions(database, [note_ids[0], "123456"], "exclude", revision, scan_id, reason="Blank")
    with storage.connection(database) as db:
        assert sync.get_binding(db)["revision"] == revision
        assert not sync.get_binding(db)["note_resolutions"]
    client = create_app(database, anki_reader=reader).test_client()
    response = client.post("/anki/notes/exclude", base_url=BASE, data={
        **form(client), "note_id": note_ids, "reason": "Both vocabulary fields are blank.",
        "revision": revision, "scan_id": scan_id,
    })
    assert response.status_code == 303
    with storage.connection(database) as db:
        scan = sync.latest_scan(db)
        assert scan["counts"]["unresolved"] == 0
        assert set(scan["coverage"]["note_resolutions"]) == set(note_ids)
        assert sync.get_binding(db)["revision"] == revision + 1
        assert scan["id"] == scan_id + 1


def test_mapping_revision_creates_historical_evidence_not_verified_absence(tmp_path):
    fake = SyntheticAnki(2)
    database, reader = setup(tmp_path, fake)
    sync.refresh(database, reader)
    sync.bind(database, PROFILE, {"11": {"field": "Gloss", "language": "en", "mode": "text"}, "12": {"exclude": True}})
    sync.refresh(database, reader)
    registry.set_policy(database, "current-only")
    storage.save(database, str(uuid4()), "take off")
    registry.process_pending(database)
    row = registry.inbox(database)[0]
    assert row["decision"]["category"] == "duplicate" and row["decision"]["action"] != "readd"
    assert row["observations"][0]["end_reason"] == "changed_evidence"


def test_mapping_change_preserves_unknown_history(tmp_path):
    fake = SyntheticAnki(8)
    database, reader = setup(tmp_path, fake)
    sync.refresh(database, reader)
    sync.bind(database, PROFILE, {"11": {"field": "Missing", "language": "en"}, "12": {"exclude": True}})
    sync.refresh(database, reader)
    with storage.connection(database) as db:
        assert sync.latest_scan(db)["counts"]["unresolved"] == 7
        assert db.execute("SELECT DISTINCT end_reason FROM observation").fetchone()[0] == "coverage_unknown"


def test_deck_scope_preserves_excluded_observations_and_sibling_membership(tmp_path):
    fake = SyntheticAnki(8)
    database, reader = setup(tmp_path, fake)
    snapshot = reader.read_snapshot(PROFILE)
    assert sync.expand_scope(snapshot, ["1"], True) == ["1", "2"]
    sync.bind(database, PROFILE, MAPPINGS, included_decks=["1"])
    sync.refresh(database, reader)
    assert storage.save(database, str(uuid4()), "take off\nsynthetic word 4\nsynthetic word 5")
    registry.process_pending(database)
    rows = {row["raw_form"]: row for row in registry.inbox(database)}
    assert rows["take off"]["decision"]["category"] == "duplicate"
    assert rows["synthetic word 4"]["decision"]["category"] == "duplicate"
    assert rows["synthetic word 5"]["decision"]["category"] == "new"
    assert rows["synthetic word 5"]["observations"][0]["in_scope"] is False
    with storage.connection(database) as db:
        assert sync.latest_scan(db)["counts"]["scope_excluded"] > 0
    assert sync.scope_membership([{"kind": "filtered", "home": None, "deck_id": "3"}], ["2"]) is None


def test_collection_count_drop_needs_fresh_explicit_confirmation(tmp_path):
    fake = SyntheticAnki(8)
    database, reader = setup(tmp_path, fake)
    sync.refresh(database, reader)
    for note_id in list(fake.notes)[2:]:
        for card_id in fake.notes[note_id]["cardIds"]:
            del fake.cards[card_id]
        del fake.notes[note_id]
    with pytest.raises(sync.CountDropError):
        sync.refresh(database, reader)
    with storage.connection(database) as db:
        assert sync.latest_scan(db)["coverage"]["observed_count"] == 2
        assert db.execute("SELECT count(*) FROM observation WHERE ended_scan IS NOT NULL").fetchone()[0] == 0
    with pytest.raises(sync.CountDropError):
        sync.refresh(database, reader, confirmed_count=3)
    sync.refresh(database, reader, confirmed_count=2)
    with storage.connection(database) as db:
        assert sync.latest_scan(db)["state"] == "complete"
        assert db.execute("SELECT count(*) FROM observation WHERE end_reason='removed_note'").fetchone()[0] > 0
