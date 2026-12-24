from uuid import uuid4

import pytest

from anki_fixture import PROFILE
from delivery_fixture import DeliveryFixture
from vocab import decks, drafts, exports, registry, storage, sync
from vocab.anki import AnkiDeliveryClient

MAPPING = {"11": {"field": "Expression", "language": "en", "mode": "text"},
           "12": {"exclude": True}}
TARGET = {"deck_id": "1", "note_type_id": "11",
          "mapping": {"term": "Expression", "answer": "Gloss", "example": ""}}
DECKLESS = {key: value for key, value in TARGET.items() if key != "deck_id"}


def setup(tmp_path, *, allow_writes=True, allow_media=False):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    fake = DeliveryFixture()
    client = AnkiDeliveryClient(fake.exchange, allow_writes=allow_writes, allow_media=allow_media)
    sync.bind(database, PROFILE, MAPPING)
    sync.refresh(database, client)
    return database, client, fake


def approved(database, term):
    storage.save(database, str(uuid4()), term)
    registry.process_pending(database)
    draft_id = registry.inbox(database)[0]["decision"]["draft_id"]
    revision = drafts.update(database, draft_id, 1,
                             {"term": term, "answer": "<b>gloss</b> [sound:x.mp3]",
                              "example": "A synthetic example."}, ["fixture"], TARGET)
    assert drafts.approve(database, [(draft_id, revision)])[0][1] == "Approved"
    return draft_id, revision


def prepare_one(database, client, selected):
    result = exports.prepare(database, client, [selected])
    assert result[0][2] is None, result
    return result[0][1]


def test_dry_run_idempotent_and_no_mutation(tmp_path):
    database, client, fake = setup(tmp_path, allow_writes=False)
    selection = approved(database, "novel")
    first = prepare_one(database, client, selection)
    assert prepare_one(database, client, selection) == first
    item = exports.list_deliveries(database)[0]
    fields = item["snapshot"]["payload"]["fields"]
    assert fields["Expression"] == "novel"
    assert "&lt;b&gt;" in fields["Gloss"] and "[sound:" not in fields["Gloss"]
    assert fake.creations == 0
    with pytest.raises(ValueError, match="disabled"):
        exports.send(database, client, first)
    assert fake.creations == 0


def test_nonfirst_vocabulary_field_keeps_local_duplicate_protection(tmp_path):
    database, client, fake = setup(tmp_path)
    fake.types[0]["fields"].reverse()
    sync.refresh(database, client)
    draft_id, revision = approved(database, "novel mapping")
    identifier = prepare_one(database, client, (draft_id, revision))
    assert exports.send(database, client, identifier) == "confirmed"
    item = exports.list_deliveries(database)[0]
    assert fake.notes[item["remote_note_id"]]["fields"]["Expression"] == "novel mapping"
    storage.save(database, str(uuid4()), "novel mapping")
    registry.process_pending(database)
    assert registry.inbox(database)[0]["decision"]["category"] == "duplicate"
    other_id, other_revision = approved(database, "other mapping")
    other_revision = drafts.update(database, other_id, other_revision,
                                   {"term": "other mapping", "answer": "unique other gloss", "example": ""}, [], TARGET)
    assert drafts.approve(database, [(other_id, other_revision)])[0][1] == "Approved"
    # External addition with different first-field content must still block
    # the mapped word even though Anki's first-field validation would pass.
    other = prepare_one(database, client, (other_id, other_revision))
    next(iter(fake.notes.values()))["fields"]["Expression"] = "other mapping"
    assert exports.send(database, client, other) == "cancelled"
    assert fake.creations == 1


def test_nonfirst_vocabulary_field_respects_unrelated_first_field_conflict(tmp_path):
    database, client, fake = setup(tmp_path)
    fake.types[0]["fields"].reverse()
    sync.refresh(database, client)
    draft_id, revision = approved(database, "novel mapping")
    revision = drafts.update(database, draft_id, revision,
                             {"term": "novel mapping", "answer": "fixture gloss", "example": ""}, [], TARGET)
    assert drafts.approve(database, [(draft_id, revision)])[0][1] == "Approved"
    outcome = exports.prepare(database, client, [(draft_id, revision)])[0]
    assert outcome[1] is None and "validation" in outcome[2]
    assert fake.creations == 0


