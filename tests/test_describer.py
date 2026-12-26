"""Descriptions from Claude Code or Codex: the exchange, restarts, failures and what stays untouched."""

from concurrent.futures import ThreadPoolExecutor
import json
import re

import pytest

from test_automatic import Night, anki, no_pauses  # noqa: F401
from test_automatic import database as anki_database  # noqa: F401
from test_capture import BASE, form
from test_cards import Pictures, pilot
from test_home import Model, cards, database, html, write  # noqa: F401
from vocab import describer, drafts, overview, registry, storage
from vocab.web import create_app

CLI = {"X-Vocabulary-Capture": "cli", "X-Vocabulary-Assistants": "claude"}
BOTH = {**CLI, "X-Vocabulary-Assistants": "claude codex"}


class Desk:
    """The app, its background work and the loop of ./vocab, one step at a time."""

    def __init__(self, path):
        self.database, self.model, self.pictures = path, Model(), Pictures()
        self.start()

    def start(self):
        self.pilot = pilot(self.database, self.model, self.pictures)
        self.web = create_app(self.database, autopilot=self.pilot).test_client()

    def paste(self, text, **more):
        response = self.web.post("/captures", base_url=BASE, data={
            **form(self.web), "text": text, "describe_offered": "yes", "describe": "yes", **more})
        registry.process_pending(self.database)
        return response

    def next(self, worker="1"):
        return ask(self.web, worker)

    def reply(self, identifier, text, kind="answer"):
        assert self.web.post(f"/describe/{identifier}/{kind}", base_url=BASE, headers=CLI, data=text).status_code == 204

    def draw(self):
        self.pilot.signal.clear()
        self.pilot.cycle()

    def status(self):
        return describer.status(self.database)


def ask(web, worker="1"):
    """(number, the listed cards) of the next request, or None."""
    response = web.post("/describe/next", base_url=BASE, headers={**CLI, "X-Vocabulary-Worker": worker})
    if response.status_code == 204:
        return None
    lines = response.get_data(as_text=True).split("## My list")[1].splitlines()
    return response.headers["X-Vocabulary-Request"], [json.loads(line) for line in lines if line.startswith("{")]


def answer(asked, **changes):
    return "```json\n" + json.dumps([{
        "id": item["id"], "word": item["word"].split(" (")[0], "meaning": item.get("meaning", f"Sense of {item['word']}."),
        "example": "One sentence.", "image_prompt": f"a true {item['word']}", **changes} for item in asked]) + "\n```"


@pytest.fixture
def desk(database):  # noqa: F811
    return Desk(database)


def test_from_paste_to_pictures_without_another_click(desk):
    assert desk.paste("harmonica\nput off").location == "/"
    desk.draw()
    assert not desk.model.asked and not desk.pictures.asked  # The local AI waits for Claude.
    assert not desk.pilot.ready() and "Waiting for AI descriptions · 2 to go" in html(desk.web)
    number, asked = desk.next()
    assert [item["word"] for item in asked] == ["harmonica", "put off"]
    desk.reply(number, answer(asked))
    assert desk.pilot.signal.is_set() and desk.next() is None
    desk.draw()
    assert not desk.model.asked and len(desk.pictures.asked) == 2 and len(desk.pilot.ready()) == 2
    picture = cards(desk.database)["harmonica"]["field_meta"]["image"]
    assert (picture["prompt"], picture["prompt_source"]) == ("a true harmonica", "external")
    assert "Completed. Last paste: 2 words, 2 new" in html(desk.web)


def test_the_box_appears_with_claude_and_remembers_the_choice(desk):
    assert 'name="describe"' not in html(desk.web)
    assert desk.next() is None
    assert re.search(r'name="describe" value="yes" checked', html(desk.web))
    desk.paste("harmonica", describe="")
    assert desk.next() is None
    assert 'name="describe" value="yes">' in html(desk.web)
    desk.draw()
    assert len(desk.model.asked) == 1  # Without Claude everything works as before.


def asks_for(desk, headers=BOTH):
    return desk.web.post("/describe/next", base_url=BASE, headers=headers).headers.get("X-Vocabulary-Assistant")


