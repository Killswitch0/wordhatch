"""Whole cards for a template with separate fields for every part."""

import base64
import json

import pytest

from anki_fixture import PROFILE
from test_capture import BASE, form
from test_exports import setup
from test_home import JSON, Model, Voice, app, cards, database, html, paste, write  # noqa: F401
from test_images import fixture_png
from vocab import exports, illustration, media, overview, preview, storage, suggestions, sync, tts
from vocab.autopilot import Autopilot
from vocab.phonetics import display

FIELDS = ["Word", "IPA", "Sound", "Image", "Meaning", "Example", "Sound_Meaning", "Sound_Example"]
MAPPING = {"term": "Word", "ipa": "IPA", "answer": "Meaning", "example": "Example", "image": "Image",
           "audio": "Sound", "audio_meaning": "Sound_Meaning", "audio_example": "Sound_Example"}


class Pictures:
    def __init__(self):
        self.asked, self.running = [], True

    def request(self, payload=None):
        if not self.running:
            raise ValueError("The picture engine is not running.")
        if payload is None:
            return [{"title": "fixture"}]
        self.asked.append(payload)
        return {"images": [base64.b64encode(fixture_png()).decode()]}


def pilot(database, model=None, pictures=None, **options):  # noqa: F811
    model, pictures = model or Model(), pictures or Pictures()

    class Images(illustration.InstalledImages):
        def recipe(self, prompt, seed):
            return {**super().recipe(prompt, seed), "width": 2, "height": 2}

        def __call__(self, recipe):
            self.request(recipe)
            return fixture_png()
    provider = Images(pictures.request, check_seconds=0)
    return Autopilot(database, audio_runner=tts.AudioRunner(database, Voice()),
                     model=suggestions.InstalledModel(model.request), images=provider,
                     pronounce=lambda texts: [display("lˈæntɚn") for _ in texts], **options)


def test_every_part_is_found_in_a_full_note_type():
    assert overview.guess_fields({"fields": FIELDS}) == MAPPING
    assert overview.guess_fields({"fields": ["Front", "Back"]}) == {
        **dict.fromkeys(MAPPING, ""), "term": "Front", "answer": "Back"}


def test_ipa_looks_like_a_dictionary():
    assert [display(value) for value in ("lˈæntɚn", "ɹᵻlˈʌktənt", "wˈɜːld", "stɹˈɛŋθs", "tˈeɪk ˈɔf")] == [
        "ˈlæntərn", "rɪˈlʌktənt", "wɜːrld", "strɛŋθs", "ˈteɪk ˈɔf"]


def test_one_paste_prepares_every_part_once(database):  # noqa: F811
    paste(database, "lantern\nfreedom")
    model, pictures = Model(abstract=("freedom",)), Pictures()
    worker = pilot(database, model, pictures)
    worker.cycle()
    result = cards(database)
    assert result["lantern"]["fields"]["ipa"] == "/ˈlæntərn/"
    assert {asset["slot"] for asset in result["lantern"]["assets"]} == {"audio", "audio_meaning", "audio_example", "image"}
    assert {asset["slot"] for asset in result["freedom"]["assets"]} == {"audio", "audio_meaning", "audio_example"}
    assert len(model.asked) == 2 and len(pictures.asked) == 1
    worker.cycle()
    assert len(model.asked) == 2 and len(pictures.asked) == 1


def test_each_part_lands_in_its_own_field():
    draft = {"fields": {"term": "a <b>", "ipa": "/x/", "answer": "m", "example": "e"}, "assets": [
        {"slot": slot, "kind": slot.split("_")[0], "digest": str(index) * 64, "byte_count": 1,
         "format": "png" if slot == "image" else "wav"} for index, slot in enumerate(media.SLOTS)]}
    fields, attached = exports.card_fields(draft, MAPPING, FIELDS)
    assert fields["Word"] == "a &lt;b&gt;" and fields["Meaning"] == "m" and fields["Example"] == "e"
    assert fields["Sound"].startswith("[sound:") and "<img" in fields["Image"]
    assert len({fields[name] for name in ("Sound", "Sound_Meaning", "Sound_Example")}) == 3 and len(attached) == 4
    simple, attached = exports.card_fields(draft, {"term": "Front", "answer": "Back"}, ["Front", "Back"])
    assert {item["slot"] for item in attached} == {"audio", "image"} and "e" in simple["Back"]


