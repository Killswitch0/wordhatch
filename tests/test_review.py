from uuid import uuid4

import pytest

from vocab import drafts, library, registry, storage
from vocab.web import create_app
from test_capture import BASE, form


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "registry.sqlite3"
    storage.initialize(path)
    return path


def capture(database, text):
    storage.save(database, str(uuid4()), text)
    registry.process_pending(database)
    return registry.inbox(database)


def test_distinct_meaning_is_idempotent(database):
    row = capture(database, "bank")[0]
    term_id = row["term_id"]
    first = registry.add_purpose(database, term_id, "River edge", "Different meaning")
    second = registry.add_purpose(database, term_id, " river  EDGE ", "Same meaning")
    assert first == second
    assert len(registry.term_detail(database, term_id)["drafts"]) == 2


def test_correction_keeps_raw_and_old_decision(database):
    row = capture(database, "bnak")[0]
    registry.resolve_occurrence(database, row["id"], "correct", "Typo", corrected="bank")
    corrected = registry.get_occurrence(database, row["id"])
    assert corrected["raw_form"] == "bnak"
    assert corrected["context"]["corrected_form"] == "bank"
    assert corrected["decision"]["previous"]["category"] == "new"
    assert registry.term_detail(database, corrected["term_id"])["key"] == "bank"
    assert registry.term_detail(database, row["term_id"])["drafts"][0]["state"] == "rejected"
    repeated = capture(database, "bnak")[0]
    assert repeated["decision"]["category"] == "new"


def test_review_blocks_then_allows_approval(database):
    rows = capture(database, "run\nran")
    original = next(row for row in rows if row["raw_form"] == "run")
    draft_id = original["decision"]["draft_id"]
    revision = drafts.update(database, draft_id, 1,
                             {"term": "run", "answer": "move quickly", "example": ""}, [], {})
    assert "Resolve" in drafts.approve(database, [(draft_id, revision)])[0][1]
    registry.resolve_occurrence(database, original["id"], "keep", "I want this form")
    assert drafts.approve(database, [(draft_id, revision)]) == [(draft_id, "Approved")]
    next_revision = drafts.update(database, draft_id, revision,
                                  {"term": "run", "answer": "move fast", "example": ""}, ["verb"], {})
    assert next_revision == revision + 1
    assert "changed" in drafts.approve(database, [(draft_id, revision)])[0][1]
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        assert draft["state"] == "draft" and draft["approved_revision"] is None
    assert drafts.approve(database, [(draft_id, next_revision)])[0][1] == "Approved"
    registry.set_policy(database, "all-history")
    with storage.connection(database) as db:
        assert drafts.get(db, draft_id)["state"] == "draft"


def test_edit_conflict_and_batch_selection(database):
    rows = capture(database, "bank\ncat")
    ids = {row["raw_form"]: row["decision"]["draft_id"] for row in rows}
    revision = drafts.update(database, ids["bank"], 1,
                             {"term": "bank", "answer": "river edge", "example": ""}, [], {})
    with pytest.raises(ValueError, match="changed"):
        drafts.update(database, ids["bank"], 1,
                      {"term": "bank", "answer": "stale answer", "example": ""}, [], {})
    outcomes = drafts.approve(database, [(ids["bank"], revision), (ids["cat"], 1)])
    assert outcomes[0][1] == "Approved" and "useful answer" in outcomes[1][1]
    storage.initialize(database)
    with storage.connection(database) as db:
        assert drafts.get(db, ids["bank"])["fields"]["answer"] == "river edge"


def test_review_ui_and_registry_search(database):
    row = capture(database, "bank")[0]
    client = create_app(database).test_client()
    query = client.get("/registry?q=bank", base_url=BASE)
    assert query.status_code == 200 and "bank" in query.get_data(as_text=True)
    draft_id = row["decision"]["draft_id"]
    assert client.get(f"/drafts/{draft_id}", base_url=BASE).status_code == 200
    response = client.post(f"/drafts/{draft_id}", base_url=BASE, data={
        **form(client), "revision": 1, "term": "bank", "answer": "<b>river edge</b>",
        "example": "fixture", "action": "approve",
    })
    assert response.status_code == 303
    html = client.get(response.headers["Location"], base_url=BASE).get_data(as_text=True)
    assert "&lt;b&gt;river edge&lt;/b&gt;" in html


