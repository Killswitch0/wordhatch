"""Two disposable Anki profiles behind one endpoint, with the session rules of the real add-on."""

from copy import deepcopy
import json
import re

import pytest

from anki_fixture import PROFILE, one_by_one
from delivery_fixture import DeliveryFixture
from test_capture import BASE, form
from test_exports import DECKLESS, MAPPING, TARGET, approved, prepare_one
from test_home import cards, confirm, existing_deck, html, paste, write
from vocab import decks, drafts, exports, overview, profiles, registry, storage, sync
from vocab.anki import READ_METHODS, AnkiDeliveryClient, AnkiReadError
from vocab.autopilot import Autopilot, Sender
from vocab.web import create_app

REAL = "Synthetic main collection"


class TwoProfiles:
    """Closing a profile ends its session. A request that names an old session changes nothing."""

    def __init__(self):
        self.profiles = {PROFILE: DeliveryFixture(), REAL: DeliveryFixture()}
        real = self.profiles[REAL]
        real.profile = REAL
        real.decks[0]["name"] = "My words"  # The same deck ID as in the test profile.
        for card in real.cards.values():
            card["deck"]["name"] = card["deck"]["name"].replace("Reading", "My words", 1) \
                if card["deck"]["id"] == "1" else card["deck"]["name"]
        notes = list(real.notes.values())
        notes[0]["fields"]["Expression"], notes[1]["fields"]["Expression"] = "harbor", "meadow"
        self.sessions, self.closed, self.before = 0, False, None
        self.switch(PROFILE)

    @property
    def active(self):
        return self.profiles[self.name]

    def switch(self, name):
        self.name = name
        self.sessions += 1
        self.active.session = f"session-{self.sessions}"

    @one_by_one
    def exchange(self, payload):
        request = json.loads(payload)
        if self.before:
            self.before(request["method"])
        if self.closed:
            raise AnkiReadError("Anki connection failed.")
        session = request["params"].get("session")
        if session and session != self.active.session:
            return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"],
                                    "error": {"code": 1005, "message": "Collection session changed."}}).encode()
        return self.active.exchange(payload)


@pytest.fixture
def anki():
    return TwoProfiles()


@pytest.fixture
def database(tmp_path, anki):
    """Both profiles are set up once, like the learner does. The test profile is open."""
    path = tmp_path / "registry.sqlite3"
    storage.initialize(path)
    reader = client(anki)
    for name in (REAL, PROFILE):
        anki.switch(name)
        sync.bind(path, name, MAPPING)
        sync.refresh(path, reader)
        overview.set_destination(path, TARGET)
    return path


def client(anki):
    return AnkiDeliveryClient(anki.exchange, allow_writes=True, allow_media=True)


def open_app(database, anki):
    reader = client(anki)
    runner = exports.ExportRunner(database, reader)
    sender = Sender(database, reader, runner)
    return create_app(database, anki_reader=reader, export_runner=runner, sender=sender).test_client(), sender


def switch(database, anki, name):
    """What the page does a moment after the learner changes the profile in Anki."""
    anki.switch(name)
    pilot = Autopilot(database, client(anki))
    assert pilot.watch.check()
    pilot.cycle()
    return pilot


def ready(database, *words):
    paste(database, "\n".join(words))
    revisions = {word: write(database, word, f"meaning of {word}") for word in words}
    return [f"{cards(database)[word]['id']}:{revision}" for word, revision in revisions.items()]


def binding(database):
    with storage.connection(database) as db:
        return sync.get_binding(db)


def frozen(fake):
    return deepcopy((fake.decks, fake.types, fake.notes, fake.cards, fake.media))


def assert_untouched(fake, before):
    """Everything that existed is byte for byte the same. Only additions are allowed."""
    for old, new in zip(before[:2], (fake.decks, fake.types), strict=True):
        assert [item for item in new if item["id"] in {entry["id"] for entry in old}] == old
    for old, new in zip(before[2:], (fake.notes, fake.cards, fake.media), strict=True):
        assert {key: new.get(key) for key in old} == old


