"""Cards written by ChatGPT or Claude: request, matching, precedence and the unchanged local fallback."""

import json
import re

import pytest

from test_capture import BASE, form
from test_cards import Pictures, pilot
from test_home import JSON, Model, app, cards, database, html, paste, write  # noqa: F401
from test_images import fixture_png
from vocab import assistant, drafts, media, overview, parsing, registry, storage
from vocab.illustration import InstalledImages

HARP = {"word": "harmonica", "meaning": "A small instrument that you play by blowing.",
        "example": "He plays the harmonica.", "image_prompt": "A harmonica: a slim metal bar. It has ten holes."}


def answer(*items):
    return "Here you are:\n```json\n" + json.dumps(list(items), ensure_ascii=False) + "\n```\nEnjoy!"


def entry(word, meaning="A thing for tests.", prompt="one thing", **more):
    return {"word": word, "meaning": meaning, "example": f"I saw the {word}.", "image_prompt": prompt, **more}


def send(web, text, **more):
    return web.post("/captures", base_url=BASE, data={**form(web), "text": text, **more})


def ask(web, **data):
    response = web.post("/ask-ai", base_url=BASE, headers=JSON, data={**form(web), **data})
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def confirm(web, response, **choices):
    """Open the check page and import with the choices shown there, unless the test changes one."""
    assert "/batches/" in response.location, "This answer needed no check."
    page = html(web, response.location)
    chosen = {name: re.search(r'value="(\w+)" selected', body)[1] for name, body in
              re.findall(r'<select name="(choice-[^"]+)"(.*?)</select>', page, re.DOTALL)}
    done = web.post(response.location.split("?")[0] + "/confirm", base_url=BASE,
                    data={**form(web), **chosen, **{f"choice-item:{number[1:]}": value for number, value in choices.items()}})
    assert done.status_code == 303
    return page


def picture(database, word):  # noqa: F811
    return cards(database)[word]["field_meta"].get("image", {})


def test_a_clean_answer_makes_complete_cards_without_the_local_text_model(database):  # noqa: F811
    web = app(database)
    fields = form(web)
    text = answer(HARP, entry("put off", prompt="a"), entry("break the ice", prompt="b"),
                  entry("Big Ben", prompt="c"))
    for _ in range(2):  # A double click changes nothing.
        assert web.post("/captures", base_url=BASE, data={**fields, "text": text}).location == "/"
    model, pictures = Model(), Pictures()
    worker = pilot(database, model, pictures)
    worker.cycle()
    assert not model.asked and len(pictures.asked) == 4 and len(cards(database)) == 4
    card = cards(database)["harmonica"]
    assert card["fields"]["answer"] == HARP["meaning"] and card["fields"]["example"] == HARP["example"]
    assert card["field_meta"]["image"]["prompt"] == HARP["image_prompt"]
    drawn = next(item["prompt"] for item in pictures.asked if "harmonica" in item["prompt"])
    assert drawn == InstalledImages.PROMPT.format(HARP["image_prompt"].rstrip("."))
    assert "4 words, 4 new" in html(web) and "From ChatGPT or Claude" in html(web)
    assert storage.recent(database)[0]["raw_text"] == text


def test_json_files_are_recognized(database):  # noqa: F811
    from io import BytesIO
    web = app(database)
    response = web.post("/captures", base_url=BASE, data={
        **form(web), "mode": "lines", "file": (BytesIO(json.dumps([HARP]).encode()), "cards.json")})
    assert response.location == "/" and picture(database, "harmonica")["prompt"] == HARP["image_prompt"]


@pytest.mark.parametrize("text,words,problem", [
    (json.dumps({"cards": [entry("a"), entry("b")]}), ["a", "b"], None),
    (json.dumps([entry("a")]) + "\ncontinue\n" + json.dumps([entry("b")]), ["a", "b"], None),
    (json.dumps([entry("a"), entry("b")])[:-20], ["a"], "“b” could not be read"),
    ('[{"word": "a", "meaning": "a "big" thing"}, ' + json.dumps(entry("b")) + "]", ["b"], "“a” could not be read"),
    (json.dumps([entry("a")]).replace('"', "”"), ["a"], None),
    (json.dumps([entry("a"), {"meaning": "x"}]), ["a"], 'no "word"'),
    (json.dumps([entry("a", meaning=" ")]), [], "no meaning"),
    (json.dumps([entry("a", prompt=["x"])]), [], "must be normal text"),
    (json.dumps([entry("a", prompt="x" * 1801)]), ["a"], "longer than 1800"),
    ('{"a":' * 30_000, [], "could not be read"),
])
def test_untidy_answers_keep_every_readable_card(text, words, problem):
    assert parsing.is_answer(text)
    items, issues = parsing.parse_answer(text)
    assert [word for _, word, _ in items] == words
    assert (problem in " ".join(issues)) if problem else not issues


