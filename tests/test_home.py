import json
import re
from threading import Lock
from uuid import uuid4

import pytest

from anki_fixture import PROFILE
from test_capture import BASE, form
from test_exports import DECKLESS, TARGET, setup
from test_media import sample_wave
from vocab import drafts, exports, media, overview, registry, storage, suggestions, sync, tts
from vocab.autopilot import Autopilot, Sender
from vocab.web import create_app

JSON = {"Accept": "application/json"}


class Voice:
    label = "Fixture voice"

    def recipe(self, row, spoken, rate):
        return {"text": spoken or row["fields"]["term"], "language": row["language"], "provider": "fixture",
                "model_revision": "1", "voice": "fixture", "rate": rate}

    def __call__(self, recipe):
        return sample_wave()


class Model:
    """One installed model that knows every word except the listed ones."""

    def __init__(self, unknown=(), names=("docker.io/ai/fixture:latest",), abstract=(), example="",
                 meaning="A small synthetic thing for tests."):
        self.unknown, self.names, self.asked = unknown, names, []
        self.abstract, self.example, self.meaning = abstract, example, meaning

    def request(self, method, path, payload):
        if method == "GET":
            return {"data": [{"id": name, "created": 1} for name in self.names]}
        text = str(payload["messages"])
        self.asked.append(text)
        details = json.loads(payload["messages"][1]["content"])
        word = details["word"]
        return {"choices": [{"message": {"content": json.dumps({
            "real": word not in self.unknown, "part": "noun", "meaning": self.meaning,
            "example": self.example or f"I saw the {word} number {len(self.asked)}.",
            "shows": "idea" if word in self.abstract else "object", "subject": f"a {word}", "parts": "",
            "picture": f"one {word}"})}}]}


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "registry.sqlite3"
    storage.initialize(path)
    return path


def paste(database, text):
    storage.save(database, str(uuid4()), text)
    registry.process_pending(database)


def cards(database):
    return {card["fields"]["term"]: card for card in overview.open_drafts(database)}


def write(database, word, meaning):
    card = cards(database)[word]
    return overview.save_card(database, card["id"], card["revision"], dict(card["fields"], answer=meaning))[0]


def app(database, reader=None, **options):
    runner = exports.ExportRunner(database, reader) if reader and reader.allow_writes else None
    return create_app(database, anki_reader=reader, export_runner=runner, **options).test_client()


def existing_deck(database, name="Reading", deck_id="1"):
    with storage.connection(database) as db:
        binding = sync.get_binding(db)
    return {"profile": binding["profile"], "source": binding["source"], "kind": "existing", "name": name,
            "deck_id": deck_id}


def confirm(web, selected, **choice):
    """Open the confirmation page and answer it, like the learner does."""
    page = web.post("/send/review", base_url=BASE, data={**form(web), "selected": selected})
    assert page.status_code == 200, page.get_data(as_text=True)
    plan = re.search(r'name="plan" value="([0-9a-f]{64})"', page.get_data(as_text=True))[1]
    name = re.search(r'name="deck_name"[^>]*value="([^"]*)"', page.get_data(as_text=True))[1]
    data = {"destination": "new", "deck_name": name, **choice}
    return page.get_data(as_text=True), web.post(
        "/send", base_url=BASE, data={**form(web), "selected": selected, "plan": plan, **data})


def html(client, path="/"):
    return client.get(path, base_url=BASE).get_data(as_text=True)


def test_first_visit_shows_one_box_and_no_jargon(database):
    page = html(app(database))
    assert page.split("<dialog")[0].count("<textarea") == 1 and "Add words" in page
    for word in ("draft", "intent", "encounter", "revision", "mapping", "autopilot"):
        assert not re.search(rf">[^<]*\b{word}", page, re.IGNORECASE), word


def test_paste_shows_new_known_and_undecided_words(database):
    paste(database, "lantern\nrun")
    paste(database, "lantern\nharvest\nran")
    page = html(app(database))
    assert "Last paste: 3 words, 1 new, 1 you already have" in page
    assert "already in your cards" in page
    assert "looks like a form of" in page and "Keep as a card" in page
    assert 'value="harvest"' in page and "Needs a meaning" in page


