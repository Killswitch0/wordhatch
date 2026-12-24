from uuid import uuid4

import pytest

from vocab import drafts, library, registry, storage, sync
from test_capture import BASE
from vocab.web import create_app
from anki_fixture import PROFILE, SyntheticAnki
from vocab.anki import AnkiReadClient


def test_merge_conflict_preview_and_redirect(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "colour\ncolor")
    registry.process_pending(database)
    rows = {row["raw_form"]: row for row in registry.inbox(database)}
    source, target = rows["colour"]["term_id"], rows["color"]["term_id"]
    # The first form has an open draft and the second has a review warning.
    with storage.connection(database) as db:
        preview = registry.merge_preview(db, source, target)
    registry.merge_terms(database, source, target, preview["fingerprint"], "Regional spelling")
    detail = registry.term_detail(database, target)
    assert {alias["key"] for alias in detail["aliases"]} == {"colour"}
    assert len(detail["occurrences"]) == 2
    assert registry.term_detail(database, source)["id"] == target
    storage.save(database, str(uuid4()), "COLOUR")
    registry.process_pending(database)
    latest = registry.inbox(database)[0]
    assert latest["term_id"] == target and latest["decision"]["category"] == "duplicate"
    assert "Merged spelling" in latest["decision"]["reason"]
    matches = library.search(database, "colour")["words"]
    assert [row["id"] for row in matches] == [target]
    draft = drafts.list_drafts(database)[0]
    assert draft["term_id"] == target and draft["fields"]["term"] == "colour"
    revision = drafts.update(database, draft["id"], draft["revision"],
                             dict(draft["fields"], answer="paint hue"), [], {})
    assert drafts.approve(database, [(draft["id"], revision)])[0][1] == "Approved"
    web = create_app(database).test_client()
    assert web.get(f"/terms/{target}", base_url=BASE).status_code == 200


def test_merge_refuses_same_open_purpose(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "cat\ndog")
    registry.process_pending(database)
    rows = registry.inbox(database)
    source, target = rows[0]["term_id"], rows[1]["term_id"]
    with storage.connection(database) as db:
        preview = registry.merge_preview(db, source, target)
    assert preview["conflicts"] == [""]
    with pytest.raises(ValueError, match="conflicting"):
        registry.merge_terms(database, source, target, preview["fingerprint"], "Fixture")
    assert registry.term_detail(database, source)["id"] == source


def test_merge_keeps_anki_observation_history(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    fake = SyntheticAnki(4)
    client = AnkiReadClient(fake.exchange)
    sync.bind(database, PROFILE, {"11": {"field": "Expression", "language": "en"}, "12": {"exclude": True}})
    sync.refresh(database, client)
    storage.save(database, str(uuid4()), "took off")
    registry.process_pending(database)
    row = registry.inbox(database)[0]
    terms = library.search(database, "take off")["words"]
    target = terms[0]["id"]
    with storage.connection(database) as db:
        preview = registry.merge_preview(db, row["term_id"], target)
    registry.merge_terms(database, row["term_id"], target, preview["fingerprint"], "Same expression")
    assert registry.term_detail(database, target)["observations"]
    storage.save(database, str(uuid4()), "took off")
    registry.process_pending(database)
    assert registry.inbox(database)[0]["decision"]["category"] == "duplicate"


def test_blocked_merge_links_to_the_conflicting_drafts(tmp_path):
    from test_capture import form
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "cat\ndog\nowl")
    registry.process_pending(database)
    rows = {row["raw_form"]: row for row in registry.inbox(database)}
    source, target = rows["cat"]["term_id"], rows["dog"]["term_id"]
    registry.add_purpose(database, source, "unrelated sense", "Separate meaning")
    items = {(item["term_id"], item["purpose"]): item for item in drafts.list_drafts(database)}
    web = create_app(database).test_client()

    def preview():
        return web.post(f"/terms/{source}/merge-preview", base_url=BASE,
                        data={**form(web), "target_id": target}).get_data(as_text=True)
    page = preview()
    assert "Reject one draft" in page and "Merge identities" not in page
    for term in (source, target):
        assert f'href="/drafts/{items[term, ""]["id"]}"' in page
    assert f'href="/drafts/{items[source, "unrelated sense"]["id"]}"' not in page
    draft = items[source, ""]
    drafts.reject(database, draft["id"], draft["revision"])
    assert "Merge identities" in preview()