def test_ignore_restore_and_reopen_preserve_preparation(database):
    row = capture(database, "bank")[0]
    draft_id = row["decision"]["draft_id"]
    revision = drafts.update(database, draft_id, 1, {"term": "bank", "answer": "river edge"}, [], {})
    registry.set_ignored(database, row["term_id"], True)
    registry.set_ignored(database, row["term_id"], False)
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        assert draft["revision"] == revision + 2 and draft["state"] == "draft"
        assert draft["fields"]["answer"] == "river edge"
    drafts.reject(database, draft_id, draft["revision"])
    drafts.reopen(database, draft_id, draft["revision"] + 1)
    with storage.connection(database) as db:
        assert drafts.get(db, draft_id)["fields"]["answer"] == "river edge"


def test_skipping_last_encounter_closes_pending_work(database):
    row = capture(database, "bank")[0]
    draft_id = row["decision"]["draft_id"]
    registry.resolve_occurrence(database, row["id"], "skip", "Not useful now")
    with storage.connection(database) as db:
        assert drafts.get(db, draft_id)["state"] == "rejected"


def test_inbox_filters_and_paging_cover_older_encounters(database):
    capture(database, "run\nran\n" + "\n".join(f"fixture {index}" for index in range(101)))
    first_batch = storage.recent(database)[0]["batch_id"]
    capture(database, "unrelated fixture")
    client = create_app(database).test_client()
    response = client.get(f"/encounters?batch={first_batch}&state=all", base_url=BASE)
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and "Page 1" in html and ">Next</a>" in html
    assert "<strong>unrelated fixture</strong>" not in html
    assert "<strong>run</strong>" not in html
    second = client.get(f"/encounters?batch={first_batch}&state=all&page=1", base_url=BASE).get_data(as_text=True)
    assert "<strong>run</strong>" in second and "Page 2" in second
    review = client.get(f"/encounters?batch={first_batch}&state=review", base_url=BASE).get_data(as_text=True)
    assert "<strong>run</strong>" in review and "<strong>ran</strong>" in review
    assert "<strong>fixture 100</strong>" not in review
    assert client.get("/encounters?state=invalid", base_url=BASE).status_code == 400


def test_study_language_is_persistent_capture_default(database):
    client = create_app(database).test_client()
    response = client.post("/registry/language", base_url=BASE,
                           data={**form(client), "language": "DE"})
    assert response.status_code == 303
    restarted = create_app(database).test_client()
    assert 'name="language" value="de"' in restarted.get("/", base_url=BASE).get_data(as_text=True)
    with storage.connection(database) as db:
        assert registry.study_language(db) == "de"
    assert restarted.post("/registry/language", base_url=BASE,
                          data={**form(restarted), "language": "invalid language"}).status_code == 400


def test_context_edit_preserves_original_and_detects_stale_submission(database):
    row = capture(database, "bank")[0]
    initial = registry.get_occurrence(database, row["id"])
    draft_id = initial["decision"]["draft_id"]
    revision = drafts.update(database, draft_id, 1, {"term": "bank", "answer": "river edge", "example": "Manual example"}, [], {})
    client = create_app(database).test_client()
    path = f"/occurrences/{row['id']}/context"
    response = client.post(path, base_url=BASE, data={**form(client), "context_version": initial["context_version"],
                                                    "sentence": "The river bank was steep.", "title": "Synthetic book"})
    assert response.status_code == 303
    updated = registry.get_occurrence(database, row["id"])
    assert updated["raw_form"] == "bank" and updated["context"]["title"] == "Synthetic book"
    assert updated["context"]["context_edits"][0]["previous"]["sentence"] is None
    stale = client.post(path, base_url=BASE, data={**form(client), "context_version": initial["context_version"],
                                                "sentence": "Stale input"})
    html = stale.get_data(as_text=True)
    assert stale.status_code == 409 and "Stale input" in html and "The river bank was steep." in html
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
    assert draft["revision"] == revision and draft["fields"]["example"] == "Manual example"