def test_target_choices_and_defaults_respect_scope_language_and_mapped_field(tmp_path):
    database, client, fake = setup(tmp_path)
    sync.bind(database, PROFILE, MAPPING, included_decks=["1"])
    sync.refresh(database, client)
    drafts.save_default_target(database, TARGET)
    storage.save(database, str(uuid4()), "novel English", language="en")
    storage.save(database, str(uuid4()), "deutsches Wort", language="de")
    registry.process_pending(database)
    rows = {item["language"]: item for item in drafts.list_drafts(database)}
    assert rows["en"]["target"] == DECKLESS and rows["de"]["target"] == {}
    with storage.connection(database) as db:
        choices = drafts.target_choices(db, "en")
        assert [deck["id"] for deck in choices["decks"]] == ["1"]
        assert choices["note_types"][0]["vocabulary_field"] == "Expression"
        assert not drafts.target_choices(db, "de")["note_types"]
    with pytest.raises(ValueError, match="study language"):
        drafts.update(database, rows["de"]["id"], 1, {"term": "deutsches Wort", "answer": "fixture"}, [], TARGET)
    with pytest.raises(ValueError, match="collection scope"):
        drafts.update(database, rows["en"]["id"], 1, {"term": "novel English", "answer": "fixture"}, [],
                      dict(TARGET, deck_id="2"))
    with pytest.raises(ValueError, match="vocabulary mapping"):
        drafts.save_default_target(database, dict(TARGET, mapping={"term": "Gloss", "answer": "Expression", "example": ""}))
    with storage.connection(database) as db:
        assert drafts.default_target(db, "en") == DECKLESS
        assert drafts.default_target(db, "de") == {}


def test_confirmed_send_and_receipt_survive_restart(tmp_path):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel"))
    assert exports.send(database, client, identifier) == "confirmed"
    storage.initialize(database)
    assert exports.send(database, client, identifier) == "confirmed"
    assert fake.creations == 1
    storage.save(database, str(uuid4()), "NOVEL")
    registry.process_pending(database)
    assert registry.inbox(database)[0]["decision"]["category"] == "duplicate"
    assert "Confirmed Anki export" in registry.inbox(database)[0]["decision"]["reason"]


@pytest.mark.parametrize("fault,expected", [
    ("after", "confirmed"), ("before", "uncertain"), ("strip_marker", "uncertain"),
    ("changed", "uncertain"), ("duplicate_marker", "uncertain"),
])
def test_reconciliation_never_resends_unknown_outcome(tmp_path, fault, expected):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel"))
    fake.fail_on, fake.failure = 1, fault
    first = exports.send(database, client, identifier)
    if fault == "after":
        assert first == "uncertain"
    storage.initialize(database)
    assert exports.send(database, client, identifier) == expected
    assert exports.send(database, client, identifier) == expected
    assert fake.creations == 1


def test_stale_revision_cancels_ready_without_mutation(tmp_path):
    database, client, fake = setup(tmp_path)
    draft_id, revision = approved(database, "novel")
    identifier = prepare_one(database, client, (draft_id, revision))
    drafts.update(database, draft_id, revision, {"term": "novel", "answer": "replacement",
                   "example": ""}, [], TARGET)
    assert exports.send(database, client, identifier) == "cancelled"
    assert fake.creations == 0


def test_external_duplicate_blocks_ready_send(tmp_path):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel"))
    # External fixture writer simulates a note added outside the registry.
    old = next(iter(fake.notes.values()))
    old["fields"]["Expression"] = "novel"
    with pytest.raises(ValueError):
        exports.send(database, client, identifier)
    assert fake.creations == 0
    assert exports.list_deliveries(database)[0]["state"] == "cancelled"


def test_reviewed_blank_note_does_not_block_export_but_changed_field_does(tmp_path):
    database, client, fake = setup(tmp_path)
    drafts.save_default_target(database, TARGET)
    note_id = list(fake.notes)[0]
    fake.notes[note_id]["fields"]["Expression"] = ""
    scan_id = sync.refresh(database, client)
    draft_id, revision = approved(database, "novel")
    assert exports.prepare(database, client, [(draft_id, revision)])[0][1] is None
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
        scan_id = sync.latest_scan(db)["id"]
    binding = sync.set_note_resolution(database, note_id, "exclude", binding["revision"], scan_id,
                                       reason="Empty mapped field")
    sync.refresh(database, client)
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        assert drafts.default_target(db) == DECKLESS
    assert draft["state"] == "draft" and draft["revision"] == revision + 1
    assert drafts.approve(database, [(draft_id, draft["revision"])])[0][1] == "Approved"
    identifier = prepare_one(database, client, (draft_id, draft["revision"]))
    item = exports.list_deliveries(database)[0]
    assert item["snapshot"]["note_resolutions"][note_id]["action"] == "exclude"
    assert exports.send(database, client, identifier) == "confirmed"
    other_id, other_revision = approved(database, "other novel")
    other = prepare_one(database, client, (other_id, other_revision))
    fake.notes[note_id]["fields"]["Expression"] = "other novel"
    with pytest.raises(ValueError):
        exports.send(database, client, other)
    assert fake.creations == 1
    assert exports.list_deliveries(database)[0]["state"] == "cancelled"


