"""Explicit, bounded parsing of the original UTF-8 capture bytes."""

import csv
from dataclasses import dataclass
import io
import json
import re

MODES = {"lines": None, "comma": ",", "semicolon": ";", "tab": "\t",
         "csv": ",", "tsv": "\t", "anki": "\t", "ai": None}
MAX_ROWS = 20_000
MAX_CELL = 32_768
CONTEXT_FIELDS = ("sentence", "title", "url", "date", "notes")
ANKI_HEADERS = {"separator", "html", "tags", "columns", "notetype", "deck",
                "notetype column", "deck column", "tags column", "guid column"}
ANSWER_FIELDS = ("meaning", "example", "image_prompt")
MAX_PROMPT = 1800  # With the picture style about 450 tokens. The picture model was made for up to 512.
ANSWER_START = re.compile(r'\{\s*["“”]\w+["“”]\s*:')
HINT = re.compile(r"(.*\S)\s*\(([^()]+)\)")
ANKI_SEPARATORS = {"comma": ",", "semicolon": ";", "tab": "\t", "space": " ",
                   "pipe": "|", "colon": ":"}


@dataclass
class ParsedBatch:
    rows: list
    issues: list[str]
    header_notes: tuple[str, ...] = ()
    complete: bool = True


def options_for(form):
    mode = form.get("mode", "lines")
    if mode not in MODES:
        raise ValueError("Choose a supported import format.")
    options = {"language": form.get("language", "en").strip().lower(), "mode": mode}
    if mode != "lines" and form.get("literal_quotes") == "yes":
        options["literal_quotes"] = True
    if mode == "anki" or form.get("historical_anki") == "yes":
        options["historical_anki"] = True
        if form.get("historical_html") == "yes":
            options["historical_html"] = True
    if form.get("describe") == "yes" and mode != "ai" and not options.get("historical_anki"):
        options["describe"] = True
    context = {name: form.get(name, "") for name in CONTEXT_FIELDS if form.get(name, "")}
    if context:
        options["context"] = context
    if mode in ("csv", "tsv", "anki"):
        options["header"] = form.get("header") == "yes"
        columns = {}
        for name in ("term", *CONTEXT_FIELDS):
            value = form.get(f"column_{name}", "1" if name == "term" else "")
            if value:
                try:
                    index = int(value)
                except ValueError as exc:
                    raise ValueError("Column numbers must be positive integers.") from exc
                if not 1 <= index <= 200:
                    raise ValueError("Choose column numbers from 1 to 200.")
                columns[name] = index
        if "term" not in columns:
            raise ValueError("Choose the vocabulary column.")
        options["columns"] = columns
    return options


def anki_preamble(text, options):
    """Interpret the documented leading text-file headers, retaining source bytes."""
    headers = {}
    lines = text.splitlines(keepends=True)
    consumed = 0
    comments = 0
    for line in lines:
        key, separator, value = line.rstrip("\r\n").partition(":")
        name = key.removeprefix("#").casefold()
        if not key.startswith("#"):
            break
        if not separator or name not in ANKI_HEADERS:
            comments += 1
            consumed += 1
            continue
        if name in headers:
            raise ValueError(f"Repeated Anki header: {name}.")
        headers[name] = value
        consumed += 1
    delimiter = headers.get("separator", "tab")
    delimiter = ANKI_SEPARATORS.get(delimiter.strip().casefold(), delimiter)
    if delimiter not in ANKI_SEPARATORS.values():
        raise ValueError("Unsupported Anki separator. Choose another interpretation.")
    html = headers.get("html", "false").strip().casefold()
    if html not in ("true", "false"):
        raise ValueError("Anki HTML header must be true or false.")
    reserved = []
    for key in ("notetype column", "deck column", "tags column", "guid column"):
        if key in headers:
            try:
                number = int(headers[key])
            except ValueError as exc:
                raise ValueError(f"Invalid Anki {key} header.") from exc
            if not 1 <= number <= 200:
                raise ValueError(f"Invalid Anki {key} header.")
            reserved.append(number)
    if options["columns"]["term"] in reserved:
        raise ValueError("The selected vocabulary column is Anki metadata. Select another column.")
    names = headers.get("columns", "").split(delimiter) if "columns" in headers else []
    notes = [f"Detected {len(headers)} Anki header lines.",
             f"Vocabulary column {options['columns']['term']}.",
             f"HTML extraction {'enabled' if html == 'true' or options.get('historical_html') else 'disabled' }."]
    if comments:
        notes.append(f"Retained {comments} leading comment lines in the original input.")
    if names:
        notes.append("Declared columns: " + ", ".join(names))
    if reserved:
        notes.append("Metadata columns: " + ", ".join(map(str, sorted(set(reserved)))))
    return "".join(lines[consumed:]), delimiter, html == "true", consumed, tuple(notes)


def is_answer(text):
    """Whether this is JSON from an AI chat or provider. No list of words looks like that."""
    return bool(ANSWER_START.search(text))


