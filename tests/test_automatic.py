import json
import re

import pytest

from anki_fixture import PROFILE
from test_capture import BASE, form
from test_home import Model, Voice, html, wait_until
from test_profiles import MAPPING, REAL, TwoProfiles, assert_untouched, client, frozen
from test_exports import TARGET
from vocab import automatic, exports, overview, storage, suggestions, sync, tts
from vocab.autopilot import Autopilot, Sender
from vocab.web import create_app


class Night:
    """The app with its background work done step by step, so a test decides what happens in between."""

    def __init__(self, path, anki, model=None, voice=True):
        self.database, self.anki, self.model = path, anki, model or Model()
        self.voice = voice
        self.start()

    def start(self):
        """Also what a restart of the app does. Only the database is carried over."""
        exports.recover_interrupted(self.database)
        reader = client(self.anki)
        runner = exports.ExportRunner(self.database, reader)
        self.sender = Sender(self.database, reader, runner)
        audio = tts.AudioRunner(self.database, Voice()) if self.voice else None
        self.pilot = Autopilot(self.database, reader, audio, suggestions.InstalledModel(self.model.request),
                               anki_lock=self.sender.anki_lock)
        self.sender.on_done = self.pilot.wake
        self.web = create_app(self.database, anki_reader=reader, export_runner=runner, sender=self.sender,
                              autopilot=self.pilot).test_client()

    def paste(self, text, automatic_export=True):
        identifier = re.search(r'name="identifier" value="([^"]+)"', html(self.web))[1]
        response = self.web.post("/captures", base_url=BASE, data={
            **form(self.web), "identifier": identifier, "text": text,
            **({"automatic": "yes"} if automatic_export else {})})
        from vocab import registry
        registry.process_pending(self.database)
        return response

    def confirm(self, path, **choice):
        page = html(self.web, path)
        plan = re.search(r'name="plan" value="([0-9a-f]{64})"', page)[1]
        name = re.search(r'name="deck_name"[^>]*value="([^"]*)"', page)[1]
        return self.web.post(path, base_url=BASE, data={
            **form(self.web), "plan": plan, "destination": "new", "deck_name": name, **choice})

    def begin(self, text, **choice):
        response = self.paste(text)
        assert response.status_code == 303 and "/automatic/" in response.location
        assert self.confirm(response.location, **choice).status_code == 303
        return int(response.location.rsplit("/", 1)[1])

    def round(self):
        self.pilot.signal.clear()
        self.pilot.cycle()
        if self.sender.thread:
            self.sender.thread.join(timeout=10)

    def finish(self, rounds=12):
        for _ in range(rounds):
            self.round()
            if self.record()["state"] in ("done", "stopped"):
                return self.record()
        raise AssertionError(f"Not finished: {self.record()}")

    def record(self):
        with storage.connection(self.database) as db:
            return automatic.records(db)[-1]

    def words(self, name=PROFILE):
        return sorted(note["fields"]["Expression"] for note in self.anki.profiles[name].notes.values()
                      if any(tag.startswith("vocabop") for tag in note["tags"]))


@pytest.fixture(autouse=True)
def no_pauses(monkeypatch):
    monkeypatch.setattr(automatic, "PAUSE_SECONDS", 0)


@pytest.fixture
def anki():
    return TwoProfiles()


@pytest.fixture
def database(tmp_path, anki):
    path = tmp_path / "registry.sqlite3"
    storage.initialize(path)
    for name in (REAL, PROFILE):
        anki.switch(name)
        sync.bind(path, name, MAPPING)
        sync.refresh(path, client(anki))
        overview.set_destination(path, TARGET)
    return path


@pytest.fixture
def night(database, anki):
    return Night(database, anki)


def test_paste_confirm_once_and_find_the_cards_in_anki(night, anki):
    before = frozen(anki.active)
    night.begin("lantern\norchard\ntake off\nlantern", deck_name="Overnight")
    page = html(night.web)
    assert "Automatic export is on" in page and "Overnight" in page
    assert night.finish()["state"] == "done"
    assert night.words() == ["lantern", "orchard"]
    assert_untouched(anki.active, before)
    summary = night.record()["summary"]
    assert (summary["words"], summary["generated"], summary["exported"], summary["duplicates"]) == (4, 2, 2, 2)
    assert not summary["failed"] and not summary["unsure"]
    made = {deck["id"] for deck in anki.active.decks if deck["name"] == "Overnight"}
    added = [card for card in anki.active.cards.values() if card["id"] not in before[3]]
    assert len(added) == 2 and {card["deck"]["id"] for card in added} == made
    page = html(night.web)
    assert "Automatic export finished" in page and "2 added to Anki" in page and "deck Overnight" in page
    night.web.post(f"/automatic/{night.record()['batch']}/dismiss", base_url=BASE, data=form(night.web))
    assert "Automatic export finished" not in html(night.web)