# Profiles

def test_switching_profiles_restores_each_setup_and_refreshes_decks(database, anki):
    test_source = binding(database)["source"]
    with storage.connection(database) as db:
        assert "Reading" in [deck["name"] for deck in drafts.target_choices(db)["decks"]]
    anki.switch(REAL)
    assert profiles.ProfileWatch(database, client(anki), Sender(database, None, None).anki_lock).check()
    assert binding(database)["profile"] == REAL and binding(database)["source"] != test_source
    with storage.connection(database) as db:
        assert drafts.target_choices(db)["decks"] == []  # Nothing from the other profile, and nothing old.
    Autopilot(database, client(anki)).cycle()
    with storage.connection(database) as db:
        names = [deck["name"] for deck in drafts.target_choices(db)["decks"]]
        assert "My words" in names and "Reading" not in names
        assert drafts.default_target(db) == DECKLESS
    switch(database, anki, PROFILE)
    assert binding(database)["source"] == test_source


def test_page_follows_the_open_profile_and_names_it(database, anki):
    web, _ = open_app(database, anki)
    assert web.post("/anki/profile", base_url=BASE, data=form(web)).json == {"state": "connected", "open": PROFILE}
    assert "Connected to Anki profile" in html(web) and PROFILE in html(web)
    anki.switch(REAL)
    assert web.post("/anki/profile", base_url=BASE, data=form(web)).json == {"state": "connected", "open": REAL}
    assert REAL in html(web)
    anki.closed = True
    assert web.post("/anki/profile", base_url=BASE, data=form(web)).json["state"] == "offline"
    assert "Anki is not answering" in html(web)


def test_unknown_profile_is_not_read_and_blocks_adding(database, anki):
    web, _ = open_app(database, anki)
    selected = ready(database, "lantern")
    stranger = anki.profiles["Stranger"] = DeliveryFixture()
    stranger.profile = "Stranger"
    anki.switch("Stranger")
    pilot = Autopilot(database, client(anki))
    pilot.force_refresh.set()
    pilot.cycle()
    assert set(stranger.requests) == {"profiles.getActive"}
    assert web.post("/anki/profile", base_url=BASE, data=form(web)).json["state"] == "other"
    page = html(web)
    assert "Set up Stranger" in page and re.search(r'id="send-button"[^>]* disabled', page)
    assert "Use this profile" in html(web, "/anki")
    refused = web.post("/send/review", base_url=BASE, data={**form(web), "selected": selected})
    assert refused.status_code == 409 and "another profile open" in refused.get_data(as_text=True)
    assert binding(database)["profile"] == PROFILE and stranger.creations == 0


def test_setting_up_another_profile_needs_no_extra_option(database, anki):
    web, _ = open_app(database, anki)
    stranger = anki.profiles["Stranger"] = DeliveryFixture()
    stranger.profile = "Stranger"
    anki.switch("Stranger")
    data = {**form(web), "profile": "Stranger"}
    assert "Setting up the Anki profile" in web.post("/anki/preview", base_url=BASE, data=data).get_data(as_text=True)
    assert web.post("/anki/mapping", base_url=BASE, data={
        **data, "field_11": "Expression", "language_11": "en", "mode_11": "text", "field_12": "__exclude__",
        "note_type_id": "11", "answer_11": "Gloss"}).status_code == 303
    assert binding(database)["profile"] == "Stranger"
    with storage.connection(database) as db:
        assert set(sync.saved_profiles(db)) >= {PROFILE, REAL}
        assert "deck_id" not in drafts.default_target(db)


def test_duplicates_come_only_from_the_open_profile(database, anki):
    paste(database, "take off\nharbor")
    assert set(cards(database)) == {"harbor"}  # “take off” is in the test profile only.
    switch(database, anki, REAL)
    assert cards(database)["harbor"]["kind"] == "known"
    paste(database, "take off\nmeadow")
    assert "take off" in cards(database) and "meadow" not in cards(database)


