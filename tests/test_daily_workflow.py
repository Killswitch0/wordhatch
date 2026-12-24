"""End-to-end browser/registry/export behavior against disposable fixture data."""

from uuid import uuid4

import pytest

from anki_fixture import PROFILE
from delivery_fixture import DeliveryFixture
from vocab import exports, registry, storage
from vocab.anki import AnkiDeliveryClient
from vocab.web import create_app
from test_capture import BASE, form


def test_daily_workflow_through_web_entrypoints(tmp_path):
    database = tmp_path / "registry.sqlite3"
    fake = DeliveryFixture()
    sentinel = "vocabtest_" + "c" * 32
    next(iter(fake.notes.values()))["tags"].append(sentinel)
    reader = AnkiDeliveryClient(fake.exchange, allow_writes=True,
                                test_profile=PROFILE, test_sentinel=sentinel)
    runner = exports.ExportRunner(database, reader)
    web = create_app(database, anki_reader=reader, export_runner=runner).test_client()

    def post(path, **values):
        return web.post(path, base_url=BASE, data={**form(web), **values})

    preview = post("/anki/preview", profile=PROFILE)
    assert preview.status_code == 200 and "Reading pair" in preview.get_data(as_text=True)
    assert post("/anki/mapping", profile=PROFILE, field_11="Expression",
                language_11="en", mode_11="text", field_12="__exclude__").status_code == 303
    assert post("/captures", text="take off\ntook off\nnovel expression\nNOVEL EXPRESSION").status_code == 303
    assert post("/process").status_code == 303
    rows = {row["raw_form"]: row for row in registry.inbox(database)}
    assert rows["take off"]["decision"]["category"] == "duplicate"
    assert rows["took off"]["decision"]["category"] == "possible"
    draft_id = rows["novel expression"]["decision"]["draft_id"]
    target = {"deck_id": "2", "note_type_id": "11", "map_term": "Expression",
              "map_answer": "Gloss", "map_example": ""}
    response = post(f"/drafts/{draft_id}", revision=1, term="novel expression",
                    answer="A synthetic answer", example="A synthetic context", action="approve", **target)
    assert response.status_code == 303
    preview = post("/exports/prepare", selected=f"{draft_id}:2")
    assert preview.status_code == 200 and "Reading::Books" in preview.get_data(as_text=True)
    item = exports.list_deliveries(database)[0]
    assert item["state"] == "ready" and fake.creations == 0
    assert post("/exports/start", delivery=str(item["id"])).status_code == 409  # The deck is not confirmed.
    assert post("/exports/start", delivery=str(item["id"]), confirm_decks="yes").status_code == 303
    runner.thread.join(timeout=5)
    assert not runner.status()["active"]
    item = exports.list_deliveries(database)[0]
    assert item["state"] == "confirmed" and fake.creations == 1
    assert fake.notes[item["remote_note_id"]]["fields"]["Expression"] == "novel expression"
    recreated = create_app(database, anki_reader=reader).test_client()
    assert "Confirmed note" in recreated.get("/exports", base_url=BASE).get_data(as_text=True)
    assert storage.save(database, str(uuid4()), "novel expression")
    registry.process_pending(database)
    assert registry.inbox(database)[0]["decision"]["category"] == "duplicate"
    runner.close()


def test_autosave_preserves_text_when_target_incomplete(tmp_path):
    from test_exports import setup, approved, TARGET
    from vocab import drafts
    database, reader, _ = setup(tmp_path)
    draft_id, revision = approved(database, "autosave fixture")
    browser = create_app(database, anki_reader=reader).test_client()
    body = {**form(browser), "revision": revision, "term": "autosave fixture",
            "answer": "new answer", "action": "autosave", "deck_id": "2"}
    result = browser.post(f"/drafts/{draft_id}", base_url=BASE, data=body,
                          headers={"Accept": "application/json"})
    assert result.status_code == 200 and "Target not complete" in result.json["status"]
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        assert draft["fields"]["answer"] == "new answer" and draft["target"] == TARGET
    browser = create_app(database, anki_reader=reader).test_client()
    result = browser.post(f"/drafts/{draft_id}", base_url=BASE, data=body,
                          headers={"Accept": "application/json"})
    assert result.status_code == 403 and "reload" in result.json["error"]


def test_catalog_survives_failed_scan_at_current_revision(tmp_path):
    from test_exports import setup, MAPPING
    from vocab import drafts, sync
    database, reader, _ = setup(tmp_path)
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
        db.execute("INSERT INTO scan(source,started_at,state,config_revision) VALUES (?,?,'failed',?)",
                   (binding["source"], storage.now(), binding["revision"]))
        assert drafts.target_choices(db)["decks"]
        assert drafts.target_choices(db)["finished_at"]
    sync.bind(database, PROFILE, MAPPING, included_decks=["1"])
    with storage.connection(database) as db:
        assert not drafts.target_choices(db)["decks"]