def test_editing_a_sentence_only_redoes_its_own_recording(database):  # noqa: F811
    paste(database, "lantern")
    worker = pilot(database)
    worker.cycle()
    before = {asset["slot"]: asset["digest"] for asset in cards(database)["lantern"]["assets"]}
    card = cards(database)["lantern"]
    overview.save_card(database, card["id"], card["revision"], {**card["fields"], "example": "My own lantern."})
    assert {asset["slot"] for asset in cards(database)["lantern"]["assets"] if asset["stale"]} == {"audio_example"}
    worker.cycle()
    after = cards(database)["lantern"]
    assert after["fields"]["example"] == "My own lantern." and not any(asset["stale"] for asset in after["assets"])
    assert set(before) == {asset["slot"] for asset in after["assets"]}


def test_new_version_replaces_only_that_part_and_keeps_later_edits(database):  # noqa: F811
    paste(database, "lantern")
    worker = pilot(database)
    worker.cycle()
    old = cards(database)["lantern"]["fields"]
    worker.ask_again(cards(database)["lantern"]["id"], "example")
    worker.signal.clear()
    worker.cycle()
    new = cards(database)["lantern"]["fields"]
    assert new["example"] != old["example"] and new["answer"] == old["answer"]
    draft_id = cards(database)["lantern"]["id"]
    written = {"answer": "x", "example": "machine text", "picture": ""}
    write(database, "lantern", "typed by hand")
    suggestions.apply_card(database, draft_id, written, "m", replace={"answer": new["answer"]})
    assert cards(database)["lantern"]["fields"]["answer"] == "typed by hand"


def test_new_picture_uses_another_seed_and_failure_keeps_the_card(database):  # noqa: F811
    paste(database, "lantern")
    pictures = Pictures()
    worker = pilot(database, pictures=pictures)
    worker.cycle()
    card = cards(database)["lantern"]
    worker.ask_again(card["id"], "image")
    worker.signal.clear()
    worker.cycle()
    assert len(pictures.asked) == 2 and pictures.asked[0]["seed"] != pictures.asked[1]["seed"]
    pictures.running = False
    with pytest.raises(ValueError, match="not running"):
        worker.ask_again(card["id"], "image")
    assert any(asset["slot"] == "image" for asset in cards(database)["lantern"]["assets"])


def test_stopped_picture_engine_is_reported_and_resumes(database):  # noqa: F811
    paste(database, "lantern")
    pictures = Pictures()
    worker = pilot(database, pictures=pictures)
    assert worker.images.available()
    pictures.running = False
    worker.cycle()
    card = cards(database)["lantern"]
    assert card["kind"] == "ready" and "picture engine stopped" in worker.problem
    pictures.running = True
    worker.cycle()
    assert worker.problem is None and cards(database)["lantern"]["fields"] == card["fields"]
    assert any(asset["slot"] == "image" for asset in cards(database)["lantern"]["assets"])


def test_removed_picture_stays_removed(database):  # noqa: F811
    paste(database, "lantern")
    pictures = Pictures()
    worker = pilot(database, pictures=pictures)
    worker.cycle()
    card = cards(database)["lantern"]
    media.remove_asset(database, card["id"], card["revision"], "image")
    overview.lock_media(database, card["id"], "image")
    worker.cycle()
    assert len(pictures.asked) == 1
    assert "image" not in {asset["slot"] for asset in cards(database)["lantern"]["assets"]}