def parse_answer(text):
    """Read every card on its own, so text around the JSON, several blocks or a cut-off end cost nothing else."""
    if '"' not in text:
        text = re.sub("[“”]", '"', text)
    decoder = json.JSONDecoder(strict=False)
    found, issues, position = [], [], 0
    while start := ANSWER_START.search(text, position):
        try:
            value, position = decoder.raw_decode(text, start.start())
        except (ValueError, RecursionError):
            following = ANSWER_START.search(text, start.end())
            position = following.start() if following else len(text)
            word = re.search(r'"word"\s*:\s*"([^"]*)"', text[start.start():position])
            issues.append((f"“{word[1][:100]}”" if word else "One card") + " could not be read. The answer was cut off "
                          "there, or a text contains a double quote.")
            continue
        lists = [part for part in value.values() if isinstance(part, list)] if "word" not in value else []
        found += [entry for part in lists for entry in part if isinstance(entry, dict)] or [value]
    items = []
    for number, value in enumerate(found, 1):
        word, card = value.get("word"), value.get("id")
        name = f"“{word.strip()[:100]}”" if isinstance(word, str) and word.strip() else f"Card {number}"
        if not isinstance(word, str) or not word.strip():
            issues.append(f'{name} has no "word", so it was left out.')
        elif any(not isinstance(value.get(field) or "", str) or len(value.get(field) or "") > MAX_CELL
                 for field in ANSWER_FIELDS):
            issues.append(f"{name} was left out. Its meaning, example and image_prompt must be normal text.")
        elif not (value.get("meaning") or "").strip():
            issues.append(f"{name} has no meaning, so it is unclear which sense the picture shows. It was left out.")
        else:
            details = {field: value[field].strip() for field in ANSWER_FIELDS if isinstance(value.get(field), str)}
            if len(details.get("image_prompt", "")) > MAX_PROMPT:
                del details["image_prompt"]
                issues.append(f"The picture description of {name} is longer than {MAX_PROMPT} characters and is not used.")
            if str(card).isascii() and str(card).isdigit() and len(str(card)) < 19:
                details["card"] = int(card)
            items.append((f"item:{number}", word.strip(), details))
    if not found and not issues:
        issues.append("No cards were found in this text.")
    return items, issues


def parse_batch(batch):
    options = json.loads(batch["options_json"])
    language = options.get("language", "en")
    context = options.get("context", {})
    mode = options.get("mode", "lines")
    try:
        text = batch["raw"].decode("utf-8-sig")
    except UnicodeError:
        return ParsedBatch([], ["Input is not valid UTF-8. Original bytes retained."], complete=False)
    if mode == "ai":
        items, issues = parse_answer(text)
        return ParsedBatch([(*item, language) for item in items], issues)
    rows, issues = [], []
    header_notes = ()
    row_offset = 0
    delimiter = MODES.get(mode)
    if mode == "anki":
        try:
            text, delimiter, html, row_offset, header_notes = anki_preamble(text, options)
        except (ValueError, KeyError) as exc:
            return ParsedBatch([], [str(exc)], complete=False)
        if html or options.get("historical_html"):
            context = dict(context, anki_html=True)

    def add(locator, value, row_context):
        if len(rows) >= MAX_ROWS:
            raise ValueError(f"Candidate limit of {MAX_ROWS} reached.")
        if len(value) > MAX_CELL:
            row_context = dict(row_context, parse_issue="Vocabulary cell exceeds the size limit.")
            issues.append(f"{locator}: vocabulary cell exceeds the size limit.")
        rows.append((locator, value, row_context, language))

    reader = None
    index = 0
    try:
        if mode == "lines":
            for index, line in enumerate(re.split(r"\r\n|\n|\r", text), 1):
                hint = HINT.fullmatch(line.strip()) if options.get("describe") else None
                if hint:
                    add(f"line:{index}", hint[1], dict(context, hint=hint[2].strip()))
                elif line.strip():
                    add(f"line:{index}", line, context)
        else:
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True,
                                quoting=csv.QUOTE_NONE if options.get("literal_quotes") else csv.QUOTE_MINIMAL)
            for index, cells in enumerate(reader, 1 + row_offset):
                if len(cells) > 200:
                    issues.append(f"Row {index}: more than 200 columns.")
                    continue
                if mode in ("csv", "tsv", "anki"):
                    if index == 1 + row_offset and options.get("header"):
                        continue
                    if not any(cell.strip() for cell in cells):
                        continue
                    columns = options["columns"]
                    row_context = dict(context)
                    for name in CONTEXT_FIELDS:
                        column = columns.get(name)
                        if column and column <= len(cells):
                            row_context[name] = cells[column - 1]
                    column = columns["term"]
                    value = cells[column - 1] if column <= len(cells) else ""
                    if not value.strip():
                        row_context["parse_issue"] = "Vocabulary column is empty or missing."
                        issues.append(f"Row {index}: vocabulary column is empty or missing.")
                    add(f"row:{index}:column:{column}", value, row_context)
                else:
                    for column, cell in enumerate(cells, 1):
                        if cell.strip():
                            add(f"row:{index}:column:{column}", cell, context)
    except (csv.Error, ValueError, KeyError) as exc:
        # A valid prefix remains usable. The full source stays in the batch.
        line = row_offset + reader.line_num if reader is not None else index
        issues.append(f"Parsing stopped at physical line {line}: {exc}. Later rows were not read.")
        return ParsedBatch(rows, issues, header_notes, complete=False)
    return ParsedBatch(rows, issues, header_notes)