def test_changed_deck_name_invalidates_preview_and_preserves_draft(tmp_path):
    database, client, fake = setup(tmp_path)
    draft_id, revision = approved(database, "novel")
    identifier = prepare_one(database, client, (draft_id, revision))
    fake.decks[0]["name"] = "Renamed reading"
    for card in fake.cards.values():
        if card["deck"]["id"] == "1":
            card["deck"]["name"] = "Renamed reading"
    assert exports.send(database, client, identifier) == "cancelled"
    assert fake.creations == 0
    with storage.connection(database) as db:
        item = exports.delivery_row(db, identifier)
        draft = drafts.get(db, draft_id)
    assert item["attempts"][-1]["event"] == "review required"
    assert draft["state"] == "draft" and draft["revision"] == revision + 1
    assert draft["fields"]["term"] == "novel"


def test_live_progress_distinguishes_blocked_from_unsent(tmp_path, monkeypatch):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel"))
    monkeypatch.setattr(client, "validate_notes", lambda *args: [{"valid": False, "duplicateNoteIds": []}])
    runner = exports.ExportRunner(database, client)
    runner.start([identifier])
    runner.thread.join(timeout=5)
    result = runner.status()
    assert not result["active"] and result["blocked"] == 1 and result["ready"] == 0
    assert result["confirmed"] == 0 and fake.creations == 0
    assert exports.list_deliveries(database, state="ready")[0]["state"] == "ready"
    assert exports.list_deliveries(database, state="ready")[0]["attempts"][-1]["event"] == "blocked"
    runner.close()


def test_dismissed_uncertainty_stays_protected_but_leaves_recovery_filter(tmp_path):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel"))
    fake.fail_on, fake.failure = 1, "before"
    assert exports.send(database, client, identifier) == "uncertain"
    assert exports.list_deliveries(database, state="recovery")[0]["id"] == identifier
    exports.dismiss(database, identifier)
    exports.dismiss(database, identifier)
    assert not exports.list_deliveries(database, state="recovery")
    item = exports.list_deliveries(database)[0]
    assert item["state"] == "uncertain" and item["attempts"][-1]["event"] == "dismissed from active review"
    assert sum(attempt["event"] == "dismissed from active review" for attempt in item["attempts"]) == 1
    assert exports.reconcile(database, client, identifier) == "uncertain"
    assert fake.creations == 1
    assert exports.list_deliveries(database, state="recovery")[0]["id"] == identifier


def test_selected_batch_pause_and_resume(tmp_path):
    database, client, fake = setup(tmp_path)
    selections = [approved(database, term) for term in ("first fixture", "second fixture", "third fixture")]
    identifiers = [identifier for _, identifier, error in exports.prepare(database, client, selections)
                   if error is None]
    assert len(identifiers) == 3
    fake.fail_on, fake.failure = 2, "after"
    # The reply is lost in the middle of the group. The first two arrived, which a look at Anki proves.
    assert exports.send_selected(database, client, identifiers) == [
        (identifiers[0], "confirmed"), (identifiers[1], "confirmed"), (identifiers[2], "uncertain")]
    assert fake.creations == 2
    assert exports.send_selected(database, client, [identifiers[2]]) == [(identifiers[2], "uncertain")]
    assert fake.creations == 2  # Unsure is never sent again.
    fake.session = "session after a restart"
    exports.recheck(database, client, client.read_snapshot(PROFILE))
    (draft_id, revision), = [(item["id"], item["revision"]) for item in drafts.list_drafts(database, "draft")]
    assert drafts.approve(database, [(draft_id, revision)])[0][1] == "Approved"
    again = prepare_one(database, client, (draft_id, revision))
    assert exports.send_selected(database, client, [again], lambda: True) == []
    assert exports.send_selected(database, client, [again]) == [(again, "confirmed")]
    assert fake.creations == 3
    assert sorted(item["state"] for item in exports.list_deliveries(database)) == ["confirmed"] * 3 + ["rejected"]


