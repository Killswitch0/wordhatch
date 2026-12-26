"""Read-only AnkiConnect API v1 contract, exercised against synthetic responses."""

from dataclasses import dataclass
import http.client
import base64
import hashlib
from itertools import count
import json
import re
from typing import Callable
from time import monotonic, sleep


READ_METHODS = frozenset({
    "api.describe", "profiles.getActive", "collection.get", "decks.list",
    "noteTypes.list", "noteTypes.get", "notes.search", "notes.getMany", "cards.getMany",
})
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_ENTITY_ID = 9223372036854775807
# Every HTTP call costs Anki about 50 ms, whatever is inside, so calls that belong together travel together.
CALLS_TOGETHER = 10
MEDIA_BYTES_TOGETHER = 6 * 1024 * 1024
Transport = Callable[[bytes], tuple[int, bytes]]


class AnkiReadError(RuntimeError):
    """An incomplete or unavailable read. No snapshot can be published."""


class AnkiReplyTooLarge(AnkiReadError):
    """The reply did not fit. Asking for less at once can help."""


class AnkiProfileMismatch(AnkiReadError):
    """The active profile differs from the expected source."""


class AnkiRPCError(AnkiReadError):
    def __init__(self, code):
        self.code = code
        super().__init__(f"Anki rejected the request (RPC {code}).")


class MediaOperationEnded(AnkiReadError):
    """A failed, cancelled or forgotten remote media operation."""


class AnkiPreDispatchError(AnkiReadError):
    """A scope check failed before any creation request was dispatched."""


def post_local(host: str, port: int, payload: bytes) -> tuple[int, bytes]:
    """Send one request to the explicitly selected local endpoint."""
    if host not in {"127.0.0.1", "host.docker.internal"}:
        raise ValueError("Anki endpoint must be local.")
    # macOS can pause Anki in the background for more than ten seconds. A closed Anki still fails at once.
    connection = http.client.HTTPConnection(host, port, timeout=120)
    try:
        connection.request("POST", "/api/v1", body=payload,
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            return response.status, b""
        body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise AnkiReplyTooLarge("Anki response is too large.")
        return response.status, body
    except (OSError, http.client.HTTPException) as exc:
        raise AnkiReadError("Anki connection failed.") from exc
    finally:
        connection.close()


def require(condition: bool, message: str):
    if not condition:
        raise AnkiReadError(message)


def entity_id(value):
    require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value)
            is not None and int(value) <= MAX_ENTITY_ID, "Invalid entity ID.")
    return value


def unique_ids(values):
    require(isinstance(values, list), "Expected an ID list.")
    ids = [entity_id(value) for value in values]
    require(len(set(ids)) == len(ids), "Duplicate entity ID.")
    return ids


def named_records(records):
    require(isinstance(records, list), "Expected a catalog list.")
    indexed = {}
    for record in records:
        require(isinstance(record, dict), "Invalid catalog record.")
        identifier = entity_id(record.get("id"))
        require(isinstance(record.get("name"), str) and bool(record["name"]),
                "Missing catalog name.")
        require(identifier not in indexed, "Duplicate catalog ID.")
        indexed[identifier] = record
    return indexed


@dataclass
class ReadSnapshot:
    profile: str
    decks: dict
    note_types: dict
    notes: dict
    cards: dict
    session: str


