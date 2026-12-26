"""Finished decks sent again to another Anki profile: nothing is made anew, and nothing is there twice."""

import json
import re

import pytest

from anki_fixture import PROFILE
from test_capture import BASE, form
from test_cards import Pictures, pilot
from test_home import Model, cards, confirm, html, paste
from test_profiles import (REAL, anki, assert_untouched, client, database, frozen, open_app, ready,  # noqa: F401
                           switch)
from vocab import drafts, overview, registry, reuse, storage

DECK = "Harbor words"


def export(database, anki, *words, name=DECK):  # noqa: F811
    web, sender = open_app(database, anki)
    _, response = confirm(web, ready(database, *words), deck_name=name)
    assert response.status_code == 303
    sender.thread.join(5)
    assert sender.status()["added"] == len(words), sender.status()


def offered(database, name=DECK):  # noqa: F811
    deck = next(deck for deck in reuse.decks(database) if deck["name"] == name)
    with storage.connection(database) as db:
        return [drafts.get(db, draft_id)["fields"]["term"] for draft_id in deck["missing"]]


def review(web, database, name=DECK):  # noqa: F811
    deck = next(deck for deck in reuse.decks(database) if deck["name"] == name)
    chosen = {"scope": "deck", "source": deck["source"], "deck": name}
    return chosen, web.post("/send/review", base_url=BASE, data={**form(web), **chosen})


def again(web, database, name=DECK, before=lambda: None, **choice):  # noqa: F811
    chosen, page = review(web, database, name)
    page = page.get_data(as_text=True)
    plan = re.search(r'name="plan" value="([0-9a-f]{64})"', page)[1]
    suggested = re.search(r'name="deck_name"[^>]*value="([^"]*)"', page)[1]
    before()
    return page, web.post("/send", base_url=BASE, data={
        **form(web), **chosen, "plan": plan, "destination": "new", "deck_name": suggested, **choice})


def rows(database):  # noqa: F811
    with storage.connection(database) as db:
        return [dict(row) for row in db.execute("SELECT * FROM draft ORDER BY id")]


def test_a_finished_deck_goes_to_another_profile_as_it_is(database, anki):  # noqa: F811
    model, pictures = Model(), Pictures()
    worker = pilot(database, model, pictures)
    web, sender = open_app(database, anki)
    text = [{"word": word, "meaning": f"meaning of {word}", "example": f"The {word}.", "image_prompt": f"a {word}"}
            for word in ("lantern", "orchard")]
    web.post("/captures", base_url=BASE, data={**form(web), "text": json.dumps(text)})
    registry.process_pending(database)
    worker.cycle()
    confirm(web, [f"{card['id']}:{card['revision']}" for card in cards(database).values()], deck_name=DECK)
    sender.thread.join(5)
    first, before, made = anki.profiles[PROFILE], rows(database), len(pictures.asked)
    assert first.creations == 2 and made == 2 and offered(database) == []
    untouched = frozen(first)

    switch(database, anki, REAL)
    existing = frozen(anki.active)
    assert web.post("/anki/profile", base_url=BASE, data=form(web)).get_json() == {"state": "connected", "open": REAL}
    page = html(web, "/decks")
    assert f"<strong>{REAL}</strong>" in page and DECK in page and f"sent to profile {PROFILE}" in page
    assert "Export 2 cards" in page
    page, response = again(web, database)
    for part in (f"<strong>{REAL}</strong> <small>open now", "Add 2 cards to Anki", f'value="{DECK}"', "lantern, orchard"):
        assert part in page
    assert response.status_code == 303
    sender.thread.join(5)
    status = sender.status()
    assert status["added_words"] == ["lantern", "orchard"] and not status["problems"] and not status["error"]
    assert status["destination"]["profile"] == REAL and status["destination"]["name"] == DECK
    worker.cycle()
    assert len(pictures.asked) == made and not model.asked  # Nothing was generated.

    second = anki.profiles[REAL]
    assert_untouched(second, existing)
    assert frozen(first) == untouched
    new = [note for key, note in second.notes.items() if key not in existing[2]]
    old = [note for note in first.notes.values() if any(tag.startswith("vocabop") for tag in note["tags"])]
    assert len(new) == 2 and set(second.media) - set(existing[4])

    def content(note):
        return {name: value for name, value in note["fields"].items() if "vocab" not in value}
    assert sorted(map(str, map(content, new))) == sorted(map(str, map(content, old)))
    assert rows(database)[:2] == before  # The old cards and what they say about the first profile stay.

    assert offered(database) == [] and "Export 2 cards" not in html(web, "/decks")
    assert review(web, database)[1].status_code == 409
    switch(database, anki, PROFILE)
    assert all(not deck["missing"] for deck in reuse.decks(database)) and not cards(database)