def test_keep_answers_both_sides_of_a_possible_duplicate(database):
    paste(database, "run\nran")
    web = app(database)
    with storage.connection(database) as db:
        asked = overview.decisions(db, overview.open_drafts(database))
    assert [item["word"] for item in asked] == ["ran"]
    assert web.post("/decide", base_url=BASE, headers=JSON, data={
        **form(web), "occurrence": asked[0]["id"], "action": "keep"}).status_code == 200
    assert {word: card["kind"] for word, card in cards(database).items()} == {"run": "meaning", "ran": "meaning"}
    assert "Your call" not in html(web)


def test_skip_removes_the_word_and_frees_the_other(database):
    paste(database, "run")
    paste(database, "ran")
    with storage.connection(database) as db:
        asked = next(item for item in overview.decisions(db, overview.open_drafts(database)) if item["word"] == "ran")
    overview.settle(database, asked["id"], "skip")
    assert {word: card["kind"] for word, card in cards(database).items()} == {"run": "meaning"}
    with storage.connection(database) as db:
        assert not overview.decisions(db, overview.open_drafts(database))


def test_card_saves_and_reports_a_conflict_without_losing_either_text(database):
    paste(database, "lantern")
    web, card = app(database), cards(database)["lantern"]
    first = web.post(f"/cards/{card['id']}", base_url=BASE, headers=JSON, data={
        **form(web), "revision": card["revision"], "term": "lantern", "answer": "a portable light", "example": ""})
    assert first.status_code == 200 and first.json["revision"] == card["revision"] + 1
    stale = web.post(f"/cards/{card['id']}", base_url=BASE, headers=JSON, data={
        **form(web), "revision": card["revision"], "term": "lantern", "answer": "other", "example": ""})
    assert stale.status_code == 409 and stale.json["saved"]["answer"] == "a portable light"
    assert "answer" not in stale.json["automatic"]
    assert cards(database)["lantern"]["fields"]["answer"] == "a portable light"


def test_correcting_a_misspelled_word_checks_duplicates_again(database):
    paste(database, "lantern\nharvesst")
    card = cards(database)["harvesst"]
    _, moved = overview.save_card(database, card["id"], card["revision"], dict(card["fields"], term="harvest"))
    assert moved and set(cards(database)) == {"lantern", "harvest"}
    card = cards(database)["harvest"]
    overview.save_card(database, card["id"], card["revision"], dict(card["fields"], term="lantern"))
    assert set(cards(database)) == {"lantern"}


def test_correcting_a_word_keeps_its_meaning(database):
    paste(database, "harvesst")
    write(database, "harvesst", "gathering crops")
    card = cards(database)["harvesst"]
    overview.save_card(database, card["id"], card["revision"], dict(card["fields"], term="harvest"))
    assert cards(database)["harvest"]["fields"]["answer"] == "gathering crops"


def test_changing_the_form_of_a_word_asks_only_about_other_words(database):
    paste(database, "harvest\nrun")
    write(database, "harvest", "gathering crops")
    card = cards(database)["harvest"]
    overview.save_card(database, card["id"], card["revision"], dict(card["fields"], term="harvests"))
    assert cards(database)["harvests"]["kind"] == "ready"
    assert cards(database)["harvests"]["fields"]["answer"] == "gathering crops"
    card = cards(database)["harvests"]
    overview.save_card(database, card["id"], card["revision"], dict(card["fields"], term="ran"))
    assert cards(database)["ran"]["kind"] == "related"
    with storage.connection(database) as db:
        asked = overview.decisions(db, overview.open_drafts(database))
    overview.settle(database, asked[0]["id"], "keep")
    assert cards(database)["ran"]["fields"]["answer"] == "gathering crops" and cards(database)["ran"]["kind"] == "ready"


def test_word_can_be_changed_on_the_details_page(database):
    paste(database, "harvesst")
    web, card = app(database), cards(database)["harvesst"]
    response = web.post(f"/drafts/{card['id']}", base_url=BASE, data={
        **form(web), "revision": card["revision"], "term": "harvest", "answer": "gathering crops", "action": "done"})
    assert response.status_code == 303 and cards(database)["harvest"]["kind"] == "ready"


