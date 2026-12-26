"""A new picture with text and audio that fit it: proposed, changed, accepted at once, and brought to the note in Anki."""

from copy import deepcopy
import io
import json
import re
import struct
import wave
import zlib

import pytest

from anki_fixture import PROFILE
from test_capture import BASE, form
from test_cards import FIELDS, MAPPING as FULL, Pictures, pilot
from test_describer import CLI
from test_exports import MAPPING
from test_home import JSON, Model, Voice, cards, confirm, existing_deck, html
from test_profiles import REAL, TwoProfiles, client, switch
from vocab import drafts, exports, media, overview, registry, reuse, storage, sync, tts
from vocab.autopilot import Sender
from vocab.web import create_app

CHAIR = {"word": "upside down", "meaning": "With the top at the bottom and the bottom at the top.",
         "example": "Someone left the kitchen chair upside down on the table.", "image_prompt": "a chair on a table, legs up"}
BICYCLE = {"image_prompt": "a bicycle standing on its saddle", "example": "He turned the bicycle upside down to fix the wheel."}


def png(number):
    """A picture of two by two points in its own color."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    row = b"\0" + number.to_bytes(3, "big") * 2
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * 2)) + chunk(b"IEND", b""))


class Speaker(Voice):
    """Every text sounds different."""

    def __init__(self):
        self.said, self.broken = [], False

    def __call__(self, recipe):
        if self.broken:
            raise ValueError("The voice is broken.")
        self.said.append(recipe["text"])
        result = io.BytesIO()
        with wave.open(result, "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(8000)
            target.writeframes(struct.pack("<I", zlib.crc32(recipe["text"].encode())) * 50)
        return result.getvalue()


class Studio:
    """The app with Anki, a voice, a picture engine and the loop of ./vocab, one step at a time."""

    def __init__(self, database, anki):
        self.database, self.anki = database, anki
        self.pictures, self.voice, self.model = Pictures(), Speaker(), Model(names=())
        self.worker = pilot(database, self.model, self.pictures)
        self.worker.audio_runner = tts.AudioRunner(database, self.voice)
        self.drawn = []

        def draw(recipe):
            self.pictures.request(recipe)
            self.drawn.append(recipe["prompt"])
            return png(len(self.drawn))
        type(self.worker.images).__call__ = lambda _, recipe: draw(recipe)
        self.start()

    def start(self):
        reader = client(self.anki)
        runner = exports.ExportRunner(self.database, reader)
        self.sender = Sender(self.database, reader, runner)
        self.web = create_app(self.database, anki_reader=reader, export_runner=runner, sender=self.sender,
                              autopilot=self.worker).test_client()

    def work(self):
        self.worker.signal.clear()
        self.worker.cycle()

    def card(self):
        with storage.connection(self.database) as db:
            return drafts.get(db, db.execute("SELECT max(id) FROM draft").fetchone()[0])

    def new(self):
        return drafts.proposal(self.card())

    def post(self, action="", status=200, **data):
        now = self.card()
        response = self.web.post(f"/cards/{now['id']}/picture{action}", base_url=BASE, headers=JSON,
                                 data={**form(self.web), "revision": now["revision"], **data})
        assert response.status_code == status, response.get_json()
        return response.get_json()

    def connect(self):
        self.web.post("/describe/assistants", base_url=BASE, headers=CLI)

    def ask(self):
        response = self.web.post("/describe/next", base_url=BASE, headers=CLI)
        if response.status_code == 204:
            return None
        text = response.get_data(as_text=True)
        return response.headers["X-Vocabulary-Request"], json.loads(text.splitlines()[-1])

    def reply(self, number, asked, **changes):
        answer = {"id": asked["id"], "word": asked["word"], "meaning": asked["meaning"], **changes}
        assert self.web.post(f"/describe/{number}/answer", base_url=BASE, headers=CLI, data=json.dumps([answer])).status_code == 204

    def idea(self, **changes):
        """The whole way to a new version with another idea."""
        self.connect()
        self.post("/improve", problem="show a bicycle")
        number, asked = self.ask()
        self.reply(number, asked, **{**BICYCLE, **changes})
        self.work()

    # Anki

    def export(self):
        now = self.card()
        confirm(self.web, [f"{now['id']}:{now['revision']}"], **existing_deck(self.database))
        self.sender.thread.join(5)
        assert self.card()["state"] == "exported", self.sender.status()

    @property
    def note(self):
        return next(note for note in self.anki.active.notes.values() if note["fields"].get("Word") == CHAIR["word"])

    def look(self, status=200):
        response = self.web.get(f"/cards/{self.card()['id']}/note", base_url=BASE)
        assert response.status_code == status
        return response.get_data(as_text=True)

    def update(self, page=None):
        plan = re.search(r'name="plan" value="([0-9a-f]{64})"', page or self.look())[1]
        return self.web.post(f"/cards/{self.card()['id']}/note", base_url=BASE, data={**form(self.web), "plan": plan})


@pytest.fixture
def anki():
    both = TwoProfiles()
    for fake in both.profiles.values():
        fake.types.append({**deepcopy(fake.types[0]), "id": "13", "name": "Full card", "fields": [{"name": name} for name in FIELDS],
                           "sortField": "Word"})
    return both


@pytest.fixture
def studio(tmp_path, anki):
    path = tmp_path / "registry.sqlite3"
    storage.initialize(path)
    for name in (REAL, PROFILE):
        anki.switch(name)
        sync.bind(path, name, {**MAPPING, "13": {"field": "Word", "language": "en", "mode": "text"}})
        sync.refresh(path, client(anki))
        overview.set_destination(path, {"note_type_id": "13", "mapping": FULL})
    result = Studio(path, anki)
    result.web.post("/captures", base_url=BASE, data={**form(result.web), "text": json.dumps([CHAIR])})
    registry.process_pending(path)
    result.work()
    assert overview.open_drafts(path)[0]["kind"] == "ready" and len(result.voice.said) == 3
    return result


def slots(card):
    return {asset["slot"]: asset["digest"] for asset in card["assets"] if not asset["stale"]}


# The proposal

def test_another_idea_brings_a_matching_example_and_records_only_that(studio):
    before = studio.card()
    studio.idea()
    now, new = studio.card(), studio.new()
    assert (now["fields"], now["assets"], now["revision"]) == (before["fields"], before["assets"], before["revision"])
    assert new["state"] == "ready" and new["text"] == {"example": BICYCLE["example"]}
    assert studio.voice.said[3:] == [BICYCLE["example"]] and len(studio.drawn) == 2
    assert new["answer_audio"] == slots(before)["audio_meaning"] and new["example_audio"] != slots(before)["audio_example"]
    page = html(studio.web, f"/library/{now['term_id']}")
    assert BICYCLE["example"] in page and "Accept &amp; Save</button>" in page and BICYCLE["image_prompt"] in page
    with storage.connection(studio.database) as db:
        shown = drafts.proposed(db, now)
    assert slots(shown)["image"] == new["digest"] and shown["fields"]["example"] == BICYCLE["example"]
    assert studio.web.get(f"/cards/{now['id']}/face/back?new=1", base_url=BASE).status_code == 200

    result = studio.post("/use", version=new["version"])
    after = studio.card()
    assert result["revision"] == before["revision"] + 1 == after["revision"] and not studio.new()
    assert after["fields"] == {**before["fields"], "example": BICYCLE["example"]}
    assert after["field_meta"]["image"]["prompt"] == BICYCLE["image_prompt"]
    assert slots(after) == {**slots(before), "image": new["digest"], "audio_example": new["example_audio"]}
    said = len(studio.voice.said)
    studio.work()
    assert len(studio.voice.said) == said and len(studio.drawn) == 2 and studio.card() == after  # Nothing is made twice.


def test_the_request_asks_for_one_scene_and_the_same_sense(studio):
    studio.connect()
    studio.post("/improve", problem="show a bicycle")
    _, asked = studio.ask()
    assert asked["rejected_image_prompt"] == CHAIR["image_prompt"] and asked["problem"] == "show a bicycle"
    assert (asked["meaning"], asked["example"]) == (CHAIR["meaning"], CHAIR["example"])


def test_only_another_picture_keeps_text_and_audio_and_asks_nobody(studio):
    studio.connect()
    before = studio.card()
    studio.post("/new")
    studio.work()
    new = studio.new()
    assert new["state"] == "ready" and not new["text"] and "stay the same" in new["note"]
    assert studio.ask() is None and len(studio.voice.said) == 3 and studio.drawn[0] == studio.drawn[1]
    studio.post("/use", version=new["version"])
    assert studio.card()["fields"] == before["fields"]
    assert {**slots(studio.card()), "image": ""} == {**slots(before), "image": ""}


def test_an_own_description_is_drawn_at_once_and_the_example_follows(studio):
    studio.connect()
    studio.post(prompt="an upside-down bicycle")
    studio.work()
    assert studio.new()["state"] == "writing" and studio.new()["digest"]
    number, asked = studio.ask()
    assert asked["image_prompt"] == "an upside-down bicycle" and "rejected_image_prompt" not in asked
    studio.reply(number, asked, image_prompt="something else", example=BICYCLE["example"])
    studio.work()
    new = studio.new()
    assert new["state"] == "ready" and new["fields"]["example"] == BICYCLE["example"] and len(studio.drawn) == 2
    studio.post("/use", version=new["version"])
    assert studio.card()["field_meta"]["image"]["prompt"] == "an upside-down bicycle"
    assert studio.card()["field_meta"]["image"]["prompt_source"] == "manual"


def test_an_example_that_already_fits_costs_no_recording(studio):
    studio.connect()
    studio.post(prompt="the same chair, seen from the side")
    number, asked = studio.ask()
    studio.reply(number, asked, image_prompt=asked["image_prompt"], example=CHAIR["example"].lower())
    studio.work()
    assert studio.new()["state"] == "ready" and not studio.new()["text"] and len(studio.voice.said) == 3


def test_a_late_answer_to_an_older_description_is_not_used(studio):
    studio.connect()
    studio.post(prompt="a bicycle")
    number, asked = studio.ask()
    studio.post(prompt="a turtle on its back")
    studio.reply(number, asked, image_prompt="a bicycle", example=BICYCLE["example"])
    studio.work()
    assert studio.new()["state"] == "writing" and not studio.new()["text"]
    number, asked = studio.ask()
    assert asked["image_prompt"] == "a turtle on its back"
    studio.reply(number, asked, image_prompt="a turtle on its back", example="The turtle lay upside down on the sand.")
    studio.work()
    assert studio.new()["fields"]["example"] == "The turtle lay upside down on the sand."


def test_nobody_connected_means_a_hint_and_no_endless_waiting(studio):
    studio.post(prompt="a bicycle")
    studio.work()
    assert studio.new()["state"] == "ready" and "Check that the example still fits" in studio.new()["note"]
    assert studio.ask() is None


def test_a_silent_provider_does_not_hold_the_picture_back(studio):
    studio.connect()
    studio.post(prompt="a bicycle")
    studio.work()
    studio.post("/use", version=studio.new()["version"])
    assert studio.ask() is None and studio.card()["field_meta"]["image"]["prompt"] == "a bicycle"


def test_the_local_ai_adapts_only_the_example(studio):
    studio.model.names, studio.model.example = ("docker.io/ai/fixture:latest",), "The bicycle is upside down."
    studio.worker.model.checked = None
    studio.post(prompt="a bicycle")
    studio.work()
    new = studio.new()
    assert new["text"] == {"example": "The bicycle is upside down."} and new["state"] == "ready"
    assert studio.voice.said[3:] == ["The bicycle is upside down."]
    studio.post("/use", version=new["version"])
    assert studio.card()["field_meta"]["example"]["source"] == "local-model"
    assert not studio.worker.outdated(studio.card())


def test_own_changes_win_and_only_changed_text_is_read_out(studio):
    studio.idea()
    seen = studio.new()["version"]
    version = studio.post("/text", example="My bicycle is upside down.", answer=CHAIR["meaning"])["version"]
    assert version != seen and studio.new()["state"] == "recording"
    studio.post("/use", version=seen, status=409)  # Nothing is accepted that was not on the page.
    studio.post("/text", answer=" ", status=409)
    studio.post(prompt="two bicycles")  # Another description later does not touch the learner's sentence.
    studio.work()
    assert studio.ask() is None and studio.new()["fields"]["example"] == "My bicycle is upside down."
    assert studio.voice.said[3:] == [BICYCLE["example"], "My bicycle is upside down."]
    studio.post("/use", version=studio.new()["version"])
    assert studio.card()["field_meta"]["example"]["manual_lock"] and studio.card()["fields"]["answer"] == CHAIR["meaning"]


def test_a_meaning_that_had_to_change_is_shown_as_changed_and_recorded(studio):
    before = studio.card()
    studio.idea(meaning="Turned over, so that the top is at the bottom.")
    new = studio.new()
    assert set(new["text"]) == {"answer", "example"} and studio.card()["fields"] == before["fields"]
    assert studio.voice.said[3:] == ["Turned over, so that the top is at the bottom.", BICYCLE["example"]]
    studio.post("/use", version=new["version"])
    assert studio.card()["fields"]["answer"] == "Turned over, so that the top is at the bottom."
    kept = set(slots(before)) - {"image", "audio_meaning", "audio_example"}
    assert kept and all(slots(studio.card())[slot] == slots(before)[slot] for slot in kept)


def test_the_example_can_be_emptied(studio):
    studio.idea(example=CHAIR["example"])
    studio.post("/text", example="")
    new = studio.new()
    assert new["state"] == "ready" and new["example_audio"] is None and len(studio.voice.said) == 3
    studio.post("/use", version=new["version"])
    assert studio.card()["fields"]["example"] == "" and "audio_example" not in slots(studio.card())


def test_a_typed_meaning_is_never_replaced_by_the_answer(studio):
    now = studio.card()
    overview.save_card(studio.database, now["id"], now["revision"], {**now["fields"], "answer": "My own words."})
    studio.idea(meaning="Another sense.")
    assert "answer" not in studio.new()["text"] and studio.new()["fields"]["answer"] == "My own words."


def test_refusing_leaves_the_card_and_waiting_files_are_not_cleaned_up(studio):
    with storage.connection(studio.database) as db:
        db.execute("UPDATE asset SET created_at='2020-01-01T00:00:00+00:00'")
    before = studio.card()
    studio.idea()
    recording = studio.new()["example_audio"]
    with storage.connection(studio.database) as db:
        db.execute("UPDATE asset SET created_at='2020-01-01T00:00:00+00:00' WHERE digest=?", (recording,))
        assert recording not in {asset["digest"] for asset in media.unused_assets(db, include_cache=True)}
    studio.post("/drop")
    assert studio.card() == before


def test_a_broken_voice_is_named_and_the_card_records_later(studio):
    studio.voice.broken = True
    studio.idea()
    assert "The voice is broken." in studio.new()["note"]
    studio.post("/use", version=studio.new()["version"])
    studio.voice.broken = False
    studio.worker.failed.clear()
    studio.work()
    assert studio.voice.said[3:] == [BICYCLE["example"]] and "audio_example" in slots(studio.card())


# The note in Anki

def test_the_note_is_updated_only_after_the_confirmation(studio):
    studio.export()
    fake, note = studio.anki.active, deepcopy(studio.note)
    old, others = studio.card(), {key: deepcopy(item) for key, item in fake.notes.items() if key != note["id"]}
    cards_before, files = deepcopy(fake.cards), deepcopy(fake.media)
    studio.idea()
    studio.post("/use", version=studio.new()["version"], status=409)
    new = studio.new()
    page = studio.look()
    assert PROFILE in page and CHAIR["example"] in page and BICYCLE["example"] in page and new["digest"] in page
    assert "<h2>Meaning</h2>" not in page and not fake.updates and studio.card()["assets"] == old["assets"]
    assert studio.update(page).status_code == 303
    assert set(fake.updates[0]) == {"Image", "Example", "Sound_Example"} and len(fake.updates) == 1
    now = studio.note
    assert now["fields"]["Example"] == BICYCLE["example"] and new["digest"] in now["fields"]["Image"]
    assert new["example_audio"] in now["fields"]["Sound_Example"]
    assert (now["id"], now["cardIds"], now["tags"]) == (note["id"], note["cardIds"], note["tags"])
    assert {name: now["fields"][name] for name in ("Word", "IPA", "Sound", "Meaning", "Sound_Meaning")} == {
        name: note["fields"][name] for name in ("Word", "IPA", "Sound", "Meaning", "Sound_Meaning")}
    assert fake.cards == cards_before and fake.creations == 1  # Same cards, same schedule, no second note.
    assert {key: item for key, item in fake.notes.items() if key != note["id"]} == others
    assert {name: fake.media[name] for name in files} == files and len(fake.media) == len(files) + 2
    saved = studio.card()
    assert saved["state"] == "exported" and saved["fields"]["example"] == BICYCLE["example"] and not studio.new()
    assert "Saved" in html(studio.web, f"/cards/{saved['id']}/note?done=yes")
    assert studio.look(409) and len(fake.updates) == 1  # Nothing is left to do.

    studio.post("/new")  # The next change starts from the new state.
    studio.work()
    assert studio.update().status_code == 303 and set(fake.updates[1]) == {"Image"}


def test_the_word_stays_one_known_note_after_the_next_check(studio):
    studio.export()
    studio.idea()
    studio.update()
    sync.refresh(studio.database, client(studio.anki))
    assert "upside down" in html(studio.web, "/registry?state=current")
    assert [deck["missing"] for deck in reuse.decks(studio.database)] == [[]] and not cards(studio.database)


@pytest.mark.parametrize("fault, applied", [("before", False), ("after", True), (1003, False), (-32603, False)])
def test_a_lost_or_refused_change_never_counts_as_done(studio, fault, applied):
    studio.export()
    studio.idea()
    old, fake = studio.card()["fields"], studio.anki.active
    fake.update_fault = fault
    response = studio.update()
    text = response.get_data(as_text=True)
    if applied:  # The answer was lost, but the note itself shows the change.
        assert response.status_code == 303 and studio.card()["fields"]["example"] == BICYCLE["example"]
    else:
        assert response.status_code == 409 and studio.card()["fields"] == old and studio.new()["state"] == "ready"
        assert ("open in an Anki editor" if fault == 1003 else "did not confirm") in text
        assert studio.update().status_code == 303
    assert len(fake.updates) == 1 and studio.note["fields"]["Example"] == BICYCLE["example"] and fake.creations == 1


def test_anki_closing_after_the_change_is_settled_by_looking_again(studio):
    studio.export()
    studio.idea()
    page, fake = studio.look(), studio.anki.active

    def close(method):
        studio.anki.closed = studio.anki.closed or bool(fake.updates)
    studio.anki.before = close
    assert studio.update(page).status_code == 409 and len(fake.updates) == 1
    assert studio.card()["fields"]["example"] == CHAIR["example"]
    studio.anki.before, studio.anki.closed = None, False
    page = studio.look()
    assert "You changed this field" not in page
    assert studio.update(page).status_code == 303 and len(fake.updates) == 1  # Nothing is written twice.
    assert studio.card()["fields"]["example"] == BICYCLE["example"]


def test_own_changes_in_anki_are_shown_and_never_replaced_unseen(studio):
    studio.export()
    studio.idea()
    page = studio.look()
    studio.note["fields"]["Example"] = "Typed in Anki."
    response = studio.update(page)
    text = response.get_data(as_text=True)
    assert response.status_code == 409 and not studio.anki.active.updates
    assert "Something changed since you looked" in text and "Typed in Anki." in text and "You changed this field in Anki" in text
    studio.note["fields"]["Meaning"] = "My longer meaning."  # Not part of this change, so it stays.
    assert studio.update().status_code == 303
    assert studio.note["fields"]["Meaning"] == "My longer meaning." and studio.note["fields"]["Example"] == BICYCLE["example"]


def test_a_change_in_anki_during_the_upload_stops_the_update(studio):
    studio.export()
    studio.idea()
    page = studio.look()

    def edit(method):
        if method == "media.store":
            studio.note["fields"]["Example"] = "Typed just now."
    studio.anki.before = edit
    response = studio.update(page)
    assert response.status_code == 409 and "changed in Anki just now" in response.get_data(as_text=True)
    assert studio.note["fields"]["Example"] == "Typed just now." and not studio.anki.active.updates


@pytest.mark.parametrize("what", ["deleted", "tag", "word", "profile", "recording"])
def test_an_unsure_note_is_left_alone(studio, what):
    studio.export()
    if what == "recording":
        studio.voice.broken = True
    studio.idea()
    fake, note = studio.anki.active, studio.note
    if what == "deleted":
        del fake.notes[note["id"]]
    elif what == "tag":
        note["tags"] = ["mine"]
    elif what == "word":
        note["fields"]["Word"] = "inside out"
    elif what == "profile":
        switch(studio.database, studio.anki, REAL)
    text = studio.look(409)
    assert {"deleted": "was deleted in Anki", "tag": "still its own note", "word": "word on this note was changed",
            "profile": PROFILE, "recording": "has no recording yet"}[what] in text.replace("&#39;", "'")
    assert not any(item.updates for item in studio.anki.profiles.values()) and studio.new()["state"] == "ready"


def test_the_confirmation_waits_for_a_recording_that_is_still_being_made(studio):
    studio.export()
    studio.idea()
    studio.post("/text", example="My bicycle is upside down.")
    assert "data-wait" in studio.look(409)
    studio.work()
    assert "My bicycle is upside down." in studio.look() and not studio.anki.active.updates


def test_a_foreign_file_with_the_same_name_is_not_replaced(studio):
    studio.export()
    studio.idea()
    fake = studio.anki.active
    with storage.connection(studio.database) as db:
        files = exports.card_fields(drafts.proposed(db, studio.card()), FULL, FIELDS)[1]
    name = next(file["name"] for file in files if file["slot"] == "image")
    fake.media[name] = b"another file"
    assert studio.update().status_code == 303
    assert fake.media[name] == b"another file"
    used = re.search(r'src="([^"]+)"', studio.note["fields"]["Image"])[1]
    assert used != name and fake.media[used] == media.read_bytes(
        studio.database, next(asset for asset in studio.card()["assets"] if asset["slot"] == "image"))
    studio.post("/new")  # The next comparison knows the file by its name in Anki.
    studio.work()
    assert "You changed this field" not in studio.look()