def test_looking_and_cancelling_changes_nothing(database, anki):  # noqa: F811
    export(database, anki, "lantern")
    switch(database, anki, REAL)
    before = rows(database)
    web, _ = open_app(database, anki)
    html(web, "/decks")
    assert review(web, database)[1].status_code == 200
    page, response = again(web, database, deck_name="My words")
    assert response.status_code == 409 and "already has a deck with this name" in response.get_data(as_text=True)
    assert rows(database) == before and anki.active.creations == 0


def test_words_of_the_open_profile_are_left_out(database, anki):  # noqa: F811
    export(database, anki, "harbor", "lantern", "orchard")
    switch(database, anki, REAL)  # It has its own “harbor”.
    paste(database, "orchard")
    assert offered(database) == ["lantern"]
    web, sender = open_app(database, anki)
    page, _ = again(web, database)
    assert re.search(r"Duplicates left out</dt><dd><strong>2</strong>", page) and "Add 1 card to Anki" in page
    sender.thread.join(5)
    assert sender.status()["added_words"] == ["lantern"] and "orchard" in cards(database)


def test_both_meanings_go_once_and_never_beside_a_foreign_note(database, anki):  # noqa: F811
    def second_meaning(word):
        with storage.connection(database) as db:
            term = db.execute("SELECT id FROM term WHERE key=?", (word,)).fetchone()[0]
        draft_id = registry.add_purpose(database, term, "nautical", "Another meaning.")
        with storage.connection(database) as db:
            card = drafts.get(db, draft_id)
        return f"{draft_id}:{overview.save_card(database, draft_id, card['revision'], dict(card['fields'], answer='at sea'))[0]}"
    export(database, anki, "lantern", "harbor")
    web, sender = open_app(database, anki)
    selected = [second_meaning("lantern"), second_meaning("harbor")]
    with storage.connection(database) as db:
        reading = next(deck["id"] for deck in drafts.catalog(db)["decks"] if deck["name"] == DECK)
    confirm(web, selected, destination="existing", deck_id=reading, confirm_existing="yes")
    sender.thread.join(5)
    assert sender.status()["added"] == 2, sender.status()
    switch(database, anki, REAL)
    assert offered(database) == ["lantern", "lantern"]
    again(web, database)
    sender.thread.join(5)
    assert sender.status()["added"] == 2, sender.status()["problems"]
    assert offered(database) == [] and anki.active.creations == 2


def test_a_card_that_was_added_again_is_a_plain_card_elsewhere(database, anki):  # noqa: F811
    export(database, anki, "lantern")
    fake = anki.active
    note = next(key for key, note in fake.notes.items() if "lantern" in str(note["fields"]))
    del fake.notes[note]
    fake.cards = {key: card for key, card in fake.cards.items() if card["noteId"] != note}
    worker = pilot(database, reader=client(anki))
    worker.wake(refresh=True)
    worker.cycle()
    with storage.connection(database) as db:
        term = db.execute("SELECT id FROM term WHERE key='lantern'").fetchone()[0]
    registry.add_again(database, term)
    card = cards(database)["lantern"]
    web, sender = open_app(database, anki)
    confirm(web, [f"{card['id']}:{card['revision']}"], deck_name="Second try")
    sender.thread.join(5)
    assert sender.status()["added"] == 1, sender.status()
    switch(database, anki, REAL)
    assert offered(database) == offered(database, "Second try") == ["lantern"]
    again(web, database, "Second try")
    sender.thread.join(5)
    assert sender.status()["added"] == 1 and offered(database) == offered(database, "Second try") == []