def test_blocked_cards_share_one_plain_message(tmp_path):
    database, reader, fake = setup(tmp_path)
    overview.set_destination(database, TARGET)
    fake.notes[sorted(fake.notes)[0]]["fields"]["Expression"] = ""
    sync.refresh(database, reader)
    paste(database, "lantern\norchard")
    chosen = [(cards(database)[word]["id"], write(database, word, "a meaning")) for word in ("lantern", "orchard")]
    sender = Sender(database, reader, exports.ExportRunner(database, reader))
    sender.start(chosen, existing_deck(database))
    sender.thread.join(5)
    problems = sender.status()["problems"]
    assert len(problems) == 1 and set(problems[0]["words"]) == {"lantern", "orchard"}
    assert "unclear Anki notes" in problems[0]["reason"] and fake.creations == 0


def test_remove_and_undo(database):
    paste(database, "lantern")
    web, card = app(database), cards(database)["lantern"]
    removed = web.post(f"/cards/{card['id']}/remove", base_url=BASE, headers=JSON,
                       data={**form(web), "revision": card["revision"]})
    assert removed.status_code == 200 and not cards(database)
    assert web.post(f"/cards/{card['id']}/restore", base_url=BASE, headers=JSON,
                    data={**form(web), "revision": removed.json["revision"]}).status_code == 200
    assert "lantern" in cards(database)


def test_autopilot_fills_only_blanks_and_never_overwrites(database):
    paste(database, "lantern\nharvest\nzorp")
    write(database, "harvest", "my own words")
    model = Model(unknown=("zorp",))
    pilot = Autopilot(database, audio_runner=tts.AudioRunner(database, Voice()),
                      model=suggestions.InstalledModel(model.request))
    pilot.cycle()
    result = cards(database)
    assert result["lantern"]["fields"]["answer"] == "A small synthetic thing for tests." and result["lantern"]["kind"] == "ready"
    assert result["lantern"]["field_meta"]["answer"]["source"] == "local-model"
    assert result["harvest"]["fields"]["answer"] == "my own words"
    assert result["zorp"]["fields"]["answer"] == "" and "does not know" in str(pilot.status()["problems"])
    assert {asset["slot"] for asset in result["lantern"]["assets"]} == {"audio", "audio_meaning", "audio_example"}
    assert [asset["slot"] for asset in result["zorp"]["assets"]] == ["audio"]
    asked = len(model.asked)
    pilot.cycle()
    assert len(model.asked) == asked
    assert not storage_deliveries(database)


def storage_deliveries(database):
    with storage.connection(database) as db:
        return db.execute("SELECT count(*) FROM delivery").fetchone()[0]


def test_preferences_and_removed_audio_are_respected(database):
    paste(database, "lantern")
    overview.save_preferences(database, {"auto_audio": False, "auto_meaning": False, "meaning_language": ""})
    model = Model()
    pilot = Autopilot(database, audio_runner=tts.AudioRunner(database, Voice()),
                      model=suggestions.InstalledModel(model.request))
    pilot.cycle()
    assert not cards(database)["lantern"]["assets"] and not model.asked
    overview.save_preferences(database, {"auto_audio": True, "auto_meaning": False, "meaning_language": ""})
    pilot.cycle()
    card = cards(database)["lantern"]
    media.remove_audio(database, card["id"], card["revision"])
    overview.lock_media(database, card["id"], "audio")
    pilot.wake(retry=True)
    pilot.signal.clear()
    pilot.cycle()
    assert not cards(database)["lantern"]["assets"]
    with pytest.raises(ValueError, match="language code"):
        overview.save_preferences(database, {"auto_audio": True, "auto_meaning": True, "meaning_language": "not a code"})