def test_word_added_to_the_test_profile_is_still_new_in_the_real_one(database, anki):
    web, sender = open_app(database, anki)
    _, response = confirm(web, ready(database, "lantern"))
    assert response.status_code == 303
    sender.thread.join(5)
    assert sender.status()["added"] == 1
    paste(database, "lantern")
    assert "lantern" not in cards(database)
    switch(database, anki, REAL)
    paste(database, "lantern")
    assert cards(database)["lantern"]["kind"] == "meaning"
    confirm(web, [f"{cards(database)['lantern']['id']}:{write(database, 'lantern', 'a light')}"])
    sender.thread.join(5)
    assert anki.profiles[REAL].creations == anki.profiles[PROFILE].creations == 1


def test_skipped_word_stays_a_question_in_every_profile(database, anki):
    paste(database, "take off")
    identifier = registry.inbox(database)[0]["id"]
    registry.resolve_occurrence(database, identifier, "skip", "")
    switch(database, anki, REAL)
    paste(database, "take off")
    assert registry.inbox(database)[0]["decision"]["category"] == "review"


def test_card_targets_never_cross_profiles(database, anki):
    draft_id, revision = approved(database, "lantern")
    prepared = prepare_one(database, client(anki), (draft_id, revision))
    switch(database, anki, REAL)
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        assert draft["target"] == {} and draft["state"] == "draft"
        assert exports.delivery_row(db, prepared)["state"] == "cancelled"


def test_uncertain_card_does_not_trap_the_learner_in_one_profile(database, anki):
    reader = client(anki)
    identifier = prepare_one(database, reader, approved(database, "lantern"))
    fake = anki.active
    fake.fail_on, fake.failure = 1, "after"
    assert exports.send(database, reader, identifier) == "uncertain"
    switch(database, anki, REAL)
    assert exports.reconcile(database, reader, identifier) == "uncertain"
    page = html(open_app(database, anki)[0], "/exports?state=recovery")
    assert "Open that profile in Anki" in page and PROFILE in page
    switch(database, anki, PROFILE)
    assert exports.reconcile(database, reader, identifier) == "confirmed"
    assert fake.creations == 1 and anki.profiles[REAL].creations == 0


def test_profile_does_not_change_while_an_export_is_sending(database, anki):
    identifier = prepare_one(database, client(anki), approved(database, "lantern"))
    with storage.connection(database) as db:
        db.execute("UPDATE delivery SET state='sending' WHERE id=?", (identifier,))
    with pytest.raises(ValueError, match="current export finishes"):
        sync.activate(database, REAL)
    assert binding(database)["profile"] == PROFILE


# Destination

def test_new_deck_is_the_default_and_nothing_existing_changes(database, anki):
    switch(database, anki, REAL)
    fake, web = anki.active, None
    before = frozen(fake)
    web, sender = open_app(database, anki)
    paste(database, "meadow")
    page, response = confirm(web, ready(database, "lantern", "orchard"))
    for text in (REAL, "Add 2 cards to Anki", "Reading pair", "template Card 1", "New vocabulary"):
        assert text in page
    assert re.search(r'value="new" checked', page) and '<option value="">Choose a deck' in page
    assert not re.search(r"<option[^>]* selected", page)
    assert response.status_code == 303
    sender.thread.join(5)
    status = sender.status()
    assert status["added_words"] == ["lantern", "orchard"] and not status["problems"] and not status["error"]
    assert_untouched(fake, before)
    created = [deck for deck in fake.decks if deck["name"] == status["destination"]["name"]]
    assert len(created) == 1 and fake.deck_creations == 1
    added = [card for key, card in fake.cards.items() if key not in before[3]]
    assert len(added) == 2 and {card["deck"]["id"] for card in added} == {created[0]["id"]}
    assert status["destination"]["name"] in html(web)
    assert anki.profiles[PROFILE].creations == 0