def test_nested_deck_preview_and_explicit_create(tmp_path):
    database, client, fake = setup(tmp_path)
    identifier = decks.prepare(database, client, "Vocabulary::Winter")
    assert fake.deck_creations == 0
    assert decks.prepare(database, client, "Vocabulary::Winter") == identifier
    assert decks.create(database, client, identifier) == "confirmed"
    assert decks.create(database, client, identifier) == "confirmed"
    assert fake.deck_creations == 1
    assert {"Vocabulary", "Vocabulary::Winter"} <= {deck["name"] for deck in fake.decks}


def test_deck_creation_response_cannot_be_replaced_by_different_id(tmp_path, monkeypatch):
    database, client, fake = setup(tmp_path)
    identifier = decks.prepare(database, client, "Vocabulary::Winter")
    original_create = client.create_deck

    def create_then_replace(profile, session, name):
        result = dict(original_create(profile, session, name))
        deck = next(deck for deck in fake.decks if deck["id"] == result["id"])
        deck["id"] = "8888"
        return result

    monkeypatch.setattr(client, "create_deck", create_then_replace)
    assert decks.create(database, client, identifier) == "uncertain"
    assert decks.reconcile(database, client, identifier) == "uncertain"
    assert fake.deck_creations == 1
    with storage.connection(database) as db:
        item = decks.get(db, identifier)
    assert item["deck_id"] is None
    assert item["attempts"][-1]["event"] == "deck identity changed"
    assert any(attempt["event"] == "remote response" for attempt in item["attempts"])


def test_source_rebind_preserves_uncertain_deck_creation(tmp_path):
    database, client, fake = setup(tmp_path)
    identifier = decks.prepare(database, client, "Vocabulary::Winter")
    with storage.connection(database) as db:
        db.execute("UPDATE deck_creation SET state='sending' WHERE id=?", (identifier,))
    exports.recover_interrupted(database)
    with storage.connection(database) as db:
        item = decks.get(db, identifier)
        assert item["state"] == "uncertain" and "restarted" in item["attempts"][-1]["event"]
    with pytest.raises(ValueError, match="uncertain deck creation"):
        sync.bind(database, PROFILE, MAPPING, replace_source=True)
    assert decks.reconcile(database, client, identifier) == "uncertain"
    assert fake.deck_creations == 0


def test_deleted_confirmed_note_history_and_current_only(tmp_path):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel"))
    assert exports.send(database, client, identifier) == "confirmed"
    receipt = exports.list_deliveries(database)[0]
    note = fake.notes.pop(receipt["remote_note_id"])
    for card_id in note["cardIds"]:
        del fake.cards[card_id]
    sync.refresh(database, client)
    storage.save(database, str(uuid4()), "novel")
    registry.process_pending(database)
    row = registry.inbox(database)[0]
    assert row["decision"]["category"] == "duplicate"
    assert "Previously observed" in row["decision"]["reason"]
    registry.set_policy(database, "current-only")
    storage.save(database, str(uuid4()), "novel")
    registry.process_pending(database)
    assert registry.inbox(database)[0]["decision"]["action"] == "readd"
    assert registry.add_purpose(database, row["term_id"], "restudy after deletion", "Review again", readd=True)


def test_export_web_flow_defaults_to_no_mutation(tmp_path):
    from vocab.web import create_app
    from test_capture import BASE, form
    database, client, fake = setup(tmp_path, allow_writes=False)
    draft_id, revision = approved(database, "novel")
    web = create_app(database, anki_reader=client).test_client()
    response = web.post("/exports/prepare", base_url=BASE,
                        data={**form(web), "selected": f"{draft_id}:{revision}"})
    assert response.status_code == 200
    assert "Intent" in response.get_data(as_text=True)
    assert web.post("/exports/start", base_url=BASE, data=form(web)).status_code == 503
    assert fake.creations == 0