def test_word_lists_are_never_taken_for_an_answer(database):  # noqa: F811
    for text in ("bank (river)\nput off", 'say "hi"', "{curly}", "[a, b]"):
        assert not parsing.is_answer(text)
    web = app(database)
    refused = send(web, ask(web, text="harmonica")["text"])
    assert refused.status_code == 400 and "This is the request, not the answer" in refused.get_data(as_text=True)
    assert not cards(database)


def test_request_carries_the_master_prompt_words_hints_and_cards(database):  # noqa: F811
    paste(database, "lantern\nfreedom")
    write(database, "lantern", "My own meaning.")
    web = app(database)
    overview.save_preferences(database, {"meaning_language": "ru"})
    chosen = cards(database)["lantern"]["id"]
    result = ask(web, text="bank (side of a river)\n\nput off", card=chosen)
    assert result["count"] == 3 and result["text"].startswith(assistant.PROMPT)
    tail = result["text"].removeprefix(assistant.PROMPT)
    assert json.dumps({"id": chosen, "word": "lantern", "meaning": "My own meaning."}) in tail
    assert "bank (side of a river)\nput off" in tail and "code ru" in tail and "freedom" not in tail
    page = html(web, "/ask-ai")
    assert "lantern" in page and "freedom" in page and page.count("checked") == 2
    assert web.get("/ask-ai/prompt", base_url=BASE).get_data(as_text=True) == assistant.PROMPT
    assert web.post("/ask-ai", base_url=BASE, headers=JSON, data=form(web)).status_code == 409


def test_the_example_in_the_master_prompt_is_a_valid_answer():
    items, issues = parsing.parse_answer(assistant.PROMPT)
    assert [word for _, word, _ in items] == ["anvil"] and not issues
    assert 120 <= len(items[0][2]["image_prompt"].split()) <= 250


def test_answer_returns_to_its_cards_and_redraws_them(database):  # noqa: F811
    paste(database, "Harmonica\nlantern")
    pictures, model = Pictures(), Model()
    worker = pilot(database, model, pictures)
    worker.cycle()
    before = cards(database)
    web = app(database)
    ids = {word: before[word]["id"] for word in before}
    ask(web, card=list(ids.values()))
    text = before["Harmonica"]["fields"]
    result = send(web, answer({"id": ids["Harmonica"], "word": "harmonica", "meaning": text["answer"].upper(),
                               "example": "Another one.", "image_prompt": "a true harmonica"},
                              entry("LANTERN", "An old lamp.", "a true lantern", id=str(ids["lantern"]))))
    assert result.location == "/" and "2 cards updated" in html(web)
    after = cards(database)
    assert after["Harmonica"]["fields"] == text  # The same meaning keeps text and recordings.
    assert after["lantern"]["fields"]["answer"] == "An old lamp."  # Text from the local AI follows the picture.
    asked = len(model.asked)
    worker.cycle()
    assert len(model.asked) == asked
    assert [item["prompt"].split(". ")[0] for item in pictures.asked[-2:]] == ["a true lantern", "a true harmonica"]
    assert not any(asset["stale"] for card in cards(database).values() for asset in card["assets"])


def test_plain_words_first_and_an_answer_without_numbers(database):  # noqa: F811
    paste(database, "harmonica\nlantern")
    write(database, "lantern", "My own meaning.")
    web = app(database)
    page = confirm(web, send(web, answer(HARP, entry("lantern", "Something else."))))
    assert "Your card has another meaning: “My own meaning.”" in page
    assert picture(database, "harmonica")["prompt"] == HARP["image_prompt"]
    assert not picture(database, "lantern") and cards(database)["lantern"]["fields"]["answer"] == "My own meaning."