def test_installed_model_is_found_and_embedding_models_are_ignored():
    assert not suggestions.InstalledModel(Model(names=()).request).available()
    assert not suggestions.InstalledModel(Model(names=("ai/mxbai-embed-large",)).request).available()
    found = suggestions.InstalledModel(Model(names=("ai/embed-fixture", "docker.io/ai/fixture:latest")).request)
    assert found.available() and found.model == "docker.io/ai/fixture:latest"

    better = "huggingface.co/unsloth/qwen3.5-9b-gguf:ud-q4_k_xl"
    assert suggestions.InstalledModel(Model(names=("ai/fixture", better)).request).model == better

    def offline(*_):
        raise ValueError("Local model unavailable.")
    assert not suggestions.InstalledModel(offline).available()


def test_one_click_approves_the_shown_cards_and_sends_them_once(tmp_path):
    database, reader, fake = setup(tmp_path, allow_media=True)
    overview.set_destination(database, TARGET)
    paste(database, "lantern\nharvest\norchard")
    revisions = {word: write(database, word, "a fixture meaning") for word in ("lantern", "harvest")}
    web = app(database, reader)
    page = html(web)
    assert "Add 2 cards to Anki" in page
    ids = {word: cards(database)[word]["id"] for word in cards(database)}
    page, response = confirm(web, [f"{ids[word]}:{revision}" for word, revision in revisions.items()])
    assert "Add 2 cards to Anki" in page and PROFILE in page and "Reading pair" in page and "New vocabulary" in page
    assert response.status_code == 303
    wait_until(lambda: "Checking Anki" not in html(web) and "Adding to Anki" not in html(web))
    assert "2 cards added to Anki" in html(web)
    assert fake.creations == 2 and set(cards(database)) == {"orchard"}


def wait_until(ready, seconds=5):
    from time import monotonic, sleep
    end = monotonic() + seconds
    while not ready():
        assert monotonic() < end, "Timed out"
        sleep(0.02)


def test_card_changed_after_display_is_not_sent(tmp_path):
    database, reader, fake = setup(tmp_path)
    overview.set_destination(database, TARGET)
    paste(database, "lantern")
    shown = write(database, "lantern", "first meaning")
    write(database, "lantern", "second meaning")
    approved, problems = overview.ready_to_send(database, [(cards(database)["lantern"]["id"], shown)], "1")
    assert not approved and "changed just now" in problems[0][1]
    assert cards(database)["lantern"]["state"] == "draft" and fake.creations == 0


def test_uncertain_outcome_is_shown_and_never_resent(tmp_path):
    database, reader, fake = setup(tmp_path)
    overview.set_destination(database, TARGET)
    paste(database, "lantern")
    revision = write(database, "lantern", "a light")
    draft_id = cards(database)["lantern"]["id"]
    fake.fail_on, fake.failure = 1, "before"
    runner = exports.ExportRunner(database, reader)
    sender = Sender(database, reader, runner, Lock())
    web = create_app(database, anki_reader=reader, export_runner=runner, sender=sender).test_client()
    sender.start([(draft_id, revision)], existing_deck(database))
    sender.thread.join(5)
    assert fake.creations == 1 and sender.status()["added"] == 0
    page = html(web)
    assert "1 card may or may not be in Anki" in page and "Nothing is sent twice" in page and "lantern" in page
    revision = drafts.list_drafts(database)[0]["revision"]
    approved, problems = overview.ready_to_send(database, [(draft_id, revision)], "1")
    assert not approved and problems
    sender.start([(draft_id, revision)], existing_deck(database))
    sender.thread.join(5)
    assert sender.status()["problems"]
    assert fake.creations == 1


def test_read_only_connection_explains_itself(tmp_path):
    database, reader, fake = setup(tmp_path, allow_writes=False)
    overview.set_destination(database, TARGET)
    paste(database, "lantern")
    write(database, "lantern", "a light")
    web = app(database, reader)
    page = html(web)
    assert "read-only" in page and "send-button" not in page
    assert web.post("/send", base_url=BASE, data=form(web)).status_code == 503