def test_example_must_contain_the_word():
    model = suggestions.InstalledModel(Model(example="Nothing to see here.").request)
    draft = {"fields": {"term": "lantern", "answer": "", "example": ""}, "purpose": "", "language": "en"}
    with pytest.raises(ValueError, match="misspelled"):
        model.write(draft)
    assert suggestions.uses("spill the beans", "He spilled the beans.") and suggestions.uses("carry", "She carried it.")
    assert not suggestions.uses("serendipity", "She found a rare book.")


def test_pictures_show_a_clear_scene_or_nothing():
    scene = suggestions.ModelRunnerProvider.scene
    card = {"shows": "action", "part": "verb", "subject": "a person taking fruit from a tree",
            "picture": "a farmer picking red apples."}
    shown = ". The picture clearly shows a person taking fruit from a tree"
    assert scene(card, "pick") == "a farmer picking red apples" + shown
    assert not scene({**card, "shows": "idea"}, "pick") and not scene({**card, "part": "adverb"}, "pick")
    assert scene({**card, "picture": ""}, "pick") == card["subject"]
    assert not scene({**card, "picture": "", "subject": ""}, "pick")
    bank = {"shows": "object", "part": "noun", "subject": "a building where people keep money",
            "picture": "a stone building with tall columns, and a sign that says 'Bank'"}
    assert scene(bank, "bank") == "a stone building with tall columns. The picture clearly shows a building where people keep money"
    assert not scene({**bank, "subject": "a sign", "picture": "an arrow pointing up"}, "bank")


def test_pictures_keep_names_and_drop_literal_idioms():
    scene = suggestions.ModelRunnerProvider.scene
    figure = {"shows": "name", "part": "noun", "subject": "Jesus, the founder of Christianity",
              "picture": "a man with a calm face"}
    assert scene(figure, "Jesus").startswith("Jesus, the founder of Christianity, a man with a calm face")
    assert scene({**figure, "subject": "a religious leader"}, "Jesus").startswith("Jesus, a man with a calm face")
    assert scene({**figure, "picture": "Jesus in a white robe"}, "jesus").startswith("Jesus in a white robe.")
    idiom = {"shows": "situation", "part": "phrase", "subject": "strangers starting a friendly talk",
             "picture": "two strangers laughing at a table, with thin ice on the pond behind them"}
    assert scene(idiom, "break the ice").startswith("two strangers laughing at a table. The picture")


def test_things_are_drawn_alone_and_by_name():
    scene = suggestions.ModelRunnerProvider.scene
    thing = {"shows": "thing", "part": "noun", "subject": "a small wind instrument",
             "picture": "a flat metal box, a row of square holes along one edge, held by a boy"}
    drawn = scene(thing, "harmonica")
    assert drawn.startswith("harmonica, a small wind instrument, a flat metal box, a row of square holes")
    assert "boy" not in drawn and drawn.endswith(suggestions.ALONE)
    # Parts may hold each other. Only people and their hands are dropped.
    lamp = scene({**thing, "subject": "a chandelier", "picture": "curved arms, each arm holding a bulb, held by a man"},
                 "chandelier")
    assert "each arm holding a bulb" in lamp and "man" not in lamp
    # Without known facts the name alone must still reach the picture engine.
    assert scene({**thing, "subject": "a harmonica", "picture": ""}, "harmonica") == f"a harmonica, {suggestions.ALONE}"


def test_definitions_are_clean():
    assert suggestions.tidy('**Meaning:** "a place for money"') == "A place for money."
    assert suggestions.tidy("My own meaning: a place for money.") == "A place for money."
    assert suggestions.style_problem("bank", "A financial institution that keeps money.") == ""
    for bad in ("A bank is a place for money.", "It means a place for money.", "Money."):
        assert suggestions.style_problem("bank", bad)