def test_the_learner_chooses_between_claude_and_codex(desk):
    asks_for(desk)
    page = html(desk.web)
    assert '<option value="" selected>Choose one' in page
    assert '<option value="claude">Claude' in page and '<option value="codex">Codex' in page
    desk.paste("harmonica", assistant="codex")
    assert asks_for(desk) == "codex"
    assert '<option value="codex" selected>' in html(desk.web) and '<option value="codex" selected>' in html(desk.web, "/ask-ai")
    assert asks_for(desk, CLI) is None  # Codex was removed from the computer. Claude does not take over by itself.
    page = html(desk.web)
    assert "1 card waits for Codex, which is not connected" in page and "Use Claude instead" in page
    assert '<option value="codex" selected>Codex (not connected)' in page and '<option value="claude">Claude</option>' in page
    desk.web.post("/describe/restart", base_url=BASE, data={**form(desk.web), "action": "claude"})
    assert asks_for(desk, CLI) == "claude"


@pytest.mark.parametrize("name", ["claude", "codex"])
def test_two_assistants_without_a_choice_wait_and_the_page_asks_once(desk, name):
    asks_for(desk)
    desk.paste("harmonica", assistant="")
    desk.draw()
    assert asks_for(desk) is None and not desk.model.asked  # Nothing is sent, and the word is saved.
    page = html(desk.web)
    assert "1 card waits for your choice: Claude and Codex are connected" in page
    assert ">Use Claude</button>" in page and ">Use Codex</button>" in page and "Try again now" not in page
    settings = html(desk.web, "/settings")
    assert '<option value="" selected>Choose one' in settings
    assert desk.web.post("/settings", base_url=BASE, data={**form(desk.web), "language": "en", "writer": "",
                                                           "policy": "historical"}).status_code == 303
    assert asks_for(desk) is None  # Saving other settings decides nothing.
    desk.web.post("/describe/restart", base_url=BASE, data={**form(desk.web), "action": name})
    assert asks_for(desk) == name
    page = html(desk.web)
    assert "Choose one" not in page and f'<option value="{name}" selected>' in page


def test_one_installed_assistant_needs_no_choice_and_stays_chosen(desk):
    asks_for(desk, {**CLI, "X-Vocabulary-Assistants": "codex other"})
    page = html(desk.web)
    assert "picture descriptions from Codex" in page and 'name="assistant"' not in page
    desk.paste("harmonica")
    assert asks_for(desk, {**CLI, "X-Vocabulary-Assistants": "codex"}) == "codex"
    assert asks_for(desk) == "codex"  # Claude was installed later and is only offered.
    assert asks_for(desk, {**CLI, "X-Vocabulary-Assistants": ""}) is None
    assert "picture descriptions from Codex (not connected)" in html(desk.web)
    desk.paste("lantern")
    desk.draw()
    assert not desk.model.asked  # The local AI does not take over silently either.


@pytest.mark.parametrize("how", ["button", "paste"])
def test_the_other_assistant_takes_over_at_once_when_the_learner_says_so(desk, how):
    desk.paste("harmonica", assistant="claude")
    old = desk.web.post("/describe/next", base_url=BASE, headers=BOTH).headers["X-Vocabulary-Request"]
    desk.reply(old, "Usage limit reached", "failed")
    page = html(desk.web)
    assert "Claude gave no answer: “Usage limit reached”" in page and "Use Codex instead" in page
    assert asks_for(desk) is None  # It never changes to the other company by itself.
    if how == "button":
        desk.web.post("/describe/restart", base_url=BASE, data={**form(desk.web), "action": "codex"})
    else:
        desk.paste("lantern", assistant="codex")
    response = desk.web.post("/describe/next", base_url=BASE, headers=BOTH)
    assert response.headers["X-Vocabulary-Assistant"] == "codex"
    assert '"word": "harmonica"' in response.get_data(as_text=True)


def test_only_the_loop_may_ask_and_answer(desk):
    for path in ("next", "assistants", "0b0f5a7e-6c0c-4a43-9b51-0d1c53a0a111/answer", "0b0f5a7e-6c0c-4a43-9b51-0d1c53a0a111/failed"):
        assert desk.web.post(f"/describe/{path}", base_url=BASE).status_code == 403
        assert desk.web.post(f"/describe/{path}", base_url=BASE,
                             headers={**CLI, "Origin": "http://127.0.0.1:8787"}).status_code == 403


def test_long_and_parallel_pastes_come_in_parts_and_never_mix(desk):
    desk.paste("\n".join(f"first {number}" for number in range(8)))
    desk.paste("\n".join(f"second {number}" for number in range(8)))
    number, asked = desk.next()
    assert len(asked) == describer.CHUNK
    desk.reply(number, answer(asked[::-1]))
    desk.reply(number, answer(asked, image_prompt="a late copy"))  # Sent twice: nothing happens.
    assert desk.status()["waiting"] == 6
    number, asked = desk.next()
    desk.reply(number, answer(asked))
    opened = cards(desk.database)
    assert len(opened) == 16 and all(card["field_meta"]["image"]["prompt"] == f"a true {word}" for word, card in opened.items())


