"""Conservative surface identity and reviewed English relationship hints."""

from dataclasses import dataclass
from functools import lru_cache
import re
import unicodedata

KEY_VERSION = 1
HINT_VERSION = "english-reviewed-regular-4"

# Small offline fallback. Every relationship is review-only. Add entries only
# after checking the forms, and keep expressions separate from their verbs.
GROUPS = {
    "inflection:run (verb)": "run|runs|running|ran",
    "inflection:go (verb)": "go|goes|going|went|gone",
    "inflection:child (noun)": "child|children",
    "inflection:good (adjective)": "good|better|best",
    "inflection:well (adverb)": "well|better|best",
    "inflection:be (verb)": "be|am|is|are|was|were|been|being",
    "inflection:have (verb)": "have|has|had|having",
    "inflection:do (verb)": "do|does|did|done|doing",
    "inflection:take (verb)": "take|takes|taking|took|taken",
    "inflection:look (verb)": "look|looks|looking|looked",
    "inflection:see (verb)": "see|sees|seeing|saw|seen",
    "inflection:write (verb)": "write|writes|writing|wrote|written",
    "inflection:read (verb)": "read|reads|reading",
    "inflection:make (verb)": "make|makes|making|made",
    "inflection:bring (verb)": "bring|brings|bringing|brought",
    "inflection:buy (verb)": "buy|buys|buying|bought",
    "inflection:think (verb)": "think|thinks|thinking|thought",
    "inflection:catch (verb)": "catch|catches|catching|caught",
    "inflection:mouse (noun)": "mouse|mice",
    "inflection:person (noun)": "person|people",
    "inflection:foot (noun)": "foot|feet",
    "inflection:tooth (noun)": "tooth|teeth",
    "inflection:man (noun)": "man|men",
    "inflection:woman (noun)": "woman|women",
    "inflection:bad (adjective)": "bad|worse|worst",
    "inflection:far (adjective or adverb)": "far|farther|farthest|further|furthest",
    "expression:take off": "take off|takes off|taking off|took off|taken off",
    "expression:look up": "look up|looks up|looking up|looked up",
    "expression:give up": "give up|gives up|giving up|gave up|given up",
    "expression:put off": "put off|puts off|putting off",
    "variant:analyze/analyse": "analyze|analyse",
    "variant:color/colour": "color|colour",
    "variant:organize/organise": "organize|organise",
    "variant:center/centre": "center|centre",
    "variant:traveling/travelling": "traveling|travelling",
}

_HINTS = {}
for relationship, forms in GROUPS.items():
    for form in forms.split("|"):
        _HINTS.setdefault(form, []).append(relationship)

PARTICLES = {"away", "back", "down", "in", "off", "on", "out", "over", "through", "up"}
VOWELS = "aeiou"
# Distinct words that only look like regular forms.
UNRELATED = {"new": "news", "see": "seed", "nee": "need", "fee": "feed", "wee": "weed", "even": "evening"}


@lru_cache(maxsize=8192)
def regular_forms(base: str) -> frozenset[str]:
    """Possibly inflected spellings, without asserting part of speech or lemma."""
    # The English article cannot be inflected as a regular lexical stem.
    if base == "the" or not re.fullmatch(r"[a-z]{3,64}", base):
        return frozenset({base})
    forms = {base}
    consonant_y = base.endswith("y") and base[-2] not in VOWELS
    if consonant_y:
        forms.update((base[:-1] + "ies", base[:-1] + "ied"))
    else:
        forms.add(base + ("es" if base.endswith(("s", "x", "z", "ch", "sh")) else "s"))
        forms.add(base + ("d" if base.endswith("e") else "ed"))
    if base.endswith("ie"):
        forms.add(base[:-2] + "ying")
    elif base.endswith("e") and not base.endswith(("ee", "oe", "ye")):
        forms.add(base[:-1] + "ing")
    else:
        forms.add(base + "ing")
        # Stress and dialect determine doubling. These remain candidate forms.
        if base[-3] not in VOWELS and base[-2] in VOWELS and base[-1] not in VOWELS + "wxy":
            forms.update((base + base[-1] + "ed", base + base[-1] + "ing"))
            # One-syllable words always double, so "noted" comes from "note", not "not".
            if re.fullmatch(r"[^aeiouy]*[aeiou][^aeiouwxycs]", base):
                forms.difference_update((base + "ed", base + "ing"))
    if base.endswith("c"):
        forms.update((base + "ked", base + "king"))
    forms.discard(UNRELATED.get(base))
    return frozenset(forms)