def test_duplicates_left_out_are_counted_from_the_same_paste(database, anki):
    web, _ = open_app(database, anki)
    paste(database, "take off\nlantern\norchard")
    page, _ = confirm(web, [f"{cards(database)['lantern']['id']}:{write(database, 'lantern', 'a light')}"],
                      destination="")
    assert re.search(r"Duplicates left out</dt><dd><strong>1</strong>", page)


@pytest.mark.parametrize("name", ["Reading", "reading", " Reading ", "Temporary review"])
def test_existing_name_is_refused_and_suggestion_avoids_it(database, anki, name):
    web, sender = open_app(database, anki)
    page, response = confirm(web, ready(database, "lantern"), deck_name=name)
    assert response.status_code == 409 and "already has a deck with this name" in response.get_data(as_text=True)
    assert sender.thread is None and anki.active.creations == anki.active.deck_creations == 0
    taken = ["New vocabulary", "new VOCABULARY (2)"]
    assert decks.suggest(taken, "New vocabulary") == "New vocabulary (3)"


@pytest.mark.parametrize("name", ["", "a:b", 'say "hi"', "::x", "x" * 256])
def test_unusable_deck_names_are_refused(database, anki, name):
    web, _ = open_app(database, anki)
    assert confirm(web, ready(database, "lantern"), deck_name=name)[1].status_code == 409
    assert anki.active.deck_creations == 0


def test_deck_that_appears_at_the_last_moment_is_not_reused(database, anki):
    """AnkiConnect returns an existing deck for a taken name, so the app checks that the deck is empty."""
    fake, reader = anki.active, client(anki)

    def appear(method):
        if method == "decks.create":
            anki.before = None
            fake.decks.append({"id": "77", "name": "Fresh", "kind": "normal", "presetId": "1"})
            next(iter(fake.cards.values()))["deck"] = {"id": "77", "name": "Fresh"}
    anki.before = appear
    selected = [tuple(map(int, item.split(":"))) for item in ready(database, "lantern")]
    sender = Sender(database, reader, exports.ExportRunner(database, reader))
    sender.start(selected, dict(existing_deck(database), kind="new", name="Fresh", deck_id=None))
    sender.thread.join(5)
    assert "already has a deck" in sender.status()["error"] and fake.creations == 0


def test_existing_deck_needs_its_own_confirmation(database, anki):
    web, sender = open_app(database, anki)
    selected = ready(database, "lantern")
    _, response = confirm(web, selected, destination="existing", deck_id="2")
    assert response.status_code == 409 and "Tick the box" in response.get_data(as_text=True)
    _, response = confirm(web, selected, destination="existing", deck_id="2", confirm_existing="yes")
    assert response.status_code == 303
    sender.thread.join(5)
    note = next(note for note in anki.active.notes.values() if note["fields"]["Expression"] == "lantern")
    assert anki.active.cards[note["cardIds"][0]]["deck"]["name"] == "Reading::Books"
    assert anki.active.deck_creations == 0


def test_limited_duplicate_check_also_covers_the_new_deck(database, anki):
    sync.bind(database, PROFILE, MAPPING, included_decks=["1"])
    sync.refresh(database, client(anki))
    web, sender = open_app(database, anki)
    page, _ = confirm(web, ready(database, "lantern"))
    assert "Reading::Books" not in page
    sender.thread.join(5)
    assert sender.status()["added"] == 1, sender.status()
    assert len(binding(database)["included_decks"]) == 2
    paste(database, "lantern")
    assert "lantern" not in cards(database)


def test_refused_export_leaves_no_empty_deck(database, anki):
    reader, fake = client(anki), anki.active
    selected = [tuple(map(int, item.split(":"))) for item in ready(database, "lantern")]
    next(iter(fake.notes.values()))["fields"]["Expression"] = "lantern"  # Added in Anki meanwhile.
    sender = Sender(database, reader, exports.ExportRunner(database, reader))
    sender.start(selected, dict(existing_deck(database), kind="new", name="Fresh", deck_id=None))
    sender.thread.join(5)
    assert "Already in Anki" in sender.status()["problems"][0]["reason"]
    assert fake.deck_creations == fake.creations == 0


