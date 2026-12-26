"""Synthetic write-capable fixture independent of the local registry."""

import json
import base64
import hashlib
from copy import deepcopy

from anki_fixture import SyntheticAnki, one_by_one, summary, STAMP
from vocab.anki import AnkiReadError


class DeliveryFixture(SyntheticAnki):
    def __init__(self):
        super().__init__(2)
        self.creations = 0
        self.deck_creations = 0
        self.fail_on = None
        self.failure = None
        self.media = {}
        self.operations = {}
        self.media_uploads = 0
        self.updates = []         # The patches that reached Anki.
        self.update_fault = None  # "before", "after" or an error code.

    def result(self, method, params):
        if method == "api.describe":
            result = super().result(method, params)
            result["methods"] += [{"name": name, "available": name not in self.disabled, "reason": None}
                                  for name in ("notes.validateMany", "notes.createMany", "notes.update", "decks.create",
                                               "media.get", "media.store", "operations.get")]
            return result
        return super().result(method, params)

    def validate(self, note):
        type_id = note["noteType"]["id"]
        note_type = next(t for t in self.types if t["id"] == type_id)
        first = note_type["fields"][0]["name"]
        duplicates = [identifier for identifier, existing in self.notes.items()
                      if existing["noteType"]["id"] == type_id
                      and existing["fields"][first].casefold() == note["fields"][first].casefold()]
        return {"valid": bool(note["fields"][first]) and (not duplicates or note["duplicates"]["allow"]),
                "issues": [], "duplicateNoteIds": duplicates}

    @one_by_one
    def exchange(self, payload):
        request = json.loads(payload)
        method = request["method"]
        if method == "notes.getMany" and any(identifier not in self.notes for identifier in request["params"]["ids"]):
            self.requests.append(method)
            items = [{"index": index, **({"result": self.notes[identifier]} if identifier in self.notes else
                                         {"error": {"code": 1001, "message": "Missing fixture note"}})}
                     for index, identifier in enumerate(request["params"]["ids"])]
            return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": {"items": items}}).encode()
        if method not in {"notes.validateMany", "notes.createMany", "notes.update", "decks.create",
                          "media.get", "media.store", "operations.get"}:
            return super().exchange(payload)
        self.requests.append(method)
        params = request["params"]
        if method != "operations.get":
            assert params["session"] == self.session
        if method == "media.get":
            name = params["filename"]
            if name not in self.media:
                return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"],
                                       "error": {"code": 1001, "message": "Missing fixture media"}}).encode()
            result = {"filename": name, "data": base64.b64encode(self.media[name]).decode()}
        elif method == "media.store":
            assert params["collision"] == "rename"
            self.media_uploads += 1
            name = params["filename"]
            if name in self.media:
                base, extension = name.rsplit(".", 1)
                name = base + f"_{self.media_uploads}." + extension
            data = base64.b64decode(params["source"]["data"], validate=True)
            self.media[name] = data
            operation = f"fixture-media-{self.media_uploads}"
            self.operations[operation] = {"state": "succeeded",
                "result": {"status": "stored", "filename": name, "sha256": hashlib.sha256(data).hexdigest()}}
            result = {"operationId": operation, "method": "media.store", "session": self.session}
        elif method == "operations.get":
            result = self.operations[params["operationId"]]
        elif method == "notes.update":
            fault, self.update_fault = self.update_fault, None
            if isinstance(fault, int):
                return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"],
                                       "error": {"code": fault, "message": "Fixture refusal"}}).encode()
            if fault == "before":
                raise AnkiReadError("Synthetic connection lost before commit.")
            assert set(params) == {"id", "patch", "session"} and set(params["patch"]) == {"fields"}
            result = self.notes[params["id"]]
            assert set(params["patch"]["fields"]) <= set(result["fields"])
            result["fields"] = {**result["fields"], **params["patch"]["fields"]}
            self.updates.append(params["patch"]["fields"])
            if fault == "after":
                raise AnkiReadError("Synthetic connection lost after commit.")
        elif method == "notes.validateMany":
            result = {"items": [{"index": index, "result": self.validate(note)}
                                for index, note in enumerate(params["notes"])]}
        elif method == "decks.create":
            name = params["name"]
            result = next((d for d in self.decks if d["name"] == name), None)
            if result is None:
                self.deck_creations += 1
                parts = name.split("::")
                for index in range(1, len(parts) + 1):
                    path = "::".join(parts[:index])
                    result = next((d for d in self.decks if d["name"] == path), None)
                    if result is None:
                        result = {"id": str(100 + len(self.decks)), "name": path,
                                  "kind": "normal", "presetId": "1"}
                        self.decks.append(result)
        else:
            assert params["atomic"] is False
            result = {"items": [{"index": index, **self.create(note)} for index, note in enumerate(params["notes"])]}
        return 200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()

    def create(self, params):
        self.creations += 1
        fault = self.failure if self.creations == self.fail_on else None
        if fault == "before":
            raise AnkiReadError("Synthetic connection lost before commit.")
        if not self.validate(params)["valid"]:
            return {"error": {"code": 1002, "message": "Validation failed"}}
        note_id = str(9100000000000000 + self.creations)
        card_id = str(200000 + self.creations)
        note_type = next(t for t in self.types if t["id"] == params["noteType"]["id"])
        deck = next(d for d in self.decks if d["id"] == params["deck"]["id"])
        note = {"id": note_id, "fields": params["fields"], "noteType": summary(note_type),
                "tags": params["tags"], "cardIds": [card_id], "modifiedAt": STAMP}
        card = deepcopy(next(iter(self.cards.values())))
        card.update(id=card_id, noteId=note_id, deck=summary(deck), homeDeck=None, templateIndex=0)
        self.notes[note_id] = note
        self.cards[card_id] = card
        if fault == "strip_marker":
            note["tags"] = [tag for tag in note["tags"] if not tag.startswith("vocabop")]
        if fault == "changed":
            note["fields"] = dict(note["fields"], Gloss="changed remotely")
        if fault == "duplicate_marker":
            duplicate_id = str(int(note_id) + 100)
            duplicate_card_id = str(int(card_id) + 100)
            duplicate = deepcopy(note)
            duplicate.update(id=duplicate_id, cardIds=[duplicate_card_id])
            self.notes[duplicate_id] = duplicate
            self.cards[duplicate_card_id] = dict(card, id=duplicate_card_id, noteId=duplicate_id)
        if fault == "after":
            raise AnkiReadError("Synthetic connection lost after commit.")
        return {"result": {"noteId": note_id, "cardIds": [card_id]}}
