"""Finding words, seeing where they stand, and adding deleted ones again."""

import re

import pytest

from test_capture import BASE, form
from test_cards import pilot
from test_home import JSON, cards, confirm, existing_deck, html, paste, write
from test_profiles import anki, client, database, open_app, ready  # noqa: F401
from vocab import library, overview, registry, storage, sync
from vocab.web import create_app


@pytest.fixture
def empty(tmp_path):
    """A registry without Anki."""
    path = tmp_path / "empty.sqlite3"
    storage.initialize(path)
    return path


def found(database, query="", **options):  # noqa: F811
    return [word["display"] for word in library.search(database, query, **options)["words"]]


def term_of(database, word):  # noqa: F811
    with storage.connection(database) as db:
        return db.execute("SELECT id FROM term WHERE display=?", (word,)).fetchone()[0]


def post(web, path, **data):
    return web.post(path, base_url=BASE, headers=JSON, data={"csrf": form(web)["csrf"], **data})


def added(database, anki, *words):  # noqa: F811
    web, sender = open_app(database, anki)
    picks = ready(database, *words)
    confirm(web, picks, **existing_deck(database))
    sender.thread.join()
    assert sender.status()["added_words"] == list(words)
    return web, sender


def delete(database, anki, word):  # noqa: F811
    fake = anki.active
    note = next(key for key, item in fake.notes.items() if item["fields"]["Expression"] == word)
    for card in fake.notes[note]["cardIds"]:
        del fake.cards[card]
    removed = fake.notes.pop(note)
    sync.refresh(database, client(anki))
    return note, removed


def test_search_ignores_capitals_accents_and_word_order(empty):
    paste(empty, "Café\nlamp\nlamplight\noil lamp\nclamp\nharvest\nit’s raining")
    write(empty, "harvest", "the time when a LAMP is not needed")
    assert found(empty, "LAMP") == ["lamp", "lamplight", "oil lamp", "clamp", "harvest"]
    assert found(empty, "cafe") == found(empty, "CAFÉ") == ["Café"]
    assert found(empty, "lamp oil") == ["oil lamp"]
    assert found(empty, "it's") == ["it’s raining"]
    assert found(empty, "needed time") == ["harvest"]
    assert found(empty, "%") == found(empty, "sentence") == found(empty, "answer") == []


def test_merged_spelling_finds_the_word_it_belongs_to(empty):
    paste(empty, "colour\ncolor")
    source, target = term_of(empty, "colour"), term_of(empty, "color")
    with storage.connection(empty) as db:
        fingerprint = registry.merge_preview(db, source, target)["fingerprint"]
    registry.merge_terms(empty, source, target, fingerprint, "Same word")
    assert found(empty, "colour") == ["color"] == found(empty)


def test_pages_sizes_and_order(empty):
    paste(empty, "\n".join(f"item{number:03}" for number in range(60)))
    first, last = library.search(empty, size=25, sort="az"), library.search(empty, size=25, sort="az", page=99)
    assert (first["total"], first["pages"], last["page"]) == (60, 3, 2)
    assert first["words"][0]["display"] == "item000" and len(last["words"]) == 10
    everything = [name for page in range(3) for name in found(empty, size=25, page=page)]
    assert len(set(everything)) == 60 and everything[0] == "item059"
    assert found(empty, sort="oldest")[0] == "item000"
    for wrong in ({"state": "x"}, {"sort": "x"}, {"missing": "x"}, {"days": "x"}):
        with pytest.raises(ValueError):
            library.search(empty, **wrong)


def test_filters_follow_the_card(empty):
    paste(empty, "lantern\norchard\nharvest")
    write(empty, "lantern", "a lamp")
    assert set(found(empty, missing="answer")) == {"orchard", "harvest"}
    assert set(found(empty, state="attention")) == {"orchard", "harvest"}
    failed = cards(empty)["lantern"]["id"]
    assert "lantern" in found(empty, state="attention", problems={failed: "No picture."})
    assert library.search(empty, problems={failed: "No picture."}, query="lantern")["words"][0]["status"] == "No picture."
    assert set(found(empty, days="1")) == {"lantern", "orchard", "harvest"}
    with storage.connection(empty) as db:
        db.execute("UPDATE occurrence SET encountered_at='2020-01-01T00:00:00+00:00' WHERE term_id=?",
                   (term_of(empty, "harvest"),))
    assert "harvest" not in found(empty, days="365")


def test_deck_filter_includes_subdecks_and_counts_match(database, anki):  # noqa: F811
    result = library.search(database, size=200)
    for state in library.STATES:
        assert result["counts"][state] == len(found(database, state=state, size=200)), state
    decks = {name for word in result["words"] for name in word["decks"]}
    parent = next(name.split("::")[0] for name in decks if "::" in name)
    inside = {word["display"] for word in result["words"] if any(
        name == parent or name.startswith(parent + "::") for name in word["decks"])}
    assert inside and set(found(database, deck=parent, size=200)) == inside
    assert found(database, deck=parent[:-1]) == []


def test_page_keeps_its_look_but_not_the_filters(empty):
    paste(empty, "\n".join(f"item{number:03}" for number in range(60)))
    web = create_app(empty).test_client()
    page = html(web, "/registry?size=25&view=cards&sort=az&q=item")
    assert "1–25 of 60 words" in page and 'words cards"' in page
    assert re.search(r'rel="next" href="/registry\?q=item&amp;page=1"', page)
    again = html(web, "/registry")
    assert "1–25 of 60 words" in again and 'words cards"' in again
    assert web.get("/registry?state=nonsense", base_url=BASE).status_code == 400
    assert web.get("/registry?size=7&page=-3&sort=x", base_url=BASE).status_code == 200
    assert web.get("/library/999999", base_url=BASE).status_code == 404