def test_an_answer_from_an_ai_goes_to_anki_overnight_with_both_meanings_of_a_word(night, anki):
    item = {"example": "A sentence.", "image_prompt": "one thing"}
    text = json.dumps([{**item, "word": "sextant", "meaning": "A tool for sailors."},
                       {**item, "word": "bank", "meaning": "A business that keeps money."},
                       {**item, "word": "bank", "meaning": "The land along a river."}])
    checked = night.paste(text).location
    assert "/batches/" in checked and "automatic=yes" in checked
    assert 'name="automatic" value="yes"' in html(night.web, checked)
    path = checked.split("?")[0]
    asked = night.web.post(path + "/confirm", base_url=BASE, data={
        **form(night.web), "automatic": "yes", "choice-item:3": "separate"}).location
    assert night.confirm(asked).status_code == 303
    assert night.finish()["state"] == "done"
    assert night.words() == ["bank", "bank", "sextant"] and not night.model.asked
    assert night.record()["summary"]["exported"] == 3
    again = night.paste(text)  # Everything is in Anki now.
    assert again.status_code == 200 and "all its words were already here" in again.get_data(as_text=True)
    assert not overview.open_drafts(night.database)


def test_off_by_default_and_only_for_the_confirmed_paste(night, anki):
    assert not re.search(r'name="automatic"[^>]*checked', html(night.web))
    night.paste("willow", automatic_export=False)
    night.begin("lantern")
    night.finish()
    night.paste("orchard", automatic_export=False)
    for _ in range(3):
        night.round()
    assert night.words() == ["lantern"]


def test_ticking_the_box_without_confirming_exports_nothing(night, anki):
    night.paste("lantern")
    for _ in range(3):
        night.round()
    assert night.words() == [] and "lantern" in html(night.web)


def test_a_word_waiting_from_another_paste_is_not_included(night, anki):
    night.paste("willow", automatic_export=False)
    night.begin("willow\nlantern")
    assert night.finish()["summary"]["duplicates"] == 1
    assert night.words() == ["lantern"]


@pytest.mark.parametrize("change,reason", [
    (lambda anki: anki.switch(REAL), "you approved"),
    (lambda anki: anki.active.decks.append({"id": "77", "name": "overnight", "kind": "normal", "presetId": "1"}),
     "already exists"),
    (lambda anki: anki.active.types[0].update(name="Renamed"), "note type"),
    (lambda anki: anki.active.types[0]["templates"].append(dict(anki.active.types[0]["templates"][0], name="Card 2")),
     "note type"),
])
def test_any_change_stops_the_export_and_keeps_the_cards(night, anki, change, reason):
    night.begin("lantern\norchard", deck_name="Overnight")
    change(anki)
    record = night.finish()
    assert record["state"] == "stopped" and reason in record["reason"]
    assert night.words(PROFILE) == night.words(REAL) == []
    assert not any(fake.deck_creations or fake.media_uploads for fake in anki.profiles.values())
    with storage.connection(night.database) as db:
        assert db.execute("SELECT count(*) FROM draft WHERE state IN ('draft','approved')").fetchone()[0] == 2
    page = html(night.web)
    assert "Automatic export stopped" in page and "Turn on again" in page


@pytest.mark.parametrize("change", [lambda decks: decks[0].update(name="Renamed"), lambda decks: decks.pop(0)])
def test_existing_deck_must_still_be_the_same(night, anki, change):
    refused = night.confirm(night.paste("lantern").location, destination="existing", deck_id="1")
    assert refused.status_code == 409 and not night.pilot.automatic.open()  # The extra tick is missing.
    batch = refused.request.path.rsplit("/", 1)[1]
    assert night.confirm(f"/automatic/{batch}", destination="existing", deck_id="1",
                         confirm_existing="yes").status_code == 303
    kept = {note["id"] for note in anki.active.notes.values()}
    for card in anki.active.cards.values():  # Keep the collection consistent for the reader.
        card["deck"], card["homeDeck"] = {"id": "2", "name": "Reading::Books"}, None
    change(anki.active.decks)
    assert night.finish()["state"] == "stopped"
    assert {note["id"] for note in anki.active.notes.values()} == kept