def test_approve_and_next_moves_only_after_success(database):
    rows = capture(database, "bank\ncat")
    ids = {row["raw_form"]: row["decision"]["draft_id"] for row in rows}
    client = create_app(database).test_client()
    failed = client.post(f"/drafts/{ids['cat']}", base_url=BASE,
                         data={**form(client), "revision": 1, "term": "cat", "action": "approve-next"})
    assert failed.status_code == 409
    accepted = client.post(f"/drafts/{ids['cat']}", base_url=BASE,
                           data={**form(client), "revision": 1, "term": "cat", "answer": "domestic animal",
                                 "action": "approve-next"})
    assert accepted.status_code == 303 and accepted.headers["Location"].endswith(f"/drafts/{ids['bank']}")
    last = client.post(f"/drafts/{ids['bank']}", base_url=BASE,
                       data={**form(client), "revision": 1, "term": "bank", "answer": "river edge",
                             "action": "approve-next"})
    assert last.status_code == 303 and "state=approved" in last.headers["Location"]
    assert len(drafts.list_drafts(database, "approved")) == 2


def test_batch_preparation_filters_and_freezes_matching_selection(database):
    first = capture(database, "bank\ncat")
    batch_id = storage.recent(database)[0]["batch_id"]
    ids = {row["raw_form"]: row["decision"]["draft_id"] for row in first}
    bank_id = next(row["term_id"] for row in first if row["raw_form"] == "bank")
    other_purpose = registry.add_purpose(database, bank_id, "other meaning", "Separate card")
    capture(database, "dog\nbank")
    later_batch = storage.recent(database)[0]["batch_id"]
    dog_id = next(row["decision"]["draft_id"] for row in registry.inbox(database) if row["raw_form"] == "dog")
    assert {row["id"] for row in drafts.list_drafts(database, batch_id=batch_id)} == set(ids.values())
    assert {row["id"] for row in drafts.list_drafts(database, batch_id=later_batch)} == {ids["bank"], dog_id}
    for term, identifier in ids.items():
        drafts.update(database, identifier, 1, {"term": term, "answer": "fixture answer"}, [], {})
    client = create_app(database).test_client()
    html = client.get(f"/drafts?batch={batch_id}", base_url=BASE).get_data(as_text=True)
    assert "<strong>bank</strong>" in html and "<strong>cat</strong>" in html
    assert "<strong>dog</strong>" not in html and "other meaning" not in html
    selection = drafts.matching_selections(database, "all", batch_id=batch_id)
    old_fingerprint = drafts.selection_fingerprint(selection)
    drafts.update(database, ids["cat"], 2, {"term": "cat", "answer": "new fixture answer"}, [], {})
    request_data = {**form(client), "scope": "matching", "state": "all", "batch": batch_id,
                    "selection_fingerprint": old_fingerprint}
    stale = client.post("/drafts/approve", base_url=BASE, data=request_data)
    assert stale.status_code == 409 and "Matching drafts or revisions changed" in stale.get_data(as_text=True)
    assert not drafts.list_drafts(database, "approved")
    request_data["selection_fingerprint"] = drafts.selection_fingerprint(drafts.matching_selections(database, "all", batch_id=batch_id))
    assert client.post("/drafts/approve", base_url=BASE, data=request_data).status_code == 200
    assert {row["id"] for row in drafts.list_drafts(database, "approved")} == set(ids.values())
    assert {row["id"] for row in drafts.list_drafts(database, "draft")} == {dog_id, other_purpose}