@lru_cache(maxsize=8192)
def regular_bases(word: str) -> frozenset[str]:
    if not re.fullmatch(r"[a-z]{3,68}", word):
        return frozenset()
    candidates = {word}
    if word.endswith(("ies", "ied")):
        candidates.add(word[:-3] + "y")
    if word.endswith("s"):
        candidates.add(word[:-1])
        if word.endswith("es"):
            candidates.add(word[:-2])
    for suffix in ("ed", "ing"):
        if word.endswith(suffix):
            stem = word[:-len(suffix)]
            candidates.update((stem, stem + "e"))
            if stem.endswith("y") and suffix == "ing":
                candidates.add(stem[:-1] + "ie")
            if len(stem) >= 2 and (stem[-1] == stem[-2] or stem.endswith("ck")):
                candidates.add(stem[:-1])
    return frozenset(base for base in candidates if len(base) >= 3 and word in regular_forms(base))


def phrase_bases(key: str) -> frozenset[str]:
    words = key.split(" ")
    if len(words) > 3 or any(word not in PARTICLES for word in words[1:]):
        return frozenset()
    tail = " " + " ".join(words[1:]) if len(words) > 1 else ""
    return frozenset(base + tail for base in regular_bases(words[0]))


@lru_cache(maxsize=8192)
def related_keys(key: str, language: str) -> frozenset[str]:
    """Bounded indexed lookup candidates, including the reviewed irregular forms."""
    if language.split("-")[0] != "en":
        return frozenset()
    keys = set()
    for relationship in _HINTS.get(key, ()):
        keys.update(GROUPS[relationship].split("|"))
    for base in phrase_bases(key):
        first, separator, tail = base.partition(" ")
        keys.update(form + separator + tail for form in regular_forms(first))
    keys.discard(key)
    return frozenset(keys)


@dataclass(frozen=True)
class Identity:
    language: str
    display: str
    key: str
    hints: tuple[str, ...]
    warning: str | None = None


@lru_cache(maxsize=8192)
def normalize(raw: str, language: str = "en") -> Identity:
    language = language.strip().lower()
    if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", language):
        return Identity(language, raw, "", (), "Choose a valid study language.")
    display = unicodedata.normalize("NFC", raw.removeprefix("\ufeff"))
    display = " ".join(display.split())
    if not display:
        return Identity(language, display, "", (), "Empty vocabulary.")
    warning = None
    for char in display:
        code = ord(char)
        if (unicodedata.category(char) in ("Cf", "Cc", "Cs")
                or 0xfe00 <= code <= 0xfe0f or 0xe0100 <= code <= 0xe01ef):
            warning = "Contains an invisible or formatting character. Review the original."
            break
    if language.split("-")[0] == "en":
        key = re.sub(r"(?<=[^\W\d_])[’](?=[^\W\d_])", "'", display)
        key = re.sub(r"(?<=[^\W\d_])[‐‑](?=[^\W\d_])", "-", key)
        key = unicodedata.normalize("NFC", key.casefold())
        hints = tuple(_HINTS.get(key, ()))
    else:
        key, hints = display, ()
    return Identity(language, display, key, hints, warning)


def related(first: Identity, second: Identity) -> tuple[str, ...]:
    if first.language != second.language or first.key == second.key:
        return ()
    reviewed = tuple(sorted(set(first.hints).intersection(second.hints)))
    if reviewed or first.language.split("-")[0] != "en":
        return reviewed
    candidates = sorted(phrase_bases(first.key) & phrase_bases(second.key))
    if candidates:
        return ("possible regular inflection (candidate base: " + ", ".join(candidates) + ")",)
    return ()


def case_collision(first: str, second: str, key: str) -> bool:
    # Common ambiguous acronyms only. An all-caps pasted list remains usable.
    return (key in {"us", "it", "am", "in", "as", "no", "at", "or", "me"}
            and first != second and first.isupper() != second.isupper())