def test_poor_definition_is_corrected_once_and_typed_text_is_untouched(database):  # noqa: F811
    model = Model(meaning="A lantern is a light.")
    draft = {"fields": {"term": "lantern", "answer": "", "example": ""}, "purpose": "", "language": "en"}
    suggestions.InstalledModel(model.request).write(draft)
    assert len(model.asked) == 2 and "without using it" in model.asked[1]
    paste(database, "lantern")
    write(database, "lantern", "My own meaning: a light")
    pilot(database).cycle()
    assert cards(database)["lantern"]["fields"]["answer"] == "My own meaning: a light"


def test_picture_recipe_fits_the_installed_model():
    provider = illustration.InstalledImages(Pictures().request)
    recipe = provider.recipe("a red umbrella.", 7)
    sent = provider.payload(recipe)
    assert sent["prompt"].startswith("a red umbrella. Polished illustration") and "text" not in sent["prompt"]
    assert (sent["steps"], sent["cfg_scale"], sent["width"]) == (4, 1.0, 512) and "init_images" not in sent
    assert provider.current(recipe) and not provider.current({"canvas": "spot-1", "scheduler": "sgm_uniform"})


def test_speech_pace_differs_for_words_and_sentences():
    provider = object.__new__(tts.KokoroProvider)
    provider.version, provider.model_revision, provider.voice = "1", "fixture", "af_heart"
    draft = {"language": "en-US", "fields": {"term": "lantern"}}
    word, sentence = provider.recipe(draft), provider.recipe(draft, "The storm was loud.\nWe slept")
    phrase = provider.recipe(draft, "break the ice")
    # Slowing a single word or borrowing another style made the model add sounds that are not in the word.
    assert word["pace"] >= 1 and "style" not in word and word["text"] == "lantern"
    assert sentence["pace"] < phrase["pace"] < word["pace"] and sentence["sentence_pause"] >= 0.5
    assert not provider.current({**word, "pace": 0.85, "style": 40})
    assert sentence["text"] == "The storm was loud. We slept"
    # The word to learn keeps its pace, even as a long expression. Only longer content became a little quicker.
    long = dict(draft, fields={"term": "it is raining cats and dogs"})
    expression = provider.recipe(long)
    assert (word["pace"], phrase["pace"], expression["pace"]) == (1.1, 0.9, 0.78)
    assert provider.recipe(long, long["fields"]["term"]) == expression
    assert provider.recipe(long, "It rains very hard today.")["pace"] == sentence["pace"] == 0.80
    # A sentence recorded at the earlier pace is not out of date, so nothing is recorded again.
    assert provider.current({**sentence, "pace": 0.78})
    assert all(provider.current(recipe) for recipe in (word, phrase, sentence, expression))
    assert not provider.current({"rate": 1.0, "sentence_pause": 0.25, "clause_pause": 0.1})


def test_older_cards_are_remade_only_on_request(database, monkeypatch):  # noqa: F811
    paste(database, "lantern\nharvest")
    pictures = Pictures()
    worker = pilot(database, pictures=pictures)
    monkeypatch.setattr(suggestions, "CARD_STYLE", 1)
    monkeypatch.setitem(illustration.InstalledImages.settings, "style", "old")
    worker.cycle()
    card = cards(database)["harvest"]
    overview.save_card(database, card["id"], card["revision"], {**card["fields"], "answer": "typed by hand"})
    worker.cycle()
    monkeypatch.undo()
    before = cards(database)
    assert set(worker.outdated(before["lantern"])) == {"answer", "example", "image"}
    assert "answer" not in worker.outdated(before["harvest"])
    asked = len(pictures.asked)
    worker.cycle()
    assert len(pictures.asked) == asked
    worker.remake()
    worker.signal.clear()
    worker.cycle()
    after = cards(database)
    assert after["harvest"]["fields"]["answer"] == "typed by hand"
    assert after["lantern"]["fields"]["example"] != before["lantern"]["fields"]["example"]
    assert not any(worker.outdated(card) for card in after.values())
    assert not any(asset["stale"] for card in after.values() for asset in card["assets"])


