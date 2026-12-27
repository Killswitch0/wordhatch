"""Show a card with the learner's own Anki templates and styling, before anything is sent."""

from html import escape
import json
import re

from . import exports

TAG = re.compile(r"{{\s*(.*?)\s*}}", re.S)
SECTION = re.compile(r"{{\s*([#^])\s*([^}]+?)\s*}}(.*?){{\s*/\s*\2\s*}}", re.S)
SOUND = re.compile(r"\[sound:([^\]]+)\]")
FALLBACK = {"css": ".card{font:20px/1.5 arial;text-align:center}",
            "templates": [{"front": "{{Word}}", "back": "{{FrontSide}}<hr id=answer>{{Meaning}}"}]}
FALLBACK_FIELDS = {"term": "Word", "answer": "Meaning"}
NO_DECK = "Deck name"  # The deck is chosen at the export, so an open card has none yet.


def design(db, note_type_id):
    row = db.execute("SELECT value_json FROM settings WHERE key='card_designs'").fetchone()
    return json.loads(row[0]).get(note_type_id) if row else None


def deck_name(db, draft):
    row = db.execute("""SELECT json_extract(snapshot_json,'$.deck.name') FROM delivery
                        WHERE draft_id=? AND state='confirmed' ORDER BY id DESC LIMIT 1""", (draft["id"],)).fetchone()
    return row[0] if row else NO_DECK


def render(template, fields, front=""):
    present = {name for name, value in fields.items() if re.sub(r"<(?!img)[^>]*>|&nbsp;|\s", "", value)}
    previous = None
    while previous != template:
        previous = template
        template = SECTION.sub(lambda match: match[3] if (match[2] in present) == (match[1] == "#") else "", template)

    def value(match):
        name = match[1]
        if name == "FrontSide":
            return SOUND.sub("", front)
        *filters, name = [part.strip() for part in name.split(":")]
        if "type" in filters:
            return '<input id="typeans" disabled>'
        text = fields.get(name, "")
        return re.sub(r"<[^>]*>", "", text) if "text" in filters else text
    return TAG.sub(value, template)


def document(db, draft, target, side):
    """Return a complete page. Scripts in templates never run here."""
    chosen = design(db, target.get("note_type_id")) if target else None
    mapping = target["mapping"] if chosen else FALLBACK_FIELDS
    chosen = chosen or FALLBACK
    fields, _ = exports.card_fields(draft, mapping, [])
    name = deck_name(db, draft)
    # As in Anki, a note field with the same name wins.
    fields = {"Deck": exports.html_text(name), "Subdeck": exports.html_text(name.rsplit("::", 1)[-1]), **fields}
    names = {f"vocab_{asset['digest']}.{asset['format']}": asset["digest"] for asset in draft["assets"]}
    template = chosen["templates"][0]
    html = front = render(template["front"], fields)
    if side == "back":
        html = render(template["back"], fields, front)

    def player(match):
        digest = names.get(match[1])
        # Sounds that only exist in Anki, such as a pause file, get their button but have nothing to play here.
        play = f'data-play="/media/{digest}" aria-label="Play"' if digest else 'title="This sound plays in Anki"'
        return (f'<a class="replay-button" role="button" tabindex="0" {play}>'
                '<svg class="playImage" viewBox="0 0 64 64"><circle cx="32" cy="32" r="29" fill="#fff" stroke="#414141"/>'
                '<path d="M56.502,32.301l-37.502,20.101l0.329,-40.804l37.173,20.703Z" fill="#414141"/></svg></a>')
    html = SOUND.sub(player, html)
    html = re.sub(r'src="(vocab_[0-9a-f]{64}\.\w+)"', lambda match: f'src="/media/{names[match[1]]}"'
                  if match[1] in names else match[0], html)
    css = chosen["css"].replace("</", "<\\/")
    return (f'<!doctype html><html lang="{escape(draft["language"])}"><meta charset="utf-8"><title>Card preview</title>'
            "<style>.replay-button{cursor:pointer;margin:0 .3em;display:inline-block}"
            f".replay-button svg{{width:40px;height:40px}}\n{css}</style>"
            f'<body class="card card1"><div id="qa">{html}</div></body></html>')