def test_preview_entire_approved_capture_batch(tmp_path):
    from vocab.web import create_app
    from test_capture import BASE, form
    database, client, fake = setup(tmp_path)
    storage.save(database, str(uuid4()), "first fixture\nsecond fixture")
    registry.process_pending(database)
    batch_id = storage.recent(database)[0]["batch_id"]
    expected = []
    for draft in drafts.list_drafts(database, batch_id=batch_id):
        revision = drafts.update(database, draft["id"], draft["revision"],
                                 {"term": draft["fields"]["term"], "answer": "fixture definition"}, [], TARGET)
        assert drafts.approve(database, [(draft["id"], revision)])[0][1] == "Approved"
        expected.append(draft["id"])
    outside = approved(database, "unrelated fixture")[0]
    web = create_app(database, anki_reader=client).test_client()
    selection = drafts.matching_selections(database, "approved", batch_id=batch_id)
    response = web.post("/exports/prepare", base_url=BASE, data={
        **form(web), "scope": "matching", "state": "approved", "batch": batch_id,
        "selection_fingerprint": drafts.selection_fingerprint(selection),
    })
    assert response.status_code == 200
    deliveries = exports.list_deliveries(database)
    assert {item["draft_id"] for item in deliveries} == set(expected)
    assert outside not in {item["draft_id"] for item in deliveries} and fake.creations == 0


def test_synthetic_sentinel_removal_blocks_send(tmp_path):
    database, client, fake = setup(tmp_path)
    sentinel = "vocabtest_" + "b" * 32
    note = next(iter(fake.notes.values()))
    note["tags"].append(sentinel)
    guarded = AnkiDeliveryClient(fake.exchange, allow_writes=True,
                                test_profile=PROFILE, test_sentinel=sentinel)
    identifier = prepare_one(database, guarded, approved(database, "novel"))
    note["tags"].remove(sentinel)
    from vocab.anki import AnkiReadError
    with pytest.raises(AnkiReadError, match="sentinel"):
        exports.send(database, guarded, identifier)
    assert fake.creations == 0


def test_proven_pre_dispatch_failure_is_rejected_not_uncertain(tmp_path, monkeypatch):
    from vocab.anki import AnkiReadError
    database, client, fake = setup(tmp_path)
    draft_id, revision = approved(database, "novel")
    identifier = prepare_one(database, client, (draft_id, revision))
    original = client.check_scope
    def fail_only_create(profile, session, method):
        if method == "notes.createMany":
            raise AnkiReadError("Synthetic scope changed.")
        original(profile, session, method)
    monkeypatch.setattr(client, "check_scope", fail_only_create)
    assert exports.send(database, client, identifier) == "rejected"
    assert fake.creations == 0
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        assert draft["state"] == "draft" and draft["revision"] == revision + 1


def test_manual_noncreation_requires_wait_and_releases_draft(tmp_path, monkeypatch):
    database, client, fake = setup(tmp_path)
    draft_id, revision = approved(database, "novel recovery")
    identifier = prepare_one(database, client, (draft_id, revision))
    fake.fail_on, fake.failure = 1, "before"
    assert exports.send(database, client, identifier) == "uncertain"
    with pytest.raises(ValueError, match="10 minutes"):
        exports.reject_noncreation(database, client, identifier, "Checked Anki")
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    assert exports.reject_noncreation(database, client, identifier, "Checked Anki") == "rejected"
    with storage.connection(database) as db:
        assert drafts.get(db, draft_id)["state"] == "draft"
        assert drafts.get(db, draft_id)["revision"] == revision + 1
        assert exports.delivery_row(db, identifier)["attempts"][-1]["reason"] == "Checked Anki"
    registry.set_policy(database, "current-only")
    assert fake.creations == 1


@pytest.mark.parametrize("fault", ["strip_marker", "after"])
def test_manual_noncreation_refuses_existing_note(tmp_path, monkeypatch, fault):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel recovery"))
    fake.fail_on, fake.failure = 1, fault
    assert exports.send(database, client, identifier) == "uncertain"
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    with pytest.raises(ValueError, match="9100000000000001"):
        exports.reject_noncreation(database, client, identifier, "Checked Anki")
    assert fake.creations == 1


@pytest.mark.parametrize("code,expected", [(1001,"rejected"), (1002,"rejected"),
    (1003,"rejected"), (1004,"rejected"), (1005,"rejected"), (-32602,"rejected"), (1009,"uncertain")])
def test_creation_rpc_refusals(tmp_path, monkeypatch, code, expected):
    from vocab.anki import AnkiRPCError
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel refusal"))

    def refuse(*args):
        raise AnkiRPCError(code)

    monkeypatch.setattr(client, "create_notes", refuse)
    assert exports.send(database, client, identifier) == expected
    assert any(a.get("code") == code for a in exports.list_deliveries(database)[0]["attempts"])
    assert fake.creations == 0