def test_renderer_follows_anki_rules():
    fields = {"Word": "cat", "Empty": "<br>", "Sound": "[sound:a.wav]"}
    front = preview.render("{{Word}}{{Sound}}{{^Empty}}none{{/Empty}}{{#Empty}}some{{/Empty}}", fields)
    assert front == "cat[sound:a.wav]none"
    assert preview.render("{{FrontSide}}|{{text:Word}}|{{type:Word}}|{{Missing}}", fields, front) == (
        'catnone|cat|<input id="typeans" disabled>|')


def test_preview_uses_the_real_template_without_scripts(tmp_path):
    database, client, _ = setup(tmp_path)  # noqa: F811
    paste(database, "lantern")
    write(database, "lantern", "<script>alert(1)</script>")
    with storage.connection(database) as db:
        saved = json.loads(db.execute("SELECT value_json FROM settings WHERE key='card_designs'").fetchone()[0])
        draft = cards(database)["lantern"]
        target = {"note_type_id": "11", "mapping": {"term": "Expression", "answer": "Gloss"}}
        assert "11" in saved and "lantern" in preview.document(db, draft, target, "front")
        assert "<script>" not in preview.document(db, draft, target, "back")
    web = app(database, client)
    face = web.get(f"/cards/{draft['id']}/face/back", base_url=BASE)
    assert face.status_code == 200 and "default-src 'none'" in face.headers["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in face.headers["Content-Security-Policy"]
    assert web.get(f"/cards/{draft['id']}/face/other", base_url=BASE).status_code == 404


def test_upgrade_keeps_existing_recordings(tmp_path):
    import sqlite3
    from pathlib import Path
    database = tmp_path / "registry.sqlite3"  # noqa: F811
    storage.initialize(database)
    paste(database, "lantern")
    pilot(database, model=Model(names=())).cycle()
    with sqlite3.connect(database) as db:
        rows = db.execute("SELECT draft_id,slot,digest,recipe_key,provenance_json,stale FROM draft_asset").fetchall()
        assert rows
        script = (Path(storage.__file__).parents[2] / "migrations" / "011_card_audio.sql").read_text()
        db.executescript(script)
        assert db.execute("SELECT draft_id,slot,digest,recipe_key,provenance_json,stale FROM draft_asset").fetchall() == rows
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_review_actions_answer_in_json(database):  # noqa: F811
    paste(database, "lantern")
    web = app(database)
    card = cards(database)["lantern"]
    assert "Approve and next" in html(web)
    refused = web.post(f"/cards/{card['id']}/again", base_url=BASE, headers=JSON, data={**form(web), "part": "image"})
    assert refused.status_code == 409 and refused.get_json()["error"]
    approve = web.post(f"/cards/{card['id']}/approve", base_url=BASE, headers=JSON,
                       data={**form(web), "revision": card["revision"]})
    assert approve.status_code == 409


def test_chosen_note_type_is_always_checked(tmp_path):
    database, client, _ = setup(tmp_path)  # noqa: F811
    web = app(database, client)
    with storage.connection(database) as db:
        revision = sync.get_binding(db)["revision"]
    saved = web.post("/anki/mapping", base_url=BASE, data={
        **form(web), "action": "save", "profile": PROFILE, "field_11": "__exclude__", "deck_id": "1",
        "note_type_id": "11", "answer_11": "Gloss", "binding_revision": revision, "language_11": "en"})
    assert saved.status_code == 303, saved.get_data(as_text=True)
    with storage.connection(database) as db:
        assert sync.get_binding(db)["mappings"]["11"]["field"] == "Expression"
        assert overview.destination(db)["target"]["mapping"]["term"] == "Expression"
