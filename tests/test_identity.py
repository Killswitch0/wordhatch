import pytest

from vocab.identity import case_collision, normalize, related, related_keys


@pytest.mark.parametrize("first,second", [
    ("run", "ran"), ("runs", "running"), ("go", "went"), ("goes", "gone"),
    ("child", "children"), ("better", "good"), ("best", "well"),
    ("take off", "took off"), ("look up", "looked up"), ("give up", "gave up"),
    ("analyze", "analyse"), ("color", "colour"), ("organize", "organise"),
    ("center", "centre"), ("traveling", "travelling"), ("mouse", "mice"),
    ("person", "people"), ("foot", "feet"), ("tooth", "teeth"), ("man", "men"),
    ("woman", "women"), ("bad", "worse"), ("far", "further"), ("see", "saw"),
    ("write", "written"),
])
def test_attested_review_relationships(first, second):
    a, b = normalize(first), normalize(second)
    assert a.key != b.key and related(a, b) and related(a, b) == related(b, a)


@pytest.mark.parametrize("first,second", [
    ("resume", "résumé"), ("re-sign", "resign"), ("C++", "C"),
    ("take", "take off"), ("look", "look up"), ("take off", "look off"),
    ("bank", "bark"), ("light", "night"), ("record", "cord"), ("bear", "bare"),
    ("run", "ruin"), ("went", "want"), ("children", "chill"), ("good", "bad"),
    ("saw", "sew"), ("far", "fur"), ("man", "main"), ("woman", "womenfolk"),
    ("color", "collar"), ("center", "century"), ("read", "red"), ("buy", "by"),
    ("thought", "though"), ("foot", "food"), ("tooth", "smooth"),
])
def test_unrelated_surfaces_stay_distinct(first, second):
    a, b = normalize(first), normalize(second)
    assert a.key != b.key and not related(a, b) and not related(b, a)


@pytest.mark.parametrize("first,second", [
    ("walk", "walked"), ("walked", "walking"), ("walk", "walks"),
    ("box", "boxes"), ("study", "studies"), ("studied", "studying"),
    ("dance", "dancing"), ("danced", "dances"), ("stop", "stopped"),
    ("stopped", "stopping"), ("panic", "panicking"), ("die", "dying"),
    ("turn off", "turned off"), ("turn off", "turning off"),
])
def test_indexed_regular_candidates_are_symmetric(first, second):
    a, b = normalize(first), normalize(second)
    assert a.key != b.key
    assert b.key in related_keys(a.key, a.language)
    assert a.key in related_keys(b.key, b.language)
    assert related(a, b) == related(b, a)
    assert "possible regular inflection" in related(a, b)[0]


def test_regular_hints_keep_language_and_phrase_boundaries():
    assert not related(normalize("turned off"), normalize("turn on"))
    assert not related(normalize("turned off"), normalize("turn"))
    assert not related_keys("walking", "de")
    assert not related(normalize("walking", "de"), normalize("walk", "de"))
    assert not related_keys("re-sign", "en")


def test_unicode_and_language_policy():
    assert normalize("  Take\u00a0  off ").key == "take off"
    assert normalize("\ufeffCafe\u0301").key == "café"
    assert normalize("It’s").key == "it's"
    assert normalize("re‑sign").key == "re-sign"
    assert normalize("co\u200boperate").warning
    assert normalize("a\ufe0f").warning
    assert normalize("  ").warning
    assert normalize("x", "").warning
    assert normalize("I", "tr").key != normalize("ı", "tr").key
    assert normalize("Straße", "de").key != normalize("Strasse", "de").key
    assert not related(normalize("went"), normalize("go", "de"))
    assert case_collision("US", "us", "us")
    assert not case_collision("BANK", "bank", "bank")


@pytest.mark.parametrize("first,second", [
    ("the", "thing"), ("new", "news"), ("see", "seed"), ("nee", "need"), ("even", "evening"),
    ("not", "noted"), ("car", "caring"), ("star", "stared"), ("hop", "hoping"), ("win", "wined"),
])
def test_reviewed_false_regular_pairs_are_not_related(first, second):
    from vocab.identity import related, related_keys
    a, b = normalize(first), normalize(second)
    assert second not in related_keys(first, "en")
    assert first not in related_keys(second, "en")
    assert not related(a, b) and not related(b, a)


@pytest.mark.parametrize("first,second", [("cat", "cats"), ("box", "boxes"), ("use", "using"), ("die", "dying"),
                                          ("stop", "stopped"), ("plan", "planning"), ("bus", "bused"),
                                          ("visit", "visited"), ("need", "needed"), ("agree", "agreed"),
                                          ("hope", "hoping"), ("note", "noted")])
def test_short_genuine_regular_forms_remain_related(first, second):
    from vocab.identity import related, related_keys
    assert second in related_keys(first, "en")
    assert first in related_keys(second, "en")
    assert related(normalize(first), normalize(second))