def test_two_meanings_of_one_word_become_two_cards(database):  # noqa: F811
    web = app(database)
    ask(web, text="bank (money)\nbank (side of a river)")
    both = answer(entry("bank", "A business that keeps money.", "a vault"),
                  entry("bank", "The land along a river.", "a grassy slope"))
    page = confirm(web, send(web, both))
    assert "two meanings" in page and "missing" not in page
    opened = {card["purpose"]: card for card in overview.open_drafts(database)}
    assert set(opened) == {"", "the land along a river"}
    assert opened[""]["field_meta"]["image"]["prompt"] == "a vault"
    second = opened["the land along a river"]
    assert second["field_meta"]["image"]["prompt"] == "a grassy slope" and second["kind"] == "ready"
    assert send(web, both).location == "/"  # The same answer again finds both cards and changes nothing.
    assert [card["revision"] for card in overview.open_drafts(database)] == [second["revision"], opened[""]["revision"]]


def test_another_meaning_never_reaches_the_card_unasked(database):  # noqa: F811
    web = app(database)
    send(web, answer(entry("bank", "A business that keeps money.", "a vault")))
    river = answer(entry("bank", "The land along a river.", "a grassy slope"))
    confirm(web, send(web, river))
    assert picture(database, "bank")["prompt"] == "a vault" and len(cards(database)) == 1
    confirm(web, send(web, river), _1="separate")
    assert len(overview.open_drafts(database)) == 2
    confirm(web, send(web, answer(entry("bank", "Rows of similar things.", "a row"))), _1="use")
    assert {card["fields"]["answer"] for card in overview.open_drafts(database)} == {
        "Rows of similar things.", "The land along a river."}


def protect(database, web, how):  # noqa: F811
    card = cards(database)["harmonica"]
    if how == "description":
        response = web.post(f"/cards/{card['id']}/picture", base_url=BASE, headers=JSON, data={
            **form(web), "revision": card["revision"], "prompt": "my harmonica"})
        assert response.get_json() == {"revision": card["revision"] + 1}
    elif how == "picture":
        digest = media.store_image(database, fixture_png())
        media.attach_asset(database, card["id"], card["revision"], "image", digest, {"source": "manual"})
    elif how == "removed":
        overview.lock_media(database, card["id"], "image")
    else:
        assert drafts.approve(database, [(card["id"], card["revision"])])[0][1] == "Approved"


@pytest.mark.parametrize("how,reason", [("description", "You wrote the picture description"), ("picture", "your own picture"),
                                        ("removed", "You removed the picture"), ("approved", "already approved")])
def test_the_learners_own_work_changes_only_when_they_say_so(database, how, reason):  # noqa: F811
    web = app(database)
    send(web, answer(HARP))
    protect(database, web, how)
    before = cards(database)["harmonica"]
    better = answer({**HARP, "image_prompt": "a better harmonica"})
    assert reason in confirm(web, send(web, better))
    assert cards(database)["harmonica"] == before
    confirm(web, send(web, better), _1="use")
    after = cards(database)["harmonica"]
    assert after["field_meta"]["image"]["prompt"] == "a better harmonica" and after["state"] == "draft"
    assert not after["assets"]
    worker = pilot(database, Model(), pictures := Pictures())
    worker.cycle()
    assert [item["prompt"].split(". ")[0] for item in pictures.asked] == ["a better harmonica"]


def test_local_ai_never_changes_an_imported_or_own_description(database):  # noqa: F811
    web = app(database)
    send(web, answer(dict(HARP, example="")))
    model, pictures = Model(), Pictures()
    worker = pilot(database, model, pictures)
    worker.cycle()
    assert len(model.asked) == 1 and cards(database)["harmonica"]["fields"]["example"]  # Only the missing sentence.
    assert picture(database, "harmonica")["prompt"] == HARP["image_prompt"]
    write(database, "harmonica", "My shorter meaning.")
    assert not any(asset["stale"] for asset in cards(database)["harmonica"]["assets"] if asset["slot"] == "image")
    for part in ("answer", "image"):
        worker.ask_again(cards(database)["harmonica"]["id"], part)
        worker.signal.clear()
        worker.cycle()
    assert len(model.asked) == 2
    first, second = pictures.asked
    assert first["prompt"] == second["prompt"] and first["seed"] != second["seed"]
    assert picture(database, "harmonica")["prompt"] == HARP["image_prompt"]


