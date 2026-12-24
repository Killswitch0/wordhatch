"""Turn the voice engine's phonemes into dictionary-style IPA."""

import json
import re
import subprocess
import sys

VOWELS = "aeiouæɑɒɔəɛɜɪʊʌɚɝ"
SYMBOLS = (("ʔn", "tən"), ("ɜːɹ", "ɜː"), ("ɜː", "ɜːr"), ("ɚ", "ər"), ("ɐ", "ə"), ("ᵻ", "ɪ"), ("ɾ", "t"), ("ɹ", "r"),
           ("ɡ", "g"))
ONSETS = {"", *"bdfghjklmnprstvwzðθʃʒ", "tʃ", "dʒ", "hw", "bj", "fj", "hj", "kj", "mj", "pj", "vj", "nj",
          "bl", "br", "dr", "dw", "fl", "fr", "gl", "gr", "gw", "kl", "kr", "kw", "pl", "pr", "sk", "sl", "sm",
          "sn", "sp", "st", "sw", "tr", "tw", "θr", "θw", "ʃr", "skr", "skw", "spl", "spr", "str", "spj", "stj", "skj"}


def display(phonemes):
    """Move each stress mark to the start of its syllable, as dictionaries do."""
    text = phonemes
    for symbol, replacement in SYMBOLS:
        text = text.replace(symbol, replacement)

    def syllable(match):
        before, mark = match[1], match[2]
        cut = next(index for index in range(len(before) + 1) if before[index:] in ONSETS)
        return before[:cut] + mark + before[cut:]
    text = " ".join(re.sub(rf"([^{VOWELS}ːˈˌ ]*)([ˈˌ])", syllable, word) for word in text.split())
    # One-syllable words carry no stress mark in dictionaries.
    if len(re.findall(rf"[{VOWELS}]+", text)) == 1:
        text = text.replace("ˈ", "")
    return text


def pronounce(texts):
    """Ask the installed phonemizer in a short-lived process. Returns one IPA string per text."""
    try:
        result = subprocess.run([sys.executable, "-m", "vocab.phonetics"], input=json.dumps(texts).encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=True)
        values = json.loads(result.stdout)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise ValueError("The pronunciation could not be written.") from exc
    if not isinstance(values, list) or len(values) != len(texts):
        raise ValueError("The pronunciation could not be written.")
    return [display(value) for value in values]


if __name__ == "__main__":
    from kokoro_onnx.tokenizer import Tokenizer
    tokenizer = Tokenizer()
    json.dump([tokenizer.phonemize(text, "en-us") for text in json.load(sys.stdin)], sys.stdout)
