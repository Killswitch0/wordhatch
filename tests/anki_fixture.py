"""Hand-authored synthetic AnkiConnect v1 data and an in-memory RPC server."""

from functools import wraps
import json

from vocab.anki import READ_METHODS

PROFILE = "Synthetic vocabulary fixture"
SESSION = "synthetic-session"
STAMP = "2026-12-22T00:00:00Z"


def collection_fixture(size=4):
    decks = [
        {"id": "1", "name": "Reading", "kind": "normal", "presetId": "1"},
        {"id": "2", "name": "Reading::Books", "kind": "normal", "presetId": "1"},
        {"id": "3", "name": "Temporary review", "kind": "filtered", "presetId": None},
    ]
    types = []
    for identifier, name, kind, fields in [
        ("11", "Reading pair", "normal", ["Expression", "Gloss"]),
        ("12", "Cloze fixture", "cloze", ["Text", "Extra"]),
    ]:
        types.append({"id": identifier, "name": name, "kind": kind,
                      "fields": [{"name": field} for field in fields],
                      "templates": [{"name": "Card 1", "questionHtml": "{{" + fields[0] + "}}",
                                     "answerHtml": "{{FrontSide}}", "deck": None}],
                      "sortField": fields[0], "css": "", "latexHeader": "",
                      "latexFooter": "", "latexSvg": False, "modifiedAt": STAMP})
    notes, cards = {}, {}
    for i in range(size):
        note_id = str(9007199254740993 + i)
        note_type = types[1] if i == 2 else types[0]
        fields = ({"Text": "A {{c1::child}} reads.", "Extra": ""} if i == 2 else
                  {"Expression": "<b>take</b>&nbsp;off [sound:fixture.mp3]" if i in (0, 1)
                   else "" if i == 3 else f"synthetic word {i}", "Gloss": "fixture gloss"})
        note = {"id": note_id, "noteType": summary(note_type), "fields": fields,
                "tags": ["synthetic"], "cardIds": [], "modifiedAt": STAMP}
        for ordinal in range(2 if i == 0 else 1):
            card_id = str(100000 + 2 * i + ordinal)
            deck = decks[2] if i == 0 and ordinal == 1 else decks[0 if i % 2 == 0 else 1]
            card = {"id": card_id, "noteId": note_id, "deck": summary(deck),
                    "homeDeck": summary(decks[1]) if deck["kind"] == "filtered" else None,
                    "templateIndex": ordinal, "flags": 0, "modifiedAt": STAMP,
                    "scheduling": {"type": "new", "queue": "new",
                                   "due": {"kind": "position", "position": i},
                                   "intervalDays": 0, "learningIntervalSeconds": None,
                                   "remainingSteps": 0, "repetitions": 0, "lapses": 0,
                                   "sm2EasePermille": 0, "fsrsMemory": None,
                                   "desiredRetention": None}}
            cards[card_id] = card
            note["cardIds"].append(card_id)
        notes[note_id] = note
    return decks, types, notes, cards


def summary(record):
    return {"id": record["id"], "name": record["name"]}


def each(answer, payload):
    """Answer a JSON-RPC array like the add-on: each request on its own, in order."""
    requests = json.loads(payload)
    if not isinstance(requests, list):
        return answer(payload)
    assert 0 < len(requests) <= 100
    return 200, b"[" + b",".join(answer(json.dumps(item).encode())[1] for item in requests) + b"]"


def one_by_one(exchange):
    @wraps(exchange)
    def answer(self, payload):
        self.http_calls = getattr(self, "http_calls", 0) + 1
        return each(lambda item: exchange(self, item), payload)
    return answer


class SyntheticAnki:
    def __init__(self, size=4):
        self.decks, self.types, self.notes, self.cards = collection_fixture(size)
        self.profile = PROFILE
        self.session = SESSION
        self.requests = []
        self.response_bytes = 0
        self.disabled = set()
        self.cursors = {}
        self.next_cursor = 0

    @one_by_one
    def exchange(self, payload):
        request = json.loads(payload)
        method, params = request["method"], request["params"]
        assert request["jsonrpc"] == "2.0" and method in READ_METHODS
        self.requests.append(method)
        if method not in {"api.describe", "profiles.getActive", "collection.get"}:
            assert params["session"] == self.session
        result = self.result(method, params)
        body = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()
        self.response_bytes += len(body)
        return 200, body

    def result(self, method, params):
        if method == "api.describe":
            return {"apiMajor": 1, "ankiVersion": "synthetic", "schema": {},
                    "methods": [{"name": name, "available": name not in self.disabled,
                                 "reason": None} for name in sorted(READ_METHODS)],
                    "limits": {"maxBatchItems": 100, "maxPageSize": 1000,
                               "maxRequestBytes": 16777216, "maxMediaBytes": 67108864,
                               "operationRetentionSeconds": 3600,
                               "maxActiveOperations": 100, "maxRetainedOperations": 1000}}
        if method == "profiles.getActive":
            return {"name": self.profile}
        if method == "collection.get":
            return {"profile": self.profile, "session": self.session, "scheduler": "fsrs"}
        if method == "decks.list":
            return self.decks
        if method == "noteTypes.list":
            return [summary(record) for record in self.types]
        if method == "noteTypes.get":
            return next(record for record in self.types if record["id"] == params["noteType"]["id"])
        if method == "notes.search":
            assert 1 <= params["limit"] <= 1000
            if params["query"].startswith(("tag:vocabtest_", "tag:vocabop")):
                tag = params["query"].removeprefix("tag:")
                ids = [identifier for identifier, note in self.notes.items() if tag in note["tags"]]
                return {"ids": ids[:params["limit"]], "nextCursor": "ambiguous" if len(ids) > params["limit"] else None}
            assert params["query"] == ""
            if "cursor" in params:
                ids, offset, limit = self.cursors.pop(params["cursor"])
                assert limit == params["limit"]
            else:
                ids, offset, limit = sorted(self.notes, key=int), 0, params["limit"]
            page = ids[offset:offset + limit]
            cursor = None
            if offset + limit < len(ids):
                self.next_cursor += 1
                cursor = f"synthetic-cursor-{self.next_cursor}"
                self.cursors[cursor] = (ids, offset + limit, limit)
            return {"ids": page, "nextCursor": cursor}
        if method in ("notes.getMany", "cards.getMany"):
            assert 0 < len(params["ids"]) <= 100
            records = self.notes if method == "notes.getMany" else self.cards
            return {"items": [{"index": index, "result": records[identifier]}
                              for index, identifier in enumerate(params["ids"])]}
        raise AssertionError("Unexpected method")