def test_an_answer_to_an_older_request_or_about_other_words_changes_nothing(desk):
    desk.paste("harmonica")
    old, asked = desk.next()
    new, _ = desk.next()
    desk.reply(old, answer(asked))
    assert desk.status()["waiting"] == 1
    desk.reply(new, answer([{"id": 999, "word": "trumpet"}]))
    assert set(cards(desk.database)) == {"harmonica"} and desk.status()["waiting"] == 1


def saved(desk):
    with storage.connection(desk.database) as db:
        return [dict(row) for row in db.execute("SELECT * FROM batch WHERE json_extract(options_json,'$.asked') IS NOT NULL")]


def test_a_long_list_is_written_side_by_side_and_becomes_one_file(desk):
    words = [f"word {number}" for number in range(33)] + ["bank (money)", "bank (side of a river)"]
    desk.paste("\n".join(words))
    first, second, third = (desk.next(worker) for worker in "123")
    asked = [item["id"] for part in (first, second, third) for item in part[1]]
    assert len(asked) == len(set(asked)) == 3 * describer.CHUNK
    desk.reply(second[0], answer(second[1]))
    desk.start()  # The app restarts. Nothing finished or running is lost.
    last = desk.next("2")
    assert [item["word"] for item in last[1]] == words[30:] and desk.next("4") is None
    desk.reply(last[0], answer(last[1]))
    desk.reply(third[0], answer(third[1][:4]))  # Cut off. Only the rest is asked for again.
    desk.draw()
    assert not desk.pictures.asked and "14 to go" not in html(desk.web) and "16 to go, 19 finished" in html(desk.web)
    again = desk.next("3")
    assert again[1] == third[1][4:]
    desk.reply(again[0], answer(again[1]))
    desk.reply(first[0], answer(first[1]))
    batch, = saved(desk)  # The parts are gone.
    final = json.loads(batch["raw"])
    assert [item["word"] for item in final] == words[:33] + ["bank", "bank"]
    assert len({item["id"] for item in final}) == 35 and final[34]["image_prompt"] == "a true bank (side of a river)"
    page = html(desk.web)
    assert "Needs attention." not in page and f"/batches/{batch['id']}/original" in page
    assert "descriptions-" in desk.web.get(f"/batches/{batch['id']}/original", base_url=BASE).headers["Content-Disposition"]
    assert not desk.status()["waiting"] and desk.next() is None
    with storage.connection(desk.database) as db:
        prompts = [row[0] for row in db.execute("SELECT json_extract(field_meta_json,'$.image.prompt') FROM draft ORDER BY id")]
    assert prompts == [f"a true {word}" for word in words]


def test_writers_that_really_run_at_once_lose_and_repeat_nothing(desk):
    words = [f"word {number}" for number in range(60)]
    desk.paste("\n".join(words))

    def write_all(worker):
        web, seen = desk.web.application.test_client(), []
        while work := ask(web, worker):
            seen += [item["word"] for item in work[1]]
            assert web.post(f"/describe/{work[0]}/answer", base_url=BASE, headers=CLI, data=answer(work[1])).status_code == 204
        return seen

    with ThreadPoolExecutor(3) as pool:
        asked = [word for seen in pool.map(write_all, "123") for word in seen]
    assert sorted(asked) == sorted(words)
    batch, = saved(desk)
    assert [item["word"] for item in json.loads(batch["raw"])] == words
    assert not desk.status()["waiting"] and len(cards(desk.database)) == 60


def test_a_list_starts_only_after_it_is_sorted(desk):
    desk.paste("harmonica")
    desk.web.post("/captures", base_url=BASE, data={
        **form(desk.web), "text": "lantern", "describe_offered": "yes", "describe": "yes"})
    assert desk.next() is None
    registry.process_pending(desk.database)
    assert len(desk.next()[1]) == 2