# Changes between confirmation and writing

@pytest.mark.parametrize("change", ["profile", "deck", "note type", "card"])
def test_any_change_after_the_page_was_shown_asks_again(database, anki, change):
    web, sender = open_app(database, anki)
    selected = ready(database, "lantern")
    page = web.post("/send/review", base_url=BASE, data={**form(web), "selected": selected}).get_data(as_text=True)
    data = {**form(web), "selected": selected, "destination": "existing", "deck_id": "1", "confirm_existing": "yes",
            "plan": re.search(r'name="plan" value="(\w+)"', page)[1]}
    if change == "profile":
        anki.switch(REAL)
    elif change == "deck":
        anki.active.decks[1]["name"] = "Renamed"
        for card in anki.active.cards.values():
            if card["deck"]["id"] == "2":
                card["deck"]["name"] = "Renamed"
    elif change == "note type":
        anki.active.types[0]["templates"][0]["name"] = "Other card"
    else:
        write(database, "lantern", "another meaning")
    assert web.post("/send", base_url=BASE, data=data).status_code == 409
    assert sender.thread is None and all(fake.creations == 0 for fake in anki.profiles.values())


@pytest.mark.parametrize("method", ["decks.create", "notes.validateMany", "notes.createMany", "media.get", "media.store"])
def test_profile_switch_at_the_moment_of_writing_reaches_neither_profile(database, anki, method):
    """The switch lands after the app's own last check. The session of the request stops it."""
    from vocab import media
    from test_media import sample_wave
    selected = [tuple(map(int, item.split(":"))) for item in ready(database, "lantern")]
    draft_id, revision = selected[0]
    media.attach_audio(database, draft_id, revision, media.store_audio(database, sample_wave()), {"source": "manual"})
    selected = [(draft_id, cards(database)["lantern"]["revision"])]
    before = {name: frozen(fake) for name, fake in anki.profiles.items()}

    def change(asked):
        if asked == method:
            anki.before = None
            anki.switch(REAL)
    anki.before = change
    reader = client(anki)
    sender = Sender(database, reader, exports.ExportRunner(database, reader))
    sender.start(selected, dict(existing_deck(database), kind="new", name="Fresh", deck_id=None))
    sender.thread.join(5)
    status = sender.status()
    assert status["added"] == 0 and (status["error"] or status["problems"] or status["unsure_words"])
    assert frozen(anki.profiles[REAL]) == before[REAL]
    assert_untouched(anki.profiles[PROFILE], before[PROFILE])
    assert all(fake.creations == 0 for fake in anki.profiles.values())


def test_closed_anki_adds_nothing_and_keeps_the_cards(database, anki):
    web, _ = open_app(database, anki)
    selected = ready(database, "lantern")
    anki.closed = True
    response = web.post("/send/review", base_url=BASE, data={**form(web), "selected": selected})
    assert response.status_code == 409 and "did not answer" in response.get_data(as_text=True)
    assert "lantern" in cards(database)
    anki.closed = False
    assert confirm(web, selected)[1].status_code == 303