def test_linked_encounter_includes_the_existing_draft_in_its_batch(database):
    first = capture(database, "walk")[0]
    second = capture(database, "walked")[0]
    batch_id = storage.recent(database)[0]["batch_id"]
    assert not drafts.list_drafts(database, batch_id=batch_id)
    registry.resolve_occurrence(database, second["id"], "link", "Same vocabulary", match_id=first["term_id"])
    assert [draft["id"] for draft in drafts.list_drafts(database, batch_id=batch_id)] == [first["decision"]["draft_id"]]
    assert registry.get_occurrence(database, second["id"])["raw_form"] == "walked"


def test_approve_and_next_stays_in_selected_batch(database):
    first = capture(database, "bank")
    batch_id = storage.recent(database)[0]["batch_id"]
    bank = first[0]["decision"]["draft_id"]
    capture(database, "cat")
    client = create_app(database).test_client()
    response = client.post(f"/drafts/{bank}?batch={batch_id}", base_url=BASE, data={
        **form(client), "revision": 1, "term": "bank", "answer": "fixture", "action": "approve-next",
    })
    assert response.status_code == 303 and "state=approved" in response.headers["Location"]
    assert f"batch={batch_id}" in response.headers["Location"]
    assert drafts.list_drafts(database, "draft")[0]["fields"]["term"] == "cat"


def test_term_history_paging_and_normalized_registry_search(database):
    capture(database, "it's\n" + "\n".join("it's" for _ in range(103)))
    term_id = registry.inbox(database)[0]["term_id"]
    first = registry.term_detail(database, term_id)
    last = registry.term_detail(database, term_id, page=1)
    assert first["encounter_summary"]["encounters"] == 104
    assert first["encounter_more"] and len(first["occurrences"]) == 100
    assert len(last["occurrences"]) == 4 and not last["encounter_more"]
    assert {row["id"] for row in first["occurrences"]}.isdisjoint({row["id"] for row in last["occurrences"]})
    terms = library.search(database, "It’s")["words"]
    assert [term["id"] for term in terms] == [term_id]
    client = create_app(database).test_client()
    page = client.get(f"/terms/{term_id}?page=1", base_url=BASE).get_data(as_text=True)
    assert "First collected" in page and "Last encountered" in page and "Page 2" in page


@pytest.mark.parametrize("action", ["link", "keep", "skip"])
def test_duplicate_review_reason_is_optional(database, action):
    first = capture(database, "walk")[0]
    second = capture(database, "walked")[0]
    kwargs = {"acknowledged_ids": [first["term_id"]]}
    if action == "link":
        kwargs["match_id"] = first["term_id"]
    registry.resolve_occurrence(database, second["id"], action, "", **kwargs)
    row = registry.get_occurrence(database, second["id"])
    assert row["decision"]["resolution"]["action"] == action
    assert row["decision"]["resolution"]["reason"] == ""
    assert row["decision"]["previous"]["category"] == "possible"


def test_correct_still_requires_reason(database):
    row = capture(database, "bnak")[0]
    with pytest.raises(ValueError, match="reason"):
        registry.resolve_occurrence(database, row["id"], "correct", "", corrected="bank")


def test_keyboard_list_and_return_links(database):
    row = capture(database, "keyboard fixture")[0]
    draft_id = row["decision"]["draft_id"]
    browser = create_app(database).test_client()
    inbox = browser.get("/encounters", base_url=BASE).get_data(as_text=True)
    assert 'data-keyboard-list' in inbox and f'id="occurrence-row-{row["id"]}"' in inbox
    preparation = browser.get(f"/drafts?batch={row['batch_id']}", base_url=BASE).get_data(as_text=True)
    assert 'data-keyboard-list' in preparation and f'id="draft-row-{draft_id}"' in preparation
    editor = browser.get(f"/drafts/{draft_id}?batch={row['batch_id']}", base_url=BASE).get_data(as_text=True)
    assert 'data-return-to-list' in editor and f'#draft-row-{draft_id}' in editor
    occurrence = browser.get(f"/occurrences/{row['id']}", base_url=BASE).get_data(as_text=True)
    assert 'data-return-to-list' in occurrence and f'#occurrence-row-{row["id"]}' in occurrence