def test_one_limit_for_three_requests_is_one_failure_and_finished_parts_are_used(desk):
    desk.paste("\n".join(f"word {number}" for number in range(30)))
    parts = [desk.next(worker) for worker in "123"]
    desk.reply(parts[0][0], answer(parts[0][1]))
    for number, _ in parts[1:]:
        desk.reply(number, "Usage limit reached", "failed")
    with storage.connection(desk.database) as db:
        assert describer.load(db)["failures"] == 1
    page = html(desk.web)
    assert "Usage limit reached" in page and "10 finished descriptions are saved" in page and desk.next() is None
    desk.web.post("/describe/restart", base_url=BASE, data={**form(desk.web), "action": "local"})
    assert len(json.loads(saved(desk)[0]["raw"])) == 10 and not desk.status()["waiting"]
    desk.draw()
    assert len(desk.model.asked) == 20


def test_words_of_a_silent_writer_go_to_another_one(desk, monkeypatch):
    desk.paste("harmonica")
    old, asked = desk.next("3")
    assert desk.next("1") is None
    monkeypatch.setattr(describer, "PATIENCE", -1)
    desk.next("3")
    assert desk.next("1")[1] == asked
    desk.reply(old, answer(asked))
    assert desk.status()["waiting"] == 1


@pytest.mark.parametrize("stop", ["saved", "imported"])
def test_a_restart_uses_the_saved_answer_instead_of_asking_again(desk, monkeypatch, stop):
    desk.paste("harmonica\nlantern")
    number, asked = desk.next()
    with monkeypatch.context() as patch:
        if stop == "saved":
            patch.setattr(describer, "settle", lambda database: None)
        else:
            patch.setattr(describer.registry, "process_pending", lambda database: 1 / 0)
        try:
            describer.receive(desk.database, number, answer(asked).encode())
        except ZeroDivisionError:
            pass
    desk.start()
    assert desk.next() is None
    state = desk.status()
    assert not (state["waiting"] or state["reason"] or state["answer"] or state["left"])
    assert {card["field_meta"]["image"]["prompt"] for card in cards(desk.database).values()} == {
        "a true harmonica", "a true lantern"}


def test_a_restart_while_claude_writes_still_accepts_the_answer(desk):
    desk.paste("harmonica")
    number, asked = desk.next()
    desk.start()
    desk.reply(number, answer(asked))
    assert not desk.status()["waiting"]


def test_a_broken_answer_is_kept_and_only_its_missing_words_are_asked_again(desk):
    desk.paste("harmonica\nlantern")
    number, asked = desk.next()
    whole = answer(asked)
    desk.reply(number, whole[:whole.index('"One sentence."', whole.index("lantern"))])
    assert desk.status()["done"] == 1 and "image" not in cards(desk.database)["harmonica"]["field_meta"]
    for text in ("Sorry, I can't.", answer(asked[1:], image_prompt="x" * 1801)):
        number, left = desk.next()
        assert [item["word"] for item in left] == ["lantern"]
        desk.reply(number, text)
    assert desk.next() is None
    assert cards(desk.database)["harmonica"]["field_meta"]["image"]["prompt"] == "a true harmonica"
    page = html(desk.web)
    assert "Needs attention." in page and "No usable description for lantern" in page
    link = re.search(r'href="(/batches/\d+)">See the last answer', page)[1]
    assert "longer than 1800" in html(desk.web, link)
    assert b"x" * 1801 in desk.web.get(link + "/original", base_url=BASE).data
    desk.web.post("/describe/restart", base_url=BASE, data={**form(desk.web), "action": "again"})
    number, left = desk.next()
    desk.reply(number, answer(left))
    assert "Needs attention." not in html(desk.web)


def test_a_failing_claude_is_tried_again_later_and_then_the_learner_decides(desk, monkeypatch):
    monkeypatch.setattr(describer, "PAUSES", (3600,))
    desk.paste("harmonica")
    desk.reply(desk.next()[0], "Usage limit\nreached", "failed")
    assert desk.next() is None
    page = html(desk.web)
    assert "“Usage limit reached” The app tries again by itself." in page
    with storage.connection(desk.database) as db:
        storage.set_setting(db, describer.KEY, {**describer.load(db), "retry_at": storage.now()})
    desk.reply(desk.next()[0], "Usage limit reached", "failed")
    assert desk.next() is None and "No usable description for harmonica" in html(desk.web)
    desk.draw()
    assert not desk.model.asked
    desk.web.post("/describe/restart", base_url=BASE, data={**form(desk.web), "action": "local"})
    desk.draw()
    assert len(desk.model.asked) == 1 and len(desk.pictures.asked) == 1


def connect(desk, names):
    headers = {"X-Vocabulary-Capture": "cli", "X-Vocabulary-Assistants": names}
    assert desk.web.post("/describe/assistants", base_url=BASE, headers=headers).status_code == 204