def test_export_text_preserves_quotes_and_neutralizes_directives():
    assert exports.html_text("don't \"quote\" e\u0301 [sound:x] [latex] [$] [$$] [anki:x]") == (
        "don't \"quote\" é &#91;sound:x] &#91;latex] &#91;$] &#91;$$] &#91;anki:x]")


def test_deck_noncreation_releases_path(tmp_path, monkeypatch):
    from vocab.anki import AnkiReadError
    database, client, fake = setup(tmp_path)
    identifier = decks.prepare(database, client, "Recovery fixture")

    def fail(*args):
        raise AnkiReadError("fixture connection lost")

    monkeypatch.setattr(client, "create_deck", fail)
    assert decks.create(database, client, identifier) == "uncertain"
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    assert decks.cancel_noncreation(database, client, identifier, "Checked path") == "cancelled"
    assert decks.prepare(database, client, "Recovery fixture") != identifier
    assert fake.deck_creations == 0


def test_rpc_error_after_creation_is_confirmed(tmp_path, monkeypatch):
    from vocab.anki import AnkiRPCError
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel response"))
    original = client.create_notes

    def create_then_error(*args):
        original(*args)
        raise AnkiRPCError(1003)

    monkeypatch.setattr(client, "create_notes", create_then_error)
    assert exports.send(database, client, identifier) == "confirmed"
    assert fake.creations == 1


def test_tag_case_and_unicode_readback(tmp_path, monkeypatch):
    import unicodedata
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "café"))
    original = client.create_notes

    def change_storage_form(*args):
        result = original(*args)
        note = fake.notes[result[0][0]]
        note["fields"] = {k: unicodedata.normalize("NFD", v) for k, v in note["fields"].items()}
        note["tags"] = ["Fixture" if t == "fixture" else t for t in note["tags"]]
        return result

    monkeypatch.setattr(client, "create_notes", change_storage_form)
    assert exports.send(database, client, identifier) == "confirmed"


def test_group_success_uses_targeted_readback(tmp_path):
    database, client, fake = setup(tmp_path)
    selections = [approved(database, "novel fast one"), approved(database, "novel fast two")]
    ids = [row[1] for row in exports.prepare(database, client, selections)]
    fake.requests.clear()
    assert exports.send_selected(database, client, ids) == [(identifier, "confirmed") for identifier in ids]
    assert fake.requests.count("api.describe") == 2  # one preflight for the group, final refresh
    with storage.connection(database) as db:
        assert all(sync.observations(db, drafts.get(db, draft_id)["term_id"])
                   for draft_id, _ in selections)


def test_manual_recovery_refuses_failed_read(tmp_path, monkeypatch):
    from vocab.anki import AnkiReadError
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "novel read failure"))
    fake.fail_on, fake.failure = 1, "before"
    assert exports.send(database, client, identifier) == "uncertain"
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)

    def fail(*args):
        raise AnkiReadError("fixture read unavailable")

    monkeypatch.setattr(client, "read_snapshot", fail)
    with pytest.raises(AnkiReadError):
        exports.reject_noncreation(database, client, identifier, "Checked Anki")
    assert exports.list_deliveries(database)[0]["state"] == "uncertain"
    assert fake.creations == 1


def test_manual_recovery_blocks_late_original_before_new_send(tmp_path, monkeypatch):
    database, client, fake = setup(tmp_path)
    draft_id, revision = approved(database, "novel late response")
    identifier = prepare_one(database, client, (draft_id, revision))
    frozen = exports.list_deliveries(database)[0]["snapshot"]
    fake.fail_on, fake.failure = 1, "before"
    assert exports.send(database, client, identifier) == "uncertain"
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    assert exports.reject_noncreation(database, client, identifier, "Checked Anki") == "rejected"
    assert drafts.approve(database, [(draft_id, revision + 1)])[0][1] == "Approved"
    replacement = prepare_one(database, client, (draft_id, revision + 1))
    # Simulate the original in-flight request eventually committing.
    client.create_notes(PROFILE, fake.session, [frozen["payload"]])
    with pytest.raises(ValueError, match="validation|duplicate"):
        exports.send(database, client, replacement)
    assert fake.creations == 2


