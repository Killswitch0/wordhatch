"""A new picture waits beside the current one until the learner chooses."""

import io
import json

import pytest

from test_capture import BASE, form
from test_cards import pilot
from test_describer import CLI, desk  # noqa: F401
from test_home import JSON, cards, database, html, paste  # noqa: F401
from test_images import fixture_png
from vocab import drafts, media, storage
from vocab.web import create_app


def post(desk, card, action="", **data):  # noqa: F811
    return desk.web.post(f"/cards/{card['id']}/picture{action}", base_url=BASE, headers=JSON,
                         data={**form(desk.web), "revision": card["revision"], **data})


def card(desk, word="harmonica"):  # noqa: F811
    with storage.connection(desk.database) as db:
        return drafts.get(db, db.execute("SELECT d.id FROM draft d JOIN term t ON t.id=d.term_id WHERE t.key=?", (word,)).fetchone()[0])


def image(item):
    return next(asset for asset in item["assets"] if asset["slot"] == "image")


def trial(item):
    return item["field_meta"]["image"].get("trial")


@pytest.fixture
def ready(desk):  # noqa: F811
    """One approved card with a picture that was drawn from Claude's description."""
    desk.paste("harmonica")
    number, asked = desk.next()
    desk.reply(number, json.dumps([{"id": asked[0]["id"], "word": "harmonica", "meaning": "A small instrument.",
                                    "example": "He plays it.", "image_prompt": "a harmonica"}]))
    desk.draw()
    now = card(desk)
    assert drafts.approve(desk.database, [(now["id"], now["revision"])])[0][1] == "Approved"
    return desk


def export(desk):  # noqa: F811
    with storage.connection(desk.database) as db:
        db.execute("UPDATE draft SET state='exported',approved_revision=NULL")


def test_same_description_gives_a_second_picture_and_changes_nothing_else(ready):
    before = card(ready)
    assert post(ready, before, "/new").get_json() == {"revision": before["revision"]}
    ready.draw()
    waiting = card(ready)
    assert trial(waiting)["digest"] and len(ready.pictures.asked) == 2
    assert ready.pictures.asked[0]["prompt"] == ready.pictures.asked[1]["prompt"]
    assert ready.pictures.asked[0]["seed"] != ready.pictures.asked[1]["seed"]
    assert (waiting["state"], waiting["revision"], waiting["assets"]) == ("approved", before["revision"], before["assets"])
    page = html(ready.web)
    assert 'data-trial="ready"' in page and f'data-new="{trial(waiting)["digest"]}"' in page
    ready.draw()
    assert len(ready.pictures.asked) == 2  # A restart or another round does not draw it again.


@pytest.mark.parametrize("action", ["use", "drop"])
def test_the_learner_keeps_either_picture_with_its_description(ready, action):
    before = card(ready)
    post(ready, before, prompt="a silver harmonica")
    ready.draw()
    assert "a silver harmonica" in ready.pictures.asked[-1]["prompt"]
    assert card(ready)["field_meta"]["image"]["prompt"] == "a harmonica"
    new = trial(card(ready))
    assert post(ready, before, "/" + action).status_code == 200
    after = card(ready)
    assert not trial(after) and after["fields"] == before["fields"]
    if action == "drop":
        assert (after["assets"], after["state"], after["field_meta"]) == (before["assets"], "approved", before["field_meta"])
        return
    assert image(after)["recipe_key"] == new["recipe_key"] and after["state"] == "draft"
    assert (after["field_meta"]["image"]["prompt"], after["field_meta"]["image"]["prompt_source"]) == ("a silver harmonica", "manual")
    assert [asset for asset in after["assets"] if asset["slot"] != "image"] == [
        asset for asset in before["assets"] if asset["slot"] != "image"]
    post(ready, after, prompt="")  # The imported description is still there.
    assert trial(card(ready))["prompt"] == "a harmonica"


def test_a_better_description_waits_beside_the_picture_too(ready):
    before = card(ready)
    assert post(ready, before, "/improve", problem="It  is a box.").status_code == 200
    ready.draw()
    assert card(ready)["assets"] == before["assets"] and card(ready)["state"] == "approved"
    response = ready.web.post("/describe/next", base_url=BASE, headers=CLI)
    text = response.get_data(as_text=True)
    asked = json.loads(text.splitlines()[-1])
    assert (asked["rejected_image_prompt"], asked["problem"]) == ("a harmonica", "It is a box.")
    assert "With a `rejected_image_prompt`" in text
    ready.reply(response.headers["X-Vocabulary-Request"], json.dumps([{
        "id": before["id"], "word": "harmonica", "meaning": "Something else.", "example": "New.", "image_prompt": "a flat metal harmonica"}]))
    ready.draw()
    after = card(ready)
    assert after["fields"] == before["fields"] and after["assets"] == before["assets"] and after["state"] == "approved"
    assert trial(after)["prompt"] == "a flat metal harmonica" and trial(after)["digest"] and "describe" not in after["field_meta"]
    post(ready, after, "/use")
    assert card(ready)["field_meta"]["image"]["imported_prompt"] == "a flat metal harmonica"