def test_the_page_knows_the_assistants_before_the_first_request(desk):
    connect(desk, "claude other ")
    assert "picture descriptions from Claude" in html(desk.web)
    connect(desk, "")
    assert "The local AI on this computer writes" in html(desk.web) and 'name="describe"' not in html(desk.web)
    desk.model.names = ()
    desk.start()
    connect(desk, "")
    assert "No AI is connected" in html(desk.web) and "./vocab setup offline" in html(desk.web, "/settings")


def terminal(desk, text, identifier):
    return desk.web.post("/api/capture", base_url=BASE, headers=CLI,
                         json={"request_id": identifier, "text": text, "language": "en"}).status_code


def test_words_from_the_terminal_go_to_the_same_assistant(desk):
    first, second = "0b0f5a7e-6c0c-4a43-9b51-0d1c53a0a111", "0b0f5a7e-6c0c-4a43-9b51-0d1c53a0a222"
    connect(desk, "claude")
    assert terminal(desk, "harmonica", first) == 201
    registry.process_pending(desk.database)
    desk.draw()
    assert not desk.model.asked and [item["word"] for item in desk.next()[1]] == ["harmonica"]
    settings(desk, "local")
    assert terminal(desk, "harmonica", first) == 201  # A retry is still the same request.
    assert terminal(desk, "lantern", second) == 201
    registry.process_pending(desk.database)
    desk.draw()
    assert desk.next() is None and len(desk.model.asked) == 2


def settings(desk, writer):
    data = {**form(desk.web), "language": "en", "policy": "historical", "auto_image": "yes", "writer": writer}
    return desk.web.post("/settings", base_url=BASE, data=data).status_code


def test_settings_choose_who_writes_the_cards(desk):
    connect(desk, "claude codex")
    assert '<option value="" selected>Choose one</option>' in html(desk.web, "/settings")
    assert settings(desk, "codex") == 303
    assert '<option value="codex" selected>Codex</option>' in html(desk.web, "/settings")
    desk.paste("harmonica", assistant="codex")
    assert settings(desk, "local") == 303  # Waiting words are not sent out after this.
    assert desk.next() is None and not desk.status()["waiting"]
    assert '<option value="local" selected>Local AI</option>' in html(desk.web, "/settings")
    assert 'name="describe" value="yes">' in html(desk.web)
    assert settings(desk, "none") == 303
    desk.paste("lantern", describe="")
    desk.draw()
    assert not desk.model.asked
    assert settings(desk, "someone") == 409


def test_saving_other_settings_keeps_the_default_open(desk):
    connect(desk, "")
    assert settings(desk, "local") == 303  # The page shows this without any assistant.
    connect(desk, "claude")
    assert "value=\"claude\" selected" in html(desk.web, "/settings")


def test_without_a_local_model_no_button_promises_one(desk):
    assert 'data-again="answer"' in html(desk.web) and 'data-again="example"' in html(desk.web)
    desk.model.names = ()
    desk.start()
    desk.paste("harmonica")
    for _ in range(describer.TRIES):
        desk.reply(desk.next()[0], "Sorry, I can't.")
    page = html(desk.web)
    assert "Continue without AI" in page and "Use the local AI" not in page
    assert 'data-again="answer"' not in page and 'data-again="example"' not in page
    assert 'data-again="image"' in page
    desk.web.post("/describe/restart", base_url=BASE, data={**form(desk.web), "action": "local"})
    assert "Needs attention." not in html(desk.web) and not desk.model.asked


def test_hints_choose_the_sense_and_two_hints_make_two_cards(desk):
    desk.paste("bank (money)\nbank (side of a river)\nput off")
    number, asked = desk.next()
    assert [item["word"] for item in asked] == ["bank (money)", "bank (side of a river)", "put off"]
    desk.reply(number, answer(asked))
    opened = {card["field_meta"]["image"]["prompt"]: card for card in overview.open_drafts(desk.database)}
    assert set(opened) == {"a true bank (money)", "a true bank (side of a river)", "a true put off"}
    assert {card["fields"]["term"] for card in opened.values()} == {"bank", "put off"}
    assert opened["a true bank (side of a river)"]["purpose"] == "side of a river"


def test_a_glossary_meaning_decides_the_sense(desk):
    from vocab import glossary
    glossary.import_glossary(desk.database, b"term\tanswer\nbank\tthe land along a river\n", "fixture.tsv", "en")
    desk.paste("bank")
    number, asked = desk.next()  # Even before the background work has filled it in.
    assert asked[0]["meaning"] == "the land along a river"
    desk.reply(number, answer(asked))
    assert cards(desk.database)["bank"]["fields"]["answer"] == "the land along a river"