def test_export_shutdown_finishes_current_group_and_stops(tmp_path, monkeypatch):
    from threading import Event
    database, client, fake = setup(tmp_path)
    ids = [row[1] for row in exports.prepare(database, client, [
        approved(database, "shutdown fixture first"), approved(database, "shutdown fixture second")])]
    entered, release = Event(), Event()
    original = client.create_notes

    def slow(*args):
        entered.set()
        assert release.wait(3)
        return original(*args)

    monkeypatch.setattr(client, "create_notes", slow)
    monkeypatch.setattr(exports, "GROUP", 1)
    runner = exports.ExportRunner(database, client)
    runner.start(ids)
    try:
        assert entered.wait(3)
        runner.stop()
        release.set()
        runner.close()
        assert not runner.status()["active"]
        assert runner.status()["confirmed"] == 1
        assert runner.status()["ready"] == 1
        assert fake.creations == 1
    finally:
        release.set()
        runner.close()


def test_restored_ready_intent_has_noncreation_exit(tmp_path, monkeypatch):
    from io import BytesIO
    from vocab import maintenance
    database, client, fake = setup(tmp_path / "original")
    identifier = prepare_one(database, client, approved(database, "restore recovery fixture"))
    archive = BytesIO()
    maintenance.backup(database.parent, archive)
    archive.seek(0)
    restored = tmp_path / "restored"
    maintenance.restore(restored, archive)
    database = restored / "registry.sqlite3"
    with pytest.raises(ValueError, match="10 minutes"):
        exports.reject_noncreation(database, client, identifier, "Checked restored item")
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    assert exports.reject_noncreation(database, client, identifier, "Checked restored item") == "rejected"
    exports.acknowledge_restore(database, client)
    assert fake.creations == 0


def test_rpc_refusal_with_unavailable_read_stays_uncertain(tmp_path, monkeypatch):
    from vocab.anki import AnkiRPCError, AnkiReadError
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "refused read fixture"))

    def fail_read(*args):
        raise AnkiReadError("fixture unavailable")

    def refuse(*args):
        monkeypatch.setattr(client, "read_snapshot", fail_read)
        raise AnkiRPCError(1003)

    monkeypatch.setattr(client, "create_notes", refuse)
    assert exports.send(database, client, identifier) == "uncertain"
    assert fake.creations == 0


def test_manual_noncreation_checks_profile(tmp_path, monkeypatch):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "source recovery fixture"))
    fake.fail_on, fake.failure = 1, "before"
    assert exports.send(database, client, identifier) == "uncertain"
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    fake.profile = "Other synthetic profile"
    from vocab.anki import AnkiReadError
    with pytest.raises(AnkiReadError, match="profile"):
        exports.reject_noncreation(database, client, identifier, "Checked Anki")
    assert fake.creations == 1


def test_case_changed_operation_marker_stays_uncertain(tmp_path, monkeypatch):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "marker case fixture"))
    original = client.create_notes

    def change_marker(*args):
        result = original(*args)
        note = fake.notes[result[0][0]]
        note["tags"] = [t.upper() if t.startswith("vocabop") else t for t in note["tags"]]
        return result

    monkeypatch.setattr(client, "create_notes", change_marker)
    assert exports.send(database, client, identifier) == "uncertain"
    assert fake.creations == 1


def add_blank_fixture_note(fake, tag=None):
    from copy import deepcopy
    original = next(iter(fake.notes.values()))
    note = deepcopy(original)
    note_id, card_id = "9500000000000000", "234567"
    card = deepcopy(fake.cards[note["cardIds"][0]])
    card.update(id=card_id, noteId=note_id)
    note.update(id=note_id, cardIds=[card_id], fields={"Expression": "", "Gloss": "blank fixture"})
    if tag:
        note["tags"].append(tag)
    fake.notes[note_id] = note
    fake.cards[card_id] = card
    return note_id


def test_note_review_unlocks_noncreation_without_changing_frozen_draft(tmp_path, monkeypatch):
    database, client, fake = setup(tmp_path)
    selected = approved(database, "recovery review fixture")
    identifier = prepare_one(database, client, selected)
    fake.fail_on, fake.failure = 1, "before"
    assert exports.send(database, client, identifier) == "uncertain"
    note_id = add_blank_fixture_note(fake)
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    with pytest.raises(ValueError, match="Complete the vocabulary mapping") as error:
        exports.reject_noncreation(database, client, identifier, "Checked fixture")
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
        scan = sync.latest_scan(db)
    updated = sync.set_note_resolution(database, note_id, "exclude", binding["revision"], scan["id"],
                                       reason="Synthetic blank field")
    assert note_id in str(error.value)
    assert updated["revision"] == binding["revision"] + 1
    with storage.connection(database) as db:
        draft = drafts.get(db, selected[0])
        assert draft["state"] == "approved" and draft["revision"] == selected[1]
    with pytest.raises(ValueError, match="Reconcile uncertain"):
        sync.bind(database, PROFILE, {"11": {"field": "Gloss", "language": "en", "mode": "text"},
                                       "12": {"exclude": True}})
    with pytest.raises(ValueError, match="Reconcile uncertain"):
        registry.set_policy(database, "current-only")
    assert exports.reject_noncreation(database, client, identifier, "Checked fixture") == "rejected"
    assert fake.creations == 1
    with storage.connection(database) as db:
        assert drafts.get(db, selected[0])["state"] == "draft"