def test_own_description_comes_first_and_can_be_undone(database):  # noqa: F811
    web = app(database)
    paste(database, "lantern")
    send(web, answer(HARP))
    model, pictures = Model(), Pictures()
    worker = pilot(database, model, pictures)
    worker.cycle()

    def describe(word, text):
        card = cards(database)[word]
        drafts.describe(database, card["id"], card["revision"], text)
        worker.cycle()
        return pictures.asked[-1]["prompt"].split(". Polished")[0], picture(database, word).get("prompt_source")

    assert describe("harmonica", "my harmonica") == ("my harmonica", "manual")
    assert picture(database, "harmonica")["imported_prompt"] == HARP["image_prompt"]
    asked = len(pictures.asked)
    describe("harmonica", "")
    assert picture(database, "harmonica")["prompt"] == HARP["image_prompt"]
    assert len(pictures.asked) == asked  # The first picture is still there.
    assert describe("lantern", "my lantern") == ("my lantern", "manual")
    texts = len(model.asked)
    describe("lantern", "")
    assert len(model.asked) == texts + 1 and picture(database, "lantern")["prompt"].startswith("one lantern")
    with pytest.raises(ValueError, match="up to 1800"):
        drafts.describe(database, cards(database)["lantern"]["id"], cards(database)["lantern"]["revision"], "x" * 1801)


def test_a_description_that_changes_during_drawing_is_drawn_next(database):  # noqa: F811
    web = app(database)
    send(web, answer(HARP))
    pictures = Pictures()
    worker = pilot(database, Model(), pictures)
    request = pictures.request

    def slow(payload=None):
        if payload and len(pictures.asked) == 0:
            card = cards(database)["harmonica"]
            drafts.describe(database, card["id"], card["revision"], "a newer harmonica")
        return request(payload)

    worker.images.request = slow
    worker.cycle()
    assert [item["prompt"].split(". Polished")[0] for item in pictures.asked] == [
        HARP["image_prompt"].rstrip("."), "a newer harmonica"]
    image = next(asset for asset in cards(database)["harmonica"]["assets"] if asset["slot"] == "image")
    assert not image["stale"] and image["recipe"]["prompt"].startswith("a newer harmonica")


def test_missing_and_unexpected_words_are_reported(database):  # noqa: F811
    web = app(database)
    ask(web, text="harmonica\nlantern\nput off")
    page = confirm(web, send(web, answer(HARP, entry("trumpet"))))
    assert "2 requested words are missing:</strong> lantern, put off" in page
    assert "This word was not in your request." in page
    assert set(cards(database)) == {"harmonica"}
    assert send(web, answer(entry("lantern"), entry("Put off"))).location == "/"  # The second part.
    assert len(cards(database)) == 3
    ask(web, text="sextant\nanvil")
    confirm(web, send(web, answer(entry("sextant"), entry("anvil"), entry("trumpet"))), _3="add")
    assert "trumpet" in cards(database)
    ask(web, text="one\ntwo")
    assert send(web, answer(entry("three"), entry("four"))).location == "/"  # An answer to something else.


def test_known_similar_and_wrongly_numbered_words(database):  # noqa: F811
    paste(database, "run\nlantern\nskipped")
    with storage.connection(database) as db:
        skipped = db.execute("SELECT id FROM term WHERE key='skipped'").fetchone()[0]
    registry.set_ignored(database, skipped, True)
    write(database, "lantern", "My own meaning.")
    web = app(database)
    wrong = cards(database)["lantern"]["id"]
    assert send(web, answer(entry("ran", "To move fast.", "a runner", id=wrong), entry("skipped"))).location == "/"
    assert not picture(database, "lantern") and "ran" not in cards(database)  # The number of another card is not trusted.
    with storage.connection(database) as db:
        question = next(item for item in overview.decisions(db, overview.open_drafts(database)) if item["word"] == "ran")
    overview.settle(database, question["id"], "keep")
    assert picture(database, "ran")["prompt"] == "a runner" and cards(database)["ran"]["fields"]["answer"] == "To move fast."
    assert "skipped" not in cards(database)


def test_no_picture_and_no_description_are_different(database):  # noqa: F811
    web = app(database)
    plain = entry("lantern")
    del plain["image_prompt"]
    send(web, answer(entry("although", prompt=""), plain))
    model, pictures = Model(), Pictures()
    pilot(database, model, pictures).cycle()
    assert len(model.asked) == 1 and len(pictures.asked) == 1  # The local AI describes only the lantern.
    assert {asset["slot"] for asset in cards(database)["although"]["assets"]} == {"audio", "audio_meaning", "audio_example"}


def test_a_hundred_words_are_checked_and_imported_quickly(database):  # noqa: F811
    from time import perf_counter
    web = app(database)
    words = [f"synthetic {number}" for number in range(100)]
    assert ask(web, text="\n".join(words))["count"] == 100
    started = perf_counter()
    assert send(web, answer(*(entry(word, prompt="a long description " * 20) for word in words))).location == "/"
    assert perf_counter() - started < 10 and len(cards(database)) == 100