def test_known_and_removed_words_are_left_alone(desk):
    desk.paste("harmonica")
    number, asked = desk.next()
    desk.reply(number, answer(asked))
    desk.paste("harmonica\nlantern\ntrumpet")
    number, asked = desk.next()
    assert [item["word"] for item in asked] == ["lantern", "trumpet"]
    card = cards(desk.database)["lantern"]
    drafts.reject(desk.database, card["id"], card["revision"])
    write(desk.database, "trumpet", "My own meaning.")
    desk.reply(number, answer(asked, meaning="Something else."))
    assert set(cards(desk.database)) == {"harmonica", "trumpet"} and not desk.status()["waiting"]
    assert cards(desk.database)["trumpet"]["fields"]["answer"] == "My own meaning."
    assert "Your call" not in html(desk.web)


def test_a_word_kept_or_corrected_later_is_described_too(desk):
    desk.paste("run\nran")
    with storage.connection(desk.database) as db:
        question = overview.decisions(db, overview.open_drafts(desk.database))[0]
    overview.settle(desk.database, question["id"], "keep")
    number, asked = desk.next()
    assert sorted(item["word"] for item in asked) == ["ran", "run"]
    desk.paste("harmonnica")
    card = cards(desk.database)["harmonnica"]
    overview.save_card(desk.database, card["id"], card["revision"], dict(card["fields"], term="harmonica"))
    assert "harmonica" not in [item["word"] for item in desk.next()[1]]  # The first list is finished first.
    desk.reply(desk.next()[0], answer(asked))
    assert [item["word"] for item in desk.next()[1]] == ["harmonica"]


def test_existing_cards_get_descriptions_without_copying(desk):
    desk.paste("harmonica\nlantern", describe="")
    desk.draw()
    before = cards(desk.database)
    drafts.approve(desk.database, [(before["lantern"]["id"], before["lantern"]["revision"])])
    assert "Generate descriptions" not in html(desk.web, "/ask-ai")
    desk.next()
    assert "Generate descriptions" in html(desk.web, "/ask-ai")
    ticked = {**form(desk.web), "card": [card["id"] for card in before.values()]}
    assert desk.web.post("/describe/cards", base_url=BASE, data=ticked).status_code == 303
    number, asked = desk.next()
    assert [item["word"] for item in asked] == ["harmonica"]  # The approved card stays.
    desk.reply(number, answer(asked))
    desk.draw()
    after = cards(desk.database)["harmonica"]
    assert after["fields"] == before["harmonica"]["fields"] and after["field_meta"]["image"]["prompt"] == "a true harmonica"
    assert desk.pictures.asked[-1]["prompt"].startswith("a true harmonica")


def test_automatic_export_waits_for_claude(anki_database, anki):  # noqa: F811
    night = Night(anki_database, anki)
    asked_for = {"describe": "yes", "automatic": "yes"}
    response = night.web.post("/captures", base_url=BASE, data={**form(night.web), "text": "lantern\norchard", **asked_for})
    registry.process_pending(anki_database)
    night.confirm(response.location)
    for _ in range(3):
        night.round()
    assert night.record()["state"] == "armed" and not night.words() and not night.model.asked
    number, asked = ask(night.web)
    night.web.post(f"/describe/{number}/answer", base_url=BASE, headers=CLI, data=answer(asked))
    assert night.finish()["state"] == "done" and night.words() == ["lantern", "orchard"]


def test_automatic_export_does_not_wait_for_words_that_claude_could_not_describe(anki_database, anki):  # noqa: F811
    night = Night(anki_database, anki)
    response = night.web.post("/captures", base_url=BASE, data={
        **form(night.web), "text": "lantern\norchard", "describe": "yes", "automatic": "yes"})
    registry.process_pending(anki_database)
    night.confirm(response.location)
    number, asked = ask(night.web)
    night.web.post(f"/describe/{number}/answer", base_url=BASE, headers=CLI, data=answer(asked[:1]))
    for _ in range(describer.TRIES - 1):
        night.web.post(f"/describe/{ask(night.web)[0]}/answer", base_url=BASE, headers=CLI, data="No.")
    record = night.finish()
    assert night.words() == ["lantern"]
    assert record["summary"]["failed"] == [
        {"reason": "Could not be finished: no description.", "words": ["orchard"]}]