def test_switching_away_and_back_never_reaches_the_other_profile(night, anki):
    batch = night.begin("lantern")
    anki.switch(REAL)
    night.finish()
    anki.switch(PROFILE)
    for _ in range(3):
        night.round()
    assert night.words(PROFILE) == night.words(REAL) == []  # The permission has ended.
    assert night.confirm(f"/automatic/{batch}").status_code == 303
    assert night.finish()["state"] == "done"
    assert night.words(PROFILE) == ["lantern"] and night.words(REAL) == []


def test_closed_anki_is_waited_for_without_making_cards_again(night, anki):
    night.begin("lantern\norchard")
    anki.closed = True
    for _ in range(8):
        night.round()
    assert night.record()["state"] == "waiting" and "Waiting: Anki did not answer" in html(night.web)
    assert 'data-busy="yes"' in html(night.web)  # The page keeps following, so the summary appears by itself.
    asked = len(night.model.asked)
    night.start()
    night.round()
    assert night.record()["state"] == "waiting" and len(night.model.asked) == asked
    anki.closed = False
    assert night.finish()["state"] == "done"
    assert night.words() == ["lantern", "orchard"] and len(night.model.asked) == asked


def test_connection_lost_in_the_middle_never_makes_duplicates(night, anki, monkeypatch):
    monkeypatch.setattr(exports, "GROUP", 2)
    words = ["lantern", "orchard", "willow", "meadow", "harbor"]
    night.begin("\n".join(words))
    anki.active.fail_on, anki.active.failure = 4, "after"  # The reply to the second group is lost.
    record = night.finish()
    assert record["state"] == "done" and night.words() == sorted(words)
    assert record["summary"]["exported"] == 5 and not record["summary"]["unsure"]


def test_a_card_with_an_unclear_outcome_is_reported_and_not_sent_again(night, anki):
    night.begin("lantern\norchard")
    anki.active.fail_on, anki.active.failure = 2, "before"
    record = night.finish()
    assert record["summary"]["exported"] == 1 and len(record["summary"]["unsure"]) == 1
    assert len(night.words()) == 1 and "may or may not have arrived" in html(night.web)


def test_incomplete_cards_stay_and_the_others_go(database, anki):
    night = Night(database, anki, model=Model(unknown=("qwxz",)))
    night.begin("lantern\nqwxz\norchard")
    record = night.finish()
    assert record["state"] == "done" and night.words() == ["lantern", "orchard"]
    assert [problem["words"] for problem in record["summary"]["failed"]] == [["qwxz"]]
    assert "qwxz" in html(night.web)


def test_a_failed_part_is_tried_again_before_giving_up(night, anki, monkeypatch):
    calls = []
    original = Voice.__call__

    def flaky(self, recipe):
        calls.append(recipe)
        if len(calls) == 1:
            raise ValueError("Synthetic voice hiccup.")
        return original(self, recipe)

    monkeypatch.setattr(Voice, "__call__", flaky)
    night.begin("lantern")
    assert night.finish()["state"] == "done" and night.words() == ["lantern"]


def test_a_part_that_keeps_failing_holds_the_card_back(night, anki, monkeypatch):
    def broken(self, recipe):
        raise ValueError("Synthetic voice failure.")

    monkeypatch.setattr(Voice, "__call__", broken)
    night.begin("lantern")
    record = night.finish()
    assert night.words() == [] and "recording" in record["summary"]["failed"][0]["reason"]


def test_turning_it_off_during_generation(night, anki):
    batch = night.begin("lantern")
    night.web.post(f"/automatic/{batch}/cancel", base_url=BASE, data=form(night.web))
    for _ in range(3):
        night.round()
    assert night.words() == [] and "lantern" in html(night.web) and "Automatic export is on" not in html(night.web)


def test_stopping_during_the_export_ends_the_permission(night, anki, monkeypatch):
    monkeypatch.setattr(exports, "GROUP", 1)
    night.begin("lantern\norchard\nwillow")
    original = exports.create

    def stop_after_first(*args):
        original(*args)
        monkeypatch.setattr(exports, "create", original)
        night.web.post("/send/stop", base_url=BASE, data=form(night.web))

    monkeypatch.setattr(exports, "create", stop_after_first)
    record = night.finish()
    assert record["state"] == "stopped" and "stopped it" in record["reason"]
    assert len(night.words()) == 1 and record["summary"]["exported"] == 1
    for _ in range(3):
        night.round()
    assert len(night.words()) == 1