def test_an_answer_after_cancel_changes_nothing(ready):
    before = card(ready)
    post(ready, before, "/improve")
    number, asked = ready.next()
    post(ready, before, "/drop")
    ready.reply(number, json.dumps([{**asked[0], "image_prompt": "too late"}]))
    ready.draw()
    assert card(ready) == before and ready.next() is None


def test_a_failed_request_does_not_hold_back_a_finished_card(ready):
    post(ready, card(ready), "/improve")
    for _ in range(3):
        number, _ = ready.next()
        ready.reply(number, "Sorry, no JSON.")
    ready.draw()
    assert ready.next() is None and card(ready)["id"] in {draft_id for draft_id, _ in ready.pilot.ready()}


def test_a_card_in_anki_gets_a_picture_to_save_and_stays_as_it_is(ready):
    export(ready)
    before = card(ready)
    assert post(ready, before, "/new").status_code == 200
    ready.draw()
    waiting = card(ready)
    assert trial(waiting)["digest"] and waiting["assets"] == before["assets"] and waiting["state"] == "exported"
    refused = post(ready, waiting, "/use")
    assert refused.status_code == 409 and "in Anki" in refused.get_json()["error"]
    post(ready, waiting, "/improve")
    number, asked = ready.next()
    ready.reply(number, json.dumps([{**asked[0], "image_prompt": "a clearer harmonica"}]))
    ready.draw()
    after = card(ready)
    assert trial(after)["prompt"] == "a clearer harmonica" and trial(after)["digest"]
    assert (after["fields"], after["assets"], after["state"]) == (before["fields"], before["assets"], "exported")
    assert after["field_meta"]["image"]["prompt"] == "a harmonica"


def test_a_stopped_engine_is_shown_and_an_own_picture_ends_the_choice(ready):
    before = card(ready)
    post(ready, before, "/new")
    ready.pictures.running = False
    ready.draw()
    assert "not running" in trial(card(ready))["error"] and 'data-trial="failed"' in html(ready.web)
    assert post(ready, before, "/new").status_code == 409
    ready.pictures.running = True
    post(ready, before, "/new")
    ready.draw()
    assert trial(card(ready))["digest"]
    ready.web.post(f"/drafts/{before['id']}/image", base_url=BASE, headers=JSON, data={
        **form(ready.web), "revision": before["revision"], "action": "attach", "image": (io.BytesIO(fixture_png()), "own.png")})
    assert not trial(card(ready)) and image(card(ready))["provenance"] == {"source": "manual"}


def test_a_waiting_picture_is_not_cleaned_up(database):  # noqa: F811
    paste(database, "lantern")
    worker = pilot(database)
    worker.cycle()
    lantern = cards(database)["lantern"]
    digest = media.store_image(database, fixture_png())
    with storage.connection(database) as db:
        db.execute("DELETE FROM draft_asset WHERE slot='image'")
        db.execute("UPDATE asset SET created_at='2020-01-01T00:00:00+00:00'")
        assert digest in {asset["digest"] for asset in media.unused_assets(db, include_cache=True)}
        drafts.set_trial(db, lantern["id"], {**drafts.new_trial("x"), "digest": digest})
        assert digest not in {asset["digest"] for asset in media.unused_assets(db, include_cache=True)}


def test_library_offers_a_file_for_a_card_that_was_sent(ready):
    export(ready)
    post(ready, card(ready), "/new")
    ready.draw()
    page = ready.web.get(f"/library/{card(ready)['term_id']}", base_url=BASE).get_data(as_text=True)
    assert "Save the new picture" in page and "Accept &amp; Save" not in page  # Anki is not connected here.


def test_library_offers_the_same_choice(ready):
    before = card(ready)
    post(ready, before, "/new")
    ready.draw()
    page = ready.web.get(f"/library/{before['term_id']}", base_url=BASE).get_data(as_text=True)
    assert "New picture. The text and audio stay the same." in page and "New picture and example" in page
    assert "Accept &amp; Save" in page and "Keep the old card" in page
    assert create_app(ready.database).test_client().get(f"/library/{before['term_id']}", base_url=BASE).status_code == 200