def test_new_filter_excludes_closed_draft(tmp_path):
    from test_exports import setup, approved
    from vocab import drafts
    database, _, _ = setup(tmp_path)
    draft_id, revision = approved(database, "closed fixture")
    assert registry.inbox(database, state="new")[0]["draft_state"] == "approved"
    drafts.reject(database, draft_id, revision)
    assert not registry.inbox(database, state="new")
    row = registry.inbox(database)[0]
    assert row["decision"]["category"] == "new" and row["draft_state"] == "rejected"


def test_unknown_and_oversized_identifiers_are_404(tmp_path):
    database = tmp_path / "registry.sqlite3"
    browser = create_app(database).test_client()
    huge = "9" * 30
    for path in (f"/terms/{huge}", f"/occurrences/{huge}", f"/drafts/{huge}",
                 f"/batches/{huge}", f"/?batch={huge}", f"/drafts?batch={huge}"):
        assert browser.get(path, base_url=BASE).status_code == 404
    for path in ("/terms/999/purpose", "/occurrences/999/resolve", "/drafts/glossary-preview"):
        assert browser.post(path, base_url=BASE, data={**form(browser), "batch": huge if "glossary" in path else ""}).status_code == 404
    assert browser.get("/registry?page=" + huge, base_url=BASE).status_code == 200


@pytest.mark.parametrize("path", ["/drafts/approve", "/drafts/glossary-preview", "/exports/prepare"])
@pytest.mark.parametrize("selection", ["9"*30 + ":1", "1:" + "9"*30, "0:1", "1:0", "invalid:1"])
def test_invalid_draft_selection_returns_conflict(tmp_path, path, selection):
    from test_exports import setup
    database, reader, fake = setup(tmp_path)
    browser = create_app(database, anki_reader=reader).test_client()
    response = browser.post(path, base_url=BASE, data={**form(browser), "selected": selection})
    assert response.status_code == 409
    assert "Invalid draft selection" in response.get_data(as_text=True)
    assert fake.creations == 0


def test_invalid_export_selection_without_reader_returns_conflict(tmp_path):
    browser = create_app(tmp_path / "registry.sqlite3").test_client()
    response = browser.post("/exports/prepare", base_url=BASE,
                            data={**form(browser), "selected": "9"*30 + ":1"})
    assert response.status_code == 409


@pytest.mark.parametrize("path", ["merge-preview", "merge"])
@pytest.mark.parametrize("target", ["9"*30, "0", "-1", "invalid"])
def test_invalid_merge_target_returns_conflict(tmp_path, path, target):
    from test_exports import setup, approved
    from vocab import drafts
    database, _, _ = setup(tmp_path)
    draft_id, _ = approved(database, "merge fixture")
    with storage.connection(database) as db:
        term_id = drafts.get(db, draft_id)["term_id"]
    browser = create_app(database).test_client()
    result = browser.post(f"/terms/{term_id}/{path}", base_url=BASE,
                          data={**form(browser), "target_id": target, "reason": "fixture"})
    assert result.status_code == 409
    assert "Invalid merge target" in result.get_data(as_text=True)


def test_enter_key_cannot_approve_or_send_selected_cards(tmp_path):
    """Enter in a form field presses its first submit button. A disabled one blocks that."""
    import re
    from vocab.web import create_app
    from test_capture import BASE
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    web = create_app(database).test_client()
    for path, identifier in (("/drafts", "draft-selection"), ("/exports", "delivery-selection")):
        page = web.get(path, base_url=BASE).get_data(as_text=True)
        body = re.search(rf'<form[^>]*id="{identifier}"[^>]*>(.*?)</form>', page, re.S)[1]
        submits = [tag for tag in re.findall(r"<button[^>]*>", body) if 'type="button"' not in tag]
        assert " disabled" in submits[0] and " hidden" in submits[0]


def test_pages_show_readable_utc_times(tmp_path):
    import re
    from vocab import registry
    from vocab.web import create_app
    from test_capture import BASE
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "lantern")
    registry.process_pending(database)
    web = create_app(database).test_client()
    for path in ("/encounters", "/history", "/drafts", "/terms/1", "/occurrences/1"):
        page = web.get(path, base_url=BASE).get_data(as_text=True)
        assert re.search(r"\d{4}-\d\d-\d\d \d\d:\d\d UTC", page), path
        assert not re.search(r"\d{4}-\d\d-\d\dT\d\d:", page), path
    for path in ("/", "/registry", "/settings"):
        assert not re.search(r"\d{4}-\d\d-\d\dT\d\d:", web.get(path, base_url=BASE).get_data(as_text=True)), path