def test_one_deleted_card_does_not_delete_the_word(database, anki):  # noqa: F811
    added(database, anki, "lantern")
    fake = anki.active
    note = next(item for item in fake.notes.values() if item["fields"]["Expression"] == "lantern")
    fake.cards["777"] = {**fake.cards[note["cardIds"][0]], "id": "777"}
    note["cardIds"].append("777")
    sync.refresh(database, client(anki))
    del fake.cards["777"]
    note["cardIds"].remove("777")
    sync.refresh(database, client(anki))
    assert "lantern" in found(database, state="current") and "lantern" not in found(database, state="former")
    with pytest.raises(ValueError, match="did not show"):
        registry.add_again(database, term_of(database, "lantern"))


def test_deleted_word_comes_back_with_its_content_as_often_as_wanted(database, anki):  # noqa: F811
    web, sender = added(database, anki, "lantern")
    term = term_of(database, "lantern")
    meaning = library.one(database, term)["fields"]["answer"]
    for round_number in range(2):
        delete(database, anki, "lantern")
        assert found(database, state="former") == ["lantern"]
        paste(database, "lantern")
        assert "was in Anki before, not there now" in html(web) and "Add it again" in html(web)
        assert post(web, "/library/add-again", term=term).get_json()["added"] == 1
        assert post(web, "/library/add-again", term=term).status_code == 200  # A second click makes no second card.
        card, = [card for card in overview.open_drafts(database) if card["term_id"] == term]
        assert card["fields"]["answer"] == meaning and card["kind"] == "ready"
        confirm(web, [f"{card['id']}:{card['revision']}"], **existing_deck(database))
        sender.thread.join()
        assert sender.status()["added_words"] == ["lantern"]
        assert "lantern" in found(database, state="current")
    notes = [item for item in anki.active.notes.values() if item["fields"]["Expression"] == "lantern"]
    with storage.connection(database) as db:
        assert len(notes) == 1 and len(sync.receipts(db, term)) == 3


def test_restored_note_blocks_the_second_card(database, anki):  # noqa: F811
    added(database, anki, "lantern")
    note, removed = delete(database, anki, "lantern")
    term = term_of(database, "lantern")
    draft = registry.add_again(database, term)
    fake = anki.active
    fake.notes[note] = removed
    template = next(iter(fake.cards.values()))
    for card in removed["cardIds"]:
        fake.cards[card] = {**template, "id": card, "noteId": note}
    sync.refresh(database, client(anki))
    card = library.one(database, term)["card"]
    assert card["id"] == draft
    with storage.connection(database) as db:
        assert overview.card_state(db, card) == (
            "blocked", "This word is back in Anki. Remove this card, or it would be there twice.")


def test_removed_card_of_a_returned_word_can_be_restored(database, anki):  # noqa: F811
    web, _ = added(database, anki, "lantern")
    delete(database, anki, "lantern")
    term = term_of(database, "lantern")
    registry.add_again(database, term)
    card = library.one(database, term)["card"]
    revision = post(web, f"/cards/{card['id']}/remove", revision=card["revision"]).get_json()["revision"]
    assert post(web, f"/cards/{card['id']}/restore", revision=revision).status_code == 200


def test_selected_words_go_through_the_usual_confirmation(database, anki):  # noqa: F811
    web, sender = open_app(database, anki)
    ready(database, "lantern", "orchard", "velvet")
    terms = [term_of(database, word) for word in ("lantern", "orchard")]
    page = web.post("/send/review", base_url=BASE, data={**form(web), "scope": "words", "term": terms})
    text = page.get_data(as_text=True)
    assert page.status_code == 200 and "lantern" in text and "orchard" in text and "velvet" not in text
    assert not sender.status()
    assert web.post("/send/review", base_url=BASE, data={**form(web), "scope": "words"}).status_code == 409


def test_new_recording_and_retry_from_the_library(empty):
    paste(empty, "lantern")
    worker = pilot(empty)
    worker.cycle()
    web = create_app(empty, autopilot=worker, audio_runner=worker.audio_runner).test_client()
    card = cards(empty)["lantern"]
    refused = post(web, f"/cards/{card['id']}/again", part="audio")
    assert refused.status_code == 409 and "already up to date" in refused.get_json()["error"]
    before = {asset["slot"]: asset["digest"] for asset in card["assets"]}
    worker.audio_runner.provider.recipe = lambda row, spoken, rate, make=worker.audio_runner.provider.recipe: {
        **make(row, spoken, rate), "model_revision": "2"}
    worker.cycle()
    unchanged = cards(empty)["lantern"]
    assert {asset["slot"]: asset["digest"] for asset in unchanged["assets"]} == before
    assert all(asset["recipe"]["model_revision"] == "1" for asset in unchanged["assets"] if asset["slot"].startswith("audio"))
    assert post(web, f"/cards/{card['id']}/again", part="audio").status_code == 200
    worker.signal.clear()
    worker.cycle()
    after = cards(empty)["lantern"]
    assert all(asset["recipe"]["model_revision"] == "2" for asset in after["assets"] if asset["slot"].startswith("audio"))
    assert post(web, "/library/retry", term=term_of(empty, "lantern")).get_json() == {"started": 1}


def test_media_may_be_cached_and_pages_may_not(empty):
    paste(empty, "lantern")
    worker = pilot(empty)
    worker.cycle()
    web = create_app(empty).test_client()
    digest = cards(empty)["lantern"]["assets"][0]["digest"]
    assert "immutable" in web.get(f"/media/{digest}", base_url=BASE).headers["Cache-Control"]
    for path in ("/registry", "/media/" + "0" * 64):
        assert web.get(path, base_url=BASE).headers["Cache-Control"] == "no-store"