def test_related_words_that_were_accepted_before_do_not_ask_again(database, anki):  # noqa: F811
    export(database, anki, "walk")
    paste(database, "walked")
    registry.resolve_occurrence(database, registry.inbox(database)[0]["id"], "keep", "")
    assert "walked" in cards(database)
    switch(database, anki, REAL)
    web, sender = open_app(database, anki)
    page, _ = again(web, database)
    sender.thread.join(5)
    assert sender.status()["added_words"] == ["walk"], (page, sender.status())


def test_a_foreign_form_of_a_word_still_asks(database, anki):  # noqa: F811
    export(database, anki, "harbors", "lantern")
    switch(database, anki, REAL)
    web, sender = open_app(database, anki)
    page, _ = again(web, database)
    assert "<strong>harbors</strong> (Looks like a word you already have.)" in page
    sender.thread.join(5)
    assert sender.status()["added_words"] == ["lantern"]


@pytest.mark.parametrize("what", ["closed", "switched"])
def test_what_did_not_arrive_is_offered_again_and_leaves_no_copies(database, anki, what):  # noqa: F811
    export(database, anki, "lantern", "orchard")
    switch(database, anki, REAL)
    web, sender = open_app(database, anki)
    first = anki.profiles[PROFILE].creations

    def trouble(method):
        if method == "decks.create":
            anki.before = None
            if what == "closed":
                anki.closed = True
            else:
                anki.switch(PROFILE)
    anki.before = trouble
    assert again(web, database)[1].status_code == 303
    sender.thread.join(5)
    assert sender.status()["error"] and not sender.status()["added"]
    assert anki.profiles[PROFILE].creations == first and anki.profiles[REAL].creations == 0
    assert not cards(database)
    anki.closed = False
    anki.switch(REAL)
    assert offered(database) == ["lantern", "orchard"]


def test_another_profile_between_the_page_and_the_button_sends_nothing(database, anki):  # noqa: F811
    export(database, anki, "lantern")
    switch(database, anki, REAL)
    web, sender = open_app(database, anki)
    before = rows(database)
    _, response = again(web, database, before=lambda: anki.switch(PROFILE))
    assert response.status_code == 409 and sender.thread is None
    assert len(rows(database)) == len(before) and anki.profiles[REAL].creations == 0


def test_an_unknown_profile_shows_decks_without_a_button(database, anki):  # noqa: F811
    export(database, anki, "lantern")
    anki.profiles["Synthetic third"] = anki.profiles[REAL]
    anki.profiles[REAL].profile = "Synthetic third"
    anki.switch("Synthetic third")
    web, _ = open_app(database, anki)
    assert web.post("/anki/profile", base_url=BASE, data=form(web)).get_json()["state"] == "other"
    page = html(web, "/decks")
    assert DECK in page and "Set up Synthetic third" in page and "Export 1 card" not in page


def test_copies_are_not_prepared_and_a_restart_removes_them(database, anki):  # noqa: F811
    export(database, anki, "lantern")  # Without audio and picture.
    switch(database, anki, REAL)
    copies = reuse.copy(database, reuse.decks(database)[0]["missing"])
    model, pictures = Model(), Pictures()
    worker = pilot(database, model, pictures)
    worker.cycle()
    assert not model.asked and not pictures.asked and [(card["id"], card["revision"]) for card in cards(database).values()] == copies
    assert reuse.copy(database, [rows(database)[0]["id"]]) == []
    reuse.tidy(database)
    assert not cards(database) and offered(database) == ["lantern"]


def test_the_library_does_not_claim_a_word_of_another_profile(database, anki):  # noqa: F811
    export(database, anki, "lantern")
    web, _ = open_app(database, anki)
    switch(database, anki, REAL)
    assert "Added to another profile" in html(web, "/registry?q=lantern")