def test_interrupted_export_names_each_card_and_retry_adds_no_duplicate(database, anki):
    web, sender = open_app(database, anki)
    fake = anki.active
    selected = ready(database, "lantern", "orchard", "willow")
    fake.fail_on, fake.failure = 2, "after"

    def lose(method):
        if fake.creations == 2:
            anki.closed = True
    anki.before = lose
    confirm(web, selected)
    sender.thread.join(5)
    status = sender.status()
    assert (status["added_words"], status["unsure_words"]) == ([], ["lantern", "orchard", "willow"])
    page = html(web)
    assert "may or may not" in page and "willow" in page
    exports.recover_interrupted(database)
    anki.closed, anki.before = False, None
    switch(database, anki, REAL)
    assert {item["state"] for item in exports.list_deliveries(database)} == {"uncertain"}  # Another profile proves nothing.
    switch(database, anki, PROFILE)  # The first check after Anki is back settles all three.
    assert sorted(item["state"] for item in exports.list_deliveries(database)) == ["confirmed", "confirmed", "rejected"]
    assert set(cards(database)) == {"willow"}
    deck_id = next(deck["id"] for deck in fake.decks if deck["name"] == status["destination"]["name"])
    card = cards(database)["willow"]
    page, response = confirm(web, [f"{card['id']}:{card['revision']}"], destination="existing", deck_id=deck_id,
                             confirm_existing="yes")
    assert "Made by this app" in page and response.status_code == 303
    sender.thread.join(5)
    words = [note["fields"]["Expression"] for note in fake.notes.values()]
    assert all(words.count(word) == 1 for word in ("lantern", "orchard", "willow"))
    assert web.post("/send/review", base_url=BASE, data={**form(web), "selected": selected}).status_code == 409
    assert fake.creations == 3 and fake.deck_creations == 1


def test_client_can_only_read_add_and_update_named_fields(anki):
    """No method that moves, deletes or reschedules may enter this list. An update carries fields and nothing else,
    which the fixture checks for every request, and it is only sent after a confirmation (test_new_version.py)."""
    assert client(anki).allowed_methods() == READ_METHODS | {
        "notes.validateMany", "notes.createMany", "notes.update", "decks.create", "media.get", "media.store", "operations.get"}
    assert "notes.update" not in AnkiDeliveryClient(anki.exchange).allowed_methods()


def test_saved_setups_survive_an_app_restart(database, anki):
    storage.initialize(database)
    switch(database, anki, REAL)
    storage.initialize(database)
    with storage.connection(database) as db:
        assert PROFILE in sync.saved_profiles(db)
        assert set(sync.source_names(db).values()) == {PROFILE, REAL}


def test_setup_from_an_earlier_version_keeps_working_without_its_deck(database, anki):
    """Before this change the settings remembered a deck and knew one profile."""
    current = binding(database)
    with storage.connection(database) as db:
        db.execute("DELETE FROM settings WHERE key='anki_profiles'")
        storage.set_setting(db, "anki_binding", {key: value for key, value in current.items()
                                                 if key not in ("revision", "earlier_sources")})
        revision = sync.get_binding(db)["revision"]
        storage.set_setting(db, "default_target", {"source": current["source"], "revision": revision, "target": TARGET})
        assert drafts.default_target(db) == DECKLESS
    sync.refresh(database, client(anki))
    web, sender = open_app(database, anki)
    page, _ = confirm(web, ready(database, "lantern"))
    assert not re.search(r"<option[^>]* selected", page)
    sender.thread.join(5)
    assert sender.status()["added"] == 1


# The deck name on a card

def test_preview_shows_the_deck_name_like_anki(database, anki):
    test, title = anki.active, '<div class="deck">{{Deck}}|{{Subdeck}}</div>'
    for template in test.types[0]["templates"]:
        template.update(questionHtml=title + "{{Expression}}", answerHtml=title + "{{Gloss}}")
    sync.refresh(database, client(anki))
    web, sender = open_app(database, anki)
    selected = ready(database, "lantern")
    card = selected[0].split(":")[0]

    def shown():
        faces = [html(web, f"/cards/{card}/face/{side}") for side in ("front", "back")]
        titles = [re.search(r'<div class="deck">(.*?)</div>', face)[1] for face in faces]
        assert titles[0] == titles[1]
        return titles[0]
    assert shown() == "Deck name|Deck name"  # No deck is chosen yet.

    confirm(web, selected, deck_name="Reading::Sea & <b>shore</b>")
    sender.thread.join(5)
    assert sender.status()["added"] == 1, sender.status()
    escaped = "Sea &amp; &lt;b&gt;shore&lt;/b&gt;"
    assert shown() == f"Reading::{escaped}|{escaped}"