def test_app_restart_continues_where_it_was(night, anki, monkeypatch):
    monkeypatch.setattr(exports, "GROUP", 1)
    night.begin("lantern\norchard\nwillow")
    original = exports.create

    def crash_after_first(*args):
        original(*args)
        monkeypatch.setattr(exports, "send_group", lambda *args, **options: (_ for _ in ()).throw(RuntimeError("crash")))

    sending = exports.send_group
    monkeypatch.setattr(exports, "create", crash_after_first)
    while night.record()["state"] != "sending":
        night.round()
    monkeypatch.setattr(exports, "create", original)
    monkeypatch.setattr(exports, "send_group", sending)
    asked = len(night.model.asked)
    assert len(night.words()) == 1
    night.start()
    record = night.finish()
    assert record["state"] == "done" and night.words() == ["lantern", "orchard", "willow"]
    assert record["summary"]["exported"] == 3 and len(night.model.asked) == asked
    assert anki.active.deck_creations == 1


def test_a_restored_backup_ends_the_permission(night, anki):
    night.begin("lantern")
    with storage.connection(night.database) as db:
        storage.set_setting(db, "restore_review_required", True)
    assert "backup" in night.finish()["reason"] and night.words() == []


def test_anki_closed_at_the_confirmation_keeps_the_words(night, anki):
    location = night.paste("lantern").location
    anki.closed = True
    response = night.web.get(location, base_url=BASE)
    page = response.get_data(as_text=True)
    assert response.status_code == 409 and "Automatic export is off for this paste" in page and "words are saved" in page
    with storage.connection(night.database) as db:
        assert not automatic.records(db)


def test_more_cards_than_fit_on_the_page_are_made_and_exported(database, anki):
    night = Night(database, anki, voice=False)
    words = [f"{first}{second}{third}ton" for first in ("bar", "cal", "del", "fen", "gor", "hul")
             for second in ("mi", "no", "pu", "ra", "se") for third in ("b", "d", "g", "k", "v")]
    night.begin("\n".join(words))
    record = night.finish()
    assert record["state"] == "done" and record["summary"]["exported"] == len(night.words())
    assert len(night.words()) + record["summary"]["undecided"] == len(words) == 150
    assert len(night.words()) > overview.CARD_LIMIT


def test_export_all_ready_covers_every_page_but_not_what_was_unticked(database, anki):
    night = Night(database, anki, voice=False)
    words = [f"{first}{second}{third}ton" for first in ("bar", "cal", "del", "fen", "gor")
             for second in ("mi", "no", "pu", "ra", "se") for third in ("b", "d", "g", "k", "v")]
    night.paste("\n".join(words), automatic_export=False)
    night.round()
    ready = night.pilot.ready()
    assert len(ready) > overview.CARD_LIMIT and f'data-all="{len(ready)}"' in html(night.web)
    kept = ready[-1][0]
    page = night.web.post("/send/review", base_url=BASE, data={
        **form(night.web), "scope": "ready", "without": str(kept)}).get_data(as_text=True)
    selected = re.findall(r'name="selected" value="([^"]+)"', page)
    assert len(selected) == len(ready) - 1 and not any(item.startswith(f"{kept}:") for item in selected)
    plan = re.search(r'name="plan" value="([0-9a-f]{64})"', page)[1]
    assert night.words() == []
    assert night.web.post("/send", base_url=BASE, data={
        **form(night.web), "selected": selected, "plan": plan, "destination": "new", "deck_name": "All"}).status_code == 303
    wait_until(lambda: not night.sender.active(), 20)
    assert len(night.words()) == len(ready) - 1


def test_awake_answers_only_while_there_is_work(night, anki):
    assert html(night.web, "/awake") == "no"
    night.begin("lantern")
    assert html(night.web, "/awake") == "yes"
    anki.closed = True
    for _ in range(3):
        night.round()
    assert html(night.web, "/awake") == "no"  # An idle computer may sleep while Anki is closed.


def test_turning_it_off_during_the_export(night, anki, monkeypatch):
    monkeypatch.setattr(exports, "GROUP", 1)
    batch = night.begin("lantern\norchard\nwillow")
    original = exports.create

    def cancel_after_first(*args):
        original(*args)
        monkeypatch.setattr(exports, "create", original)
        night.web.post(f"/automatic/{batch}/cancel", base_url=BASE, data=form(night.web))

    monkeypatch.setattr(exports, "create", cancel_after_first)
    assert night.finish()["state"] == "stopped" and len(night.words()) == 1