def test_connecting_anki_needs_no_typing(tmp_path):
    from delivery_fixture import DeliveryFixture
    from vocab.anki import AnkiDeliveryClient
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    paste(database, "lantern")
    reader = AnkiDeliveryClient(DeliveryFixture().exchange, allow_writes=True, allow_media=True)
    web = app(database, reader)
    assert "Connect Anki" in html(web)
    assert PROFILE in html(web, "/anki")
    page = web.post("/anki/preview", base_url=BASE, data={**form(web), "profile": PROFILE}).get_data(as_text=True)
    fields = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', page))
    for name, options in re.findall(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', page, re.S):
        chosen = re.search(r'value="([^"]*)" selected', options) or re.search(r'value="([^"]*)"', options)
        fields[name] = chosen[1]
    fields.update({name: value for name, value in re.findall(r'name="(language_\d+)"[^>]*value="([^"]*)"', page)})
    saved = web.post("/anki/mapping", base_url=BASE, data={**fields, "action": "save"})
    assert saved.status_code == 303
    with storage.connection(database) as db:
        target = overview.destination(db)["target"]
        assert target["mapping"] == {
            "term": "Expression", "answer": "Gloss", "example": "", "ipa": "", "image": "", "audio": "",
            "audio_meaning": "", "audio_example": ""}
        assert sync.latest_scan(db)["state"] == "complete"
    write(database, "lantern", "a light")
    assert "Add 1 card to Anki" in html(web)


def test_anki_going_away_keeps_words_and_says_so(tmp_path):
    from vocab.anki import AnkiReadError
    database, reader, fake = setup(tmp_path)
    paste(database, "lantern")

    def gone(payload):
        raise AnkiReadError("Anki connection failed.")
    online, reader.transport = reader.transport, gone
    pilot = Autopilot(database, reader)
    pilot.force_refresh.set()
    pilot.cycle()
    page = html(app(database, reader))
    assert "Anki isn't answering" in page.replace("&#39;", "'") and 'value="lantern"' in page
    reader.transport = online
    pilot.force_refresh.set()
    pilot.cycle()
    assert "answering" not in html(app(database, reader))


def test_unreadable_notes_are_settled_in_one_step(tmp_path):
    database, reader, fake = setup(tmp_path)
    fake.notes[sorted(fake.notes)[0]]["fields"]["Expression"] = ""
    sync.refresh(database, reader)
    web = app(database, reader)
    assert "no clear word in Anki" in html(web)
    assert web.post("/anki/notes/skip-unreadable", base_url=BASE, data=form(web)).status_code == 303
    sync.refresh(database, reader)
    assert "no clear word in Anki" not in html(web)


def test_no_deck_is_remembered_or_chosen_for_the_learner(tmp_path):
    database, reader, fake = setup(tmp_path)
    overview.set_destination(database, TARGET)
    paste(database, "lantern")
    assert cards(database)["lantern"]["target"] == DECKLESS
    card, revision = cards(database)["lantern"], write(database, "lantern", "a light")
    web = app(database, reader)
    selected = [f"{card['id']}:{revision}"]
    for choice in ({"destination": "existing"}, {"destination": "existing", "deck_id": "missing"},
                   {"destination": "existing", "deck_id": "3", "confirm_existing": "yes"},
                   {"destination": "existing", "deck_id": "1"}, {"destination": ""}):
        assert confirm(web, selected, **choice)[1].status_code == 409, choice
    drafts.approve(database, [(card["id"], revision)])
    outcome = exports.prepare(database, reader, [(card["id"], revision)])[0]
    assert outcome[1] is None and "Choose the deck" in outcome[2]
    assert fake.creations == 0 and fake.deck_creations == 0


def test_settings_save_and_reject_bad_language(database):
    web = app(database)
    good = {**form(web), "auto_audio": "yes", "meaning_language": "de", "language": "en", "policy": "historical"}
    assert web.post("/settings", base_url=BASE, data=good).status_code == 303
    with storage.connection(database) as db:
        assert overview.preferences(db) == {
            "auto_audio": True, "auto_meaning": True, "auto_image": False, "meaning_language": "de",
            "ipa_brackets": "//"}
    assert web.post("/settings", base_url=BASE, data={**good, "language": "??"}).status_code == 409