def test_reconcile_confirmed_note_after_note_review_revision(tmp_path):
    database, client, fake = setup(tmp_path)
    selected = approved(database, "recovery confirmed fixture")
    identifier = prepare_one(database, client, selected)
    fake.fail_on, fake.failure = 1, "after"
    assert exports.send(database, client, identifier) == "uncertain"
    note_id = add_blank_fixture_note(fake)
    scan = sync.refresh(database, client)
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
    sync.set_note_resolution(database, note_id, "exclude", binding["revision"], scan, reason="Synthetic blank")
    assert exports.reconcile(database, client, identifier) == "confirmed"
    assert fake.creations == 1


def test_note_review_cannot_bypass_matching_operation_marker(tmp_path, monkeypatch):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "marker review fixture"))
    fake.fail_on, fake.failure = 1, "before"
    assert exports.send(database, client, identifier) == "uncertain"
    marker = exports.list_deliveries(database)[0]["snapshot"]["marker"]
    note_id = add_blank_fixture_note(fake, tag=marker)
    scan = sync.refresh(database, client)
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
    sync.set_note_resolution(database, note_id, "exclude", binding["revision"], scan, reason="Synthetic blank")
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    with pytest.raises(ValueError, match="Operation marker found"):
        exports.reject_noncreation(database, client, identifier, "Checked fixture")
    assert exports.list_deliveries(database)[0]["state"] == "uncertain"


def test_note_review_refused_while_sending(tmp_path):
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "sending review fixture"))
    note_id = add_blank_fixture_note(fake)
    scan = sync.refresh(database, client)
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
        db.execute("UPDATE delivery SET state='sending' WHERE id=?", (identifier,))
    with pytest.raises(ValueError, match="sending|Reconcile uncertain"):
        sync.set_note_resolution(database, note_id, "exclude", binding["revision"], scan,
                                 reason="Synthetic blank")


def test_profile_rename_recovery_names_expected_profile(tmp_path, monkeypatch):
    from vocab.anki import AnkiReadError
    database, client, fake = setup(tmp_path)
    identifier = prepare_one(database, client, approved(database, "rename recovery fixture"))
    fake.fail_on, fake.failure = 1, "before"
    assert exports.send(database, client, identifier) == "uncertain"
    fake.profile = "Renamed synthetic profile"
    monkeypatch.setattr(exports, "NONCREATION_WAIT_SECONDS", 0)
    with pytest.raises(AnkiReadError, match=PROFILE) as error:
        exports.reject_noncreation(database, client, identifier, "Checked fixture")
    assert "rename" in str(error.value).lower() and "recovery" in str(error.value).lower()
    assert exports.reconcile(database, client, identifier) == "uncertain"
    assert PROFILE in exports.list_deliveries(database)[0]["attempts"][-1]["reason"]
    from vocab.web import create_app
    from test_capture import BASE
    page = create_app(database, anki_reader=client).test_client().get("/exports", base_url=BASE)
    assert PROFILE in page.get_data(as_text=True) and "rename it back" in page.get_data(as_text=True)
    assert fake.creations == 1


def test_two_cards_for_one_word_are_never_sent_together(tmp_path):
    """The second card has to be compared with a collection that already holds the first."""
    database, client, fake = setup(tmp_path)
    first = approved(database, "novel sense")
    with storage.connection(database) as db:
        term_id = drafts.get(db, first[0])["term_id"]
    second = registry.add_purpose(database, term_id, "another sense", "Separate meaning")
    with storage.connection(database) as db:
        revision = drafts.get(db, second)["revision"]
    revision = drafts.update(database, second, revision, {"term": "novel sense", "answer": "another answer", "example": ""},
                             [], TARGET)
    other = approved(database, "different word")
    assert drafts.approve(database, [(second, revision)])[0][1] == "Approved"
    ids = [row[1] for row in exports.prepare(database, client, [first, (second, revision), other])]
    assert list(exports.groups(database, ids)) == [[ids[0]], [ids[1], ids[2]]]