class AnkiReadClient:
    def __init__(self, transport: Transport, *, test_profile=None, test_sentinel=None):
        if bool(test_profile) != bool(test_sentinel) or (
                test_sentinel and not re.fullmatch(r"vocabtest_[0-9a-f]{32}", test_sentinel)):
            raise ValueError("Synthetic-profile validation requires its exact profile and unique fixture tag.")
        self.transport = transport
        self.request_ids = count(1)
        self.test_profile = test_profile
        self.test_sentinel = test_sentinel
        self.capabilities = None

    def allowed_methods(self):
        return READ_METHODS

    def _call(self, method, **params):
        request = self._request(method, params)
        return self._result(self._post(request), request["id"])

    def _request(self, method, params):
        require(method in self.allowed_methods(), "Method is outside the read contract.")
        return {"jsonrpc": "2.0", "id": next(self.request_ids), "method": method, "params": params}

    def _post(self, body):
        status, reply = self.transport(json.dumps(body).encode("utf-8"))
        require(status == 200, f"Anki transport rejected the request (HTTP {status}).")
        if len(reply) > MAX_RESPONSE_BYTES:
            raise AnkiReplyTooLarge("Anki response is too large.")
        try:
            return json.loads(reply)
        except (UnicodeError, ValueError) as exc:
            raise AnkiReadError("Invalid Anki JSON.") from exc

    @staticmethod
    def _result(reply, request_id):
        require(isinstance(reply, dict) and reply.get("jsonrpc") == "2.0"
                and type(reply.get("id")) is int and reply["id"] == request_id,
                "Invalid Anki response envelope.")
        require(("result" in reply) != ("error" in reply), "Ambiguous Anki response.")
        if "error" in reply:
            error = reply["error"]
            require(isinstance(error, dict) and type(error.get("code")) is int,
                    "Malformed Anki error.")
            raise AnkiRPCError(error["code"])
        return reply["result"]

    def _together(self, calls):
        """Send several calls in one HTTP request. Each result is a value or its own AnkiRPCError."""
        if not calls:
            return []
        requests = [self._request(method, params) for method, params in calls]
        replies = self._post(requests)
        require(isinstance(replies, list) and len(replies) == len(requests)
                and all(isinstance(reply, dict) for reply in replies), "Invalid Anki response envelope.")
        indexed = {reply.get("id"): reply for reply in replies if type(reply.get("id")) is int}
        results = []
        for request in requests:
            try:
                results.append(self._result(indexed.get(request["id"]), request["id"]))
            except AnkiRPCError as exc:
                results.append(exc)
        return results

    def _read(self, calls, size=CALLS_TOGETHER):
        """Read many things in few HTTP requests. Any refused call fails the whole read."""
        results = []
        for start in range(0, len(calls), size):
            chunk = calls[start:start + size]
            try:
                part = self._together(chunk)
            except AnkiReplyTooLarge:
                if len(chunk) == 1:
                    raise
                part = self._read(chunk, max(1, len(chunk) // 2))
            for result in part:
                if isinstance(result, AnkiRPCError):
                    raise result
            results += part
        return results

    def active_profile(self):
        """Name the profile that is open now, so the learner can confirm it instead of typing it."""
        profile = self._call("profiles.getActive")
        name = profile.get("name") if isinstance(profile, dict) else None
        require(isinstance(name, str) and bool(name), "No Anki profile is open.")
        if self.test_profile and name != self.test_profile:
            raise AnkiProfileMismatch(f"Anki has '{name}' open. This test copy only works with '{self.test_profile}'.")
        return name

    def _check_profile(self, expected):
        require(not self.test_profile or expected == self.test_profile,
                "Selected profile is outside the disposable test binding.")
        self._expect_profile(self._call("profiles.getActive"), expected)

    @staticmethod
    def _expect_profile(profile, expected):
        if not isinstance(profile, dict) or profile.get("name") != expected:
            raise AnkiProfileMismatch(
                f"Active profile does not match the expected profile '{expected}'. "
                "Open that profile, or rename it back if it was renamed. "
                "Finish any uncertain export recovery before changing profiles in the app.")

    def _check_sentinel(self, session):
        if not self.test_sentinel:
            return
        page = self._call("notes.search", session=session, query="tag:" + self.test_sentinel, limit=2)
        require(isinstance(page, dict) and "nextCursor" in page and page["nextCursor"] is None,
                "Disposable profile sentinel is ambiguous.")
        ids = unique_ids(page.get("ids"))
        require(len(ids) == 1, "Disposable profile sentinel is missing or ambiguous.")
        note = self._many("notes.getMany", ids, session, 1)[ids[0]]
        require(isinstance(note.get("tags"), list) and self.test_sentinel in note["tags"],
                "Disposable profile sentinel was not verified.")

    def _ids(self, session, page_size):
        identifiers = set()
        cursor = None
        cursors = set()
        while True:
            params = {"session": session, "query": "", "limit": page_size}
            if cursor is not None:
                params["cursor"] = cursor
            page = self._call("notes.search", **params)
            require(isinstance(page, dict) and "nextCursor" in page, "Incomplete search page.")
            ids = unique_ids(page.get("ids"))
            require(len(ids) <= page_size and identifiers.isdisjoint(ids),
                    "Invalid or repeated search IDs.")
            identifiers.update(ids)
            cursor = page["nextCursor"]
            if cursor is None:
                return sorted(identifiers, key=int)
            require(isinstance(cursor, str) and bool(cursor) and cursor not in cursors,
                    "Invalid or repeated search cursor.")
            cursors.add(cursor)

    def _many(self, method, ids, session, batch_size):
        records = {}
        chunks = [ids[start:start + batch_size] for start in range(0, len(ids), batch_size)]
        responses = self._read([(method, {"ids": chunk, "session": session}) for chunk in chunks])
        for chunk, response in zip(chunks, responses, strict=True):
            for index, record in enumerate(self._items(response, len(chunk))):
                require(isinstance(record, dict), "Anki bulk item failed.")
                require(record.get("id") == chunk[index], "Bulk result ID mismatch.")
                records[chunk[index]] = record
        return records

    @staticmethod
    def _items(response, count):
        """The results of a bulk method in input order. A refused item is an AnkiRPCError."""
        items = response.get("items") if isinstance(response, dict) else None
        require(isinstance(items, list) and len(items) == count, "Incomplete bulk response.")
        results = {}
        for item in items:
            require(isinstance(item, dict) and type(item.get("index")) is int, "Invalid bulk item.")
            index = item["index"]
            require(0 <= index < count and index not in results, "Unexpected bulk item index.")
            require(("result" in item) != ("error" in item), "Anki bulk item failed.")
            if "error" in item:
                require(isinstance(item["error"], dict) and type(item["error"].get("code")) is int,
                        "Malformed Anki error.")
                results[index] = AnkiRPCError(item["error"]["code"])
            else:
                results[index] = item["result"]
        return [results[index] for index in range(count)]

    def read_snapshot(self, expected_profile: str, batch_size: int = 100, page_size: int = 1000) -> ReadSnapshot:
        """Return a complete candidate read, or raise before returning partial results."""
        require(isinstance(expected_profile, str) and bool(expected_profile)
                and type(batch_size) is int and batch_size > 0,
                "Select a profile and a positive batch size.")
        description, profile, collection = self._together([
            ("api.describe", {}), ("profiles.getActive", {}), ("collection.get", {})])
        if isinstance(description, AnkiRPCError):
            raise description
        require(isinstance(description, dict) and type(description.get("apiMajor")) is int
                and description["apiMajor"] == 1, "Anki API v1 is unavailable.")
        methods = description.get("methods")
        require(isinstance(methods, list), "Missing method capabilities.")
        advertised = set()
        for method in methods:
            require(isinstance(method, dict) and isinstance(method.get("name"), str)
                    and type(method.get("available")) is bool, "Invalid method capability.")
            if method["available"]:
                advertised.add(method["name"])
        require(READ_METHODS <= advertised, "Required read capability is unavailable.")
        limits = description.get("limits")
        require(isinstance(limits, dict), "Missing Anki limits.")
        max_batch, max_page = limits.get("maxBatchItems"), limits.get("maxPageSize")
        require(type(max_batch) is int and max_batch > 0 and type(max_page) is int
                and max_page > 0, "Invalid Anki limits.")
        page_size = min(page_size, max_page, 1000)
        batch_size = min(batch_size, max_batch, 100)
        require(not self.test_profile or expected_profile == self.test_profile,
                "Selected profile is outside the disposable test binding.")
        for result in (profile, collection):
            if isinstance(result, AnkiRPCError):
                raise result
        self._expect_profile(profile, expected_profile)
        require(isinstance(collection, dict) and collection.get("profile") == expected_profile
                and isinstance(collection.get("session"), str) and bool(collection["session"]),
                "Collection changed or has no session.")
        session = collection["session"]
        self._check_sentinel(session)
        catalog = [("decks.list", {"session": session}), ("noteTypes.list", {"session": session})]
        decks, types = map(named_records, self._read(catalog))
        require(all(deck.get("kind") in ("normal", "filtered") for deck in decks.values()),
                "Unknown deck kind.")
        details = [("noteTypes.get", {"noteType": {"id": identifier}, "session": session}) for identifier in types]
        note_types = {}
        for (identifier, summary), record in zip(types.items(), self._read(details), strict=True):
            require(isinstance(record, dict) and record.get("id") == identifier
                    and record.get("name") == summary["name"]
                    and record.get("kind") in ("normal", "cloze")
                    and isinstance(record.get("fields"), list)
                    and bool(record["fields"]), "Invalid note type details.")
            fields = record["fields"]
            require(all(isinstance(field, dict) and isinstance(field.get("name"), str)
                        and bool(field["name"]) for field in fields), "Invalid field names.")
            require(len({field["name"] for field in fields}) == len(fields),
                    "Duplicate field name.")
            note_types[identifier] = record
        ids = self._ids(session, page_size)
        notes = self._many("notes.getMany", ids, session, batch_size)
        card_owners = {}
        for identifier, note in notes.items():
            note_type = note.get("noteType")
            require(isinstance(note_type, dict), "Note has no type.")
            type_id = entity_id(note_type.get("id"))
            require(type_id in note_types and note_type.get("name") == note_types[type_id]["name"],
                    "Unknown or changed note type.")
            fields = note.get("fields")
            require(isinstance(fields, dict)
                    and set(fields) == {field["name"] for field in note_types[type_id]["fields"]}
                    and all(isinstance(value, str) for value in fields.values()),
                    "Missing or invalid mapped fields.")
            require(isinstance(note.get("tags"), list)
                    and all(isinstance(tag, str) for tag in note["tags"]), "Invalid note tags.")
            for card_id in unique_ids(note.get("cardIds")):
                require(card_id not in card_owners, "Card belongs to multiple notes.")
                card_owners[card_id] = identifier
        cards = self._many("cards.getMany", list(card_owners), session, batch_size)
        for identifier, card in cards.items():
            require(card.get("noteId") == card_owners[identifier], "Card owner changed.")
            require("homeDeck" in card, "Missing home-deck evidence.")
            current = card.get("deck")
            require(isinstance(current, dict), "Missing current deck.")
            for deck_ref in (current, card["homeDeck"]):
                if deck_ref is None:
                    continue
                require(isinstance(deck_ref, dict), "Invalid deck reference.")
                deck_id = entity_id(deck_ref.get("id"))
                require(deck_id in decks and deck_ref.get("name") == decks[deck_id]["name"],
                        "Unknown or changed deck reference.")
        require(self._ids(session, page_size) == ids, "Note membership changed during the read.")
        require(list(map(named_records, self._read(catalog))) == [decks, types], "Catalog changed during the read.")
        require(self._read(details) == list(note_types.values()), "Note type details changed during the read.")
        require(self._many("notes.getMany", ids, session, batch_size) == notes,
                "Note fields or membership changed during the read.")
        final_cards = self._many("cards.getMany", list(card_owners), session, batch_size)
        for identifier, card in cards.items():
            stable_fields = ("id", "noteId", "deck", "homeDeck", "templateIndex", "modifiedAt")
            require(all(card.get(key) == final_cards[identifier].get(key) for key in stable_fields),
                    "Card membership changed during the read.")
        profile, current = self._read([("profiles.getActive", {}), ("collection.get", {"session": session})])
        self._expect_profile(profile, expected_profile)
        require(current == collection, "Collection session changed during the read.")
        self.capabilities = (expected_profile, session, frozenset(advertised))
        return ReadSnapshot(expected_profile, decks, note_types, notes, cards, session)


class AnkiDeliveryClient(AnkiReadClient):
    """Explicitly gated note validation, creation and confirmed changes to notes that the app made.

    The app never constructs a write-enabled live client until runtime proof.
    Synthetic tests inject the transport and opt in.
    """

    def __init__(self, transport, *, allow_writes=False, allow_media=False, test_profile=None, test_sentinel=None):
        super().__init__(transport, test_profile=test_profile, test_sentinel=test_sentinel)
        self.allow_writes = allow_writes
        self.allow_media = allow_media

    def allowed_methods(self):
        methods = READ_METHODS | {"notes.validateMany"}
        if self.allow_media:
            methods |= {"media.get", "operations.get"}
        if self.allow_writes:
            methods |= {"notes.createMany", "decks.create", "notes.update"}
            if self.allow_media:
                methods |= {"media.store"}
        return methods

    def check_scope(self, profile, session, method):
        require(not self.test_profile or profile == self.test_profile,
                "Selected profile is outside the disposable test binding.")
        active, current = self._together([("profiles.getActive", {}), ("collection.get", {"session": session})])
        if isinstance(active, AnkiRPCError):
            raise active
        self._expect_profile(active, profile)
        if isinstance(current, AnkiRPCError):
            raise current
        require(isinstance(current, dict) and current.get("profile") == profile
                and current.get("session") == session, "Collection scope changed.")
        if self.capabilities is None or self.capabilities[:2] != (profile, session):
            description = self._call("api.describe")
            require(isinstance(description, dict) and description.get("apiMajor") == 1
                    and isinstance(description.get("methods"), list),
                    "Required delivery capability is unavailable.")
            advertised = frozenset(item["name"] for item in description["methods"]
                                   if isinstance(item, dict) and isinstance(item.get("name"), str)
                                   and item.get("available") is True)
            self.capabilities = (profile, session, advertised)
        require(method in self.capabilities[2], "Required delivery capability is unavailable.")
        self._check_sentinel(session)

    def open_session(self, expected_profile):
        """The session of the expected profile. Anki refuses it as soon as that collection closes."""
        profile, collection = self._read([("profiles.getActive", {}), ("collection.get", {})])
        self._expect_profile(profile, expected_profile)
        require(isinstance(collection, dict) and collection.get("profile") == expected_profile
                and isinstance(collection.get("session"), str) and bool(collection["session"]),
                "Collection changed or has no session.")
        self._check_sentinel(collection["session"])
        return collection["session"]

    def read_destination(self, expected_profile, note_type_ids):
        """Small live read for a confirmation: the open profile, its decks and the note types to use."""
        session = self.open_session(expected_profile)
        decks = named_records(self._call("decks.list", session=session))
        note_types = {}
        for identifier in note_type_ids:
            record = self._call("noteTypes.get", noteType={"id": identifier}, session=session)
            require(isinstance(record, dict) and record.get("id") == identifier
                    and isinstance(record.get("name"), str) and isinstance(record.get("fields"), list)
                    and isinstance(record.get("templates"), list), "Invalid note type details.")
            note_types[identifier] = record
        self._check_profile(expected_profile)
        return decks, note_types

    def read_operations(self, snapshot, markers):
        """Read the tagged notes and their cards using the preflight catalog. Each marker needs exactly one note."""
        require(bool(markers) and all(re.fullmatch(r"vocabop[0-9a-f]{32}", marker) for marker in markers),
                "Invalid operation marker.")
        profile, session = snapshot.profile, snapshot.session
        self.check_scope(profile, session, "notes.search")
        pages = self._read([("notes.search", {"session": session, "query": "tag:" + marker, "limit": 2})
                            for marker in markers], size=len(markers))
        found = {}
        for marker, page in zip(markers, pages, strict=True):
            require(isinstance(page, dict) and "nextCursor" in page and page["nextCursor"] is None,
                    "Operation marker lookup is incomplete.")
            ids = unique_ids(page.get("ids"))
            require(len(ids) == 1, "Operation marker is missing or ambiguous.")
            found[ids[0]] = marker
        require(len(found) == len(markers), "Operation marker is missing or ambiguous.")
        notes = self._many("notes.getMany", list(found), session, 100)
        owners = {}
        for identifier, note in notes.items():
            require(isinstance(note.get("tags"), list) and found[identifier] in note["tags"]
                    and all(isinstance(tag, str) for tag in note["tags"]), "Operation marker is absent.")
            type_id = entity_id(note["noteType"]["id"])
            require(type_id in snapshot.note_types and
                    note["noteType"]["name"] == snapshot.note_types[type_id]["name"], "Note type changed.")
            fields = note.get("fields")
            require(isinstance(fields, dict)
                    and set(fields) == {field["name"] for field in snapshot.note_types[type_id]["fields"]}
                    and all(isinstance(value, str) for value in fields.values()), "Note fields changed.")
            card_ids = unique_ids(note.get("cardIds"))
            require(bool(card_ids), "Operation note has no cards.")
            owners.update(dict.fromkeys(card_ids, identifier))
        cards = self._many("cards.getMany", list(owners), session, 100)
        for identifier, card in cards.items():
            deck_id = entity_id(card["deck"]["id"])
            require(card.get("noteId") == owners[identifier]
                    and deck_id in snapshot.decks and card["deck"]["name"] == snapshot.decks[deck_id]["name"],
                    "Operation card membership changed.")
        self.check_scope(profile, session, "notes.getMany")
        return ReadSnapshot(profile, snapshot.decks, snapshot.note_types, notes, cards, session)

    def validate_notes(self, profile, session, payloads):
        """Anki's own check of each note. A refused check is an AnkiRPCError in its place."""
        self.check_scope(profile, session, "notes.validateMany")
        results = self._items(self._call("notes.validateMany", notes=payloads, session=session), len(payloads))
        for result in results:
            if isinstance(result, AnkiRPCError):
                continue
            require(isinstance(result, dict) and type(result.get("valid")) is bool
                    and isinstance(result.get("issues"), list)
                    and isinstance(result.get("duplicateNoteIds"), list), "Invalid validation result.")
            unique_ids(result["duplicateNoteIds"])
        return results

    def create_notes(self, profile, session, payloads):
        """Add each note on its own terms, in one request. Anki validates every note again before adding it."""
        require(self.allow_writes, "Live note creation is disabled.")
        try:
            self.check_scope(profile, session, "notes.createMany")
        except AnkiReadError as exc:
            raise AnkiPreDispatchError("Collection scope failed before note creation.") from exc
        response = self._call("notes.createMany", session=session, notes=payloads, atomic=False)
        created = []
        for result in self._items(response, len(payloads)):
            if isinstance(result, AnkiRPCError):
                created.append(result)
                continue
            require(isinstance(result, dict), "Invalid note creation result.")
            cards = unique_ids(result.get("cardIds"))
            require(bool(cards), "Created note has no confirmed card IDs.")
            created.append((entity_id(result.get("noteId")), cards))
        return created

    def read_note(self, profile, session, note_id):
        """One note as it is now, or None if it was deleted."""
        self.check_scope(profile, session, "notes.getMany")
        note, = self._items(self._call("notes.getMany", ids=[note_id], session=session), 1)
        if isinstance(note, AnkiRPCError):
            if note.code == 1001:
                return None
            raise note
        require(isinstance(note, dict) and note.get("id") == note_id and isinstance(note.get("noteType"), dict)
                and isinstance(note.get("fields"), dict) and all(isinstance(value, str) for value in note["fields"].values())
                and isinstance(note.get("tags"), list), "Invalid note details.")
        return note

    def update_note(self, profile, session, note_id, fields):
        """Replace the text of the named fields. Cards, reviews, tags and all other fields are not part of the request."""
        require(self.allow_writes, "Live note changes are disabled.")
        try:
            self.check_scope(profile, session, "notes.update")
        except AnkiReadError as exc:
            raise AnkiPreDispatchError("Collection scope failed before the note was changed.") from exc
        self._call("notes.update", id=note_id, patch={"fields": fields}, session=session)

    def create_deck(self, profile, session, name):
        require(self.allow_writes, "Live deck creation is disabled.")
        try:
            self.check_scope(profile, session, "decks.create")
        except AnkiReadError as exc:
            raise AnkiPreDispatchError("Collection scope failed before deck creation.") from exc
        result = self._call("decks.create", session=session, name=name)
        require(isinstance(result, dict) and result.get("kind") == "normal"
                and result.get("name") == name, "Unverified deck creation result.")
        entity_id(result.get("id"))
        return result

    def media_get(self, profile, session, sizes):
        """Read files by name. The value is None when Anki has no such file. Sizes keep each reply small."""
        self.check_scope(profile, session, "media.get")
        found = {}
        for names in portions(sizes, MEDIA_BYTES_TOGETHER):
            calls = [("media.get", {"session": session, "filename": name}) for name in names]
            for name, result in zip(names, self._together(calls), strict=True):
                if isinstance(result, AnkiRPCError):
                    if result.code != 1001:
                        raise result
                    found[name] = None
                    continue
                require(isinstance(result, dict) and result.get("filename") == name
                        and isinstance(result.get("data"), str), "Invalid remote media response.")
                try:
                    found[name] = base64.b64decode(result["data"], validate=True)
                except (ValueError, TypeError) as exc:
                    raise AnkiReadError("Invalid remote media bytes.") from exc
        return found

    def media_store(self, profile, session, files, *, on_handles=lambda handles: None):
        """Upload files without ever replacing one. Returns the name Anki chose, or the error, for each."""
        require(self.allow_writes and self.allow_media, "Media transfer is disabled.")
        self.check_scope(profile, session, "media.store")
        stored = {}
        for names in portions({name: len(data) for name, data in files.items()}, MEDIA_BYTES_TOGETHER):
            replies = self._together([("media.store", {
                "session": session, "filename": name, "collision": "rename",
                "source": {"data": base64.b64encode(files[name]).decode("ascii")}}) for name in names])
            handles = {}
            for name, handle in zip(names, replies, strict=True):
                if isinstance(handle, AnkiRPCError):
                    stored[name] = handle
                    continue
                require(isinstance(handle, dict) and isinstance(handle.get("operationId"), str)
                        and handle.get("method") == "media.store" and handle.get("session") == session,
                        "Invalid remote media operation handle.")
                handles[name] = handle["operationId"]
            on_handles(handles)
            stored.update(self.poll_media({name: (operation, hashlib.sha256(files[name]).hexdigest())
                                           for name, operation in handles.items()}))
        return stored

    def poll_media(self, operations):
        """Wait for uploads: {name: (operation, digest)} gives {name: stored filename or MediaOperationEnded}."""
        waiting, results = dict(operations), {}
        deadline = monotonic() + 60
        while waiting:
            require(monotonic() < deadline, "Remote media operation outcome is still pending.")
            states = self._together([("operations.get", {"operationId": operation})
                                     for operation, _ in waiting.values()])
            for (name, (_, digest)), state in zip(list(waiting.items()), states, strict=True):
                if isinstance(state, AnkiRPCError):
                    if state.code != 1001:
                        raise state
                    results[name] = MediaOperationEnded("Remote media operation is missing.")
                    continue
                require(isinstance(state, dict), "Invalid media operation state.")
                if state.get("state") == "succeeded":
                    result = state.get("result")
                    require(isinstance(result, dict) and result.get("status") == "stored"
                            and result.get("sha256") == digest and isinstance(result.get("filename"), str),
                            "Unverified remote media result.")
                    results[name] = result["filename"]
                elif state.get("state") in ("failed", "cancelled"):
                    results[name] = MediaOperationEnded("Remote media operation " + state["state"] + ".")
            waiting = {name: value for name, value in waiting.items() if name not in results}
            if waiting:
                sleep(0.05)
        return results


def portions(sizes, limit, count=50):
    """Split names into lists that stay under a total size."""
    result, total = [], 0
    for name, size in sizes.items():
        if not result or total + size > limit or len(result[-1]) == count:
            result.append([])
            total = 0
        result[-1].append(name)
        total += size
    return result
