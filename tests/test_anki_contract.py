from functools import partial
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import TCPServer
from threading import Thread
from time import perf_counter

import pytest

from anki_fixture import PROFILE, SyntheticAnki, each
from vocab.anki import AnkiReadClient, AnkiReadError, post_local


def test_fixture_distinguishes_notes_cards_and_filtered_decks():
    fake = SyntheticAnki()
    snapshot = AnkiReadClient(fake.exchange).read_snapshot(PROFILE, batch_size=2, page_size=2)
    assert len(snapshot.notes) == 4 and len(snapshot.cards) == 5
    note = snapshot.notes["9007199254740993"]
    assert len(note["cardIds"]) == 2
    assert note["fields"]["Expression"] == "<b>take</b>&nbsp;off [sound:fixture.mp3]"
    assert snapshot.notes["9007199254740994"]["fields"] == note["fields"]
    assert snapshot.cards[note["cardIds"][1]]["homeDeck"]["id"] == "2"
    assert snapshot.decks["3"]["kind"] == "filtered"
    assert snapshot.note_types["12"]["kind"] == "cloze"


@pytest.mark.parametrize("batch_size", [50, 100, 250])
def test_large_fixture(batch_size):
    fake = SyntheticAnki(4000)
    started = perf_counter()
    snapshot = AnkiReadClient(fake.exchange).read_snapshot(PROFILE, batch_size=batch_size)
    assert len(snapshot.notes) == 4000 and len(snapshot.cards) == 4001
    assert not fake.cursors
    print(f"Synthetic chunk {batch_size}: {len(fake.requests)} requests, "
          f"{fake.response_bytes} response bytes, {perf_counter() - started:.3f}s")


def test_profile_mismatch_stops_before_collection_reads():
    fake = SyntheticAnki()
    with pytest.raises(AnkiReadError, match="profile"):
        AnkiReadClient(fake.exchange).read_snapshot("Different synthetic profile")
    assert fake.requests == ["api.describe", "profiles.getActive", "collection.get"]


def test_disposable_profile_sentinel_precedes_catalog_read():
    fake = SyntheticAnki()
    sentinel = "vocabtest_" + "a" * 32
    client = AnkiReadClient(fake.exchange, test_profile=PROFILE, test_sentinel=sentinel)
    with pytest.raises(AnkiReadError, match="outside"):
        client.read_snapshot("Another profile")
    assert "decks.list" not in fake.requests
    with pytest.raises(AnkiReadError, match="sentinel"):
        client.read_snapshot(PROFILE)
    assert "decks.list" not in fake.requests
    next(iter(fake.notes.values()))["tags"].append(sentinel)
    assert len(client.read_snapshot(PROFILE).notes) == 4


def test_required_capability_missing():
    fake = SyntheticAnki()
    fake.disabled.add("notes.getMany")
    with pytest.raises(AnkiReadError, match="capability"):
        AnkiReadClient(fake.exchange).read_snapshot(PROFILE)
    assert fake.requests == ["api.describe", "profiles.getActive", "collection.get"]


@pytest.mark.parametrize("mutation, message", [
    ("wrong-id", "response envelope"),
    ("rpc-error", "RPC 1005"),
    ("both-result-and-error", "Ambiguous"),
    ("missing-item", "Incomplete bulk"),
    ("item-error", "bulk item failed"),
    ("dup-index", "bulk item index"),
    ("wrong-note", "ID mismatch"),
    ("wrong-owner", "owner changed"),
    ("bad-cursor", "repeated search cursor"),
    ("new-note", "membership changed"),
    ("profile-changed", "profile"),
])
def test_incomplete_reads_fail_closed(mutation, message):
    fake = SyntheticAnki()

    def transport(payload):
        request = json.loads(payload)
        status, body = fake.exchange(payload)
        reply = json.loads(body)
        method = request["method"]
        if method == "notes.getMany" and mutation == "wrong-id":
            reply["id"] += 1
        elif method == "notes.getMany" and mutation == "rpc-error":
            reply.pop("result")
            reply["error"] = {"code": 1005, "message": "Synthetic stale session"}
        elif method == "notes.getMany" and mutation == "both-result-and-error":
            reply["error"] = {"code": 1005, "message": "Synthetic stale session"}
        elif method == "notes.getMany" and mutation == "missing-item":
            reply["result"]["items"].pop()
        elif method == "notes.getMany" and mutation == "item-error":
            reply["result"]["items"][0] = {"index": 0, "error": {"code": 1001}}
        elif method == "notes.getMany" and mutation == "dup-index":
            reply["result"]["items"][1]["index"] = 0
        elif method == "notes.getMany" and mutation == "wrong-note":
            reply["result"]["items"][0]["result"]["id"] = "10"
        elif method == "cards.getMany" and mutation == "wrong-owner":
            reply["result"]["items"][0]["result"]["noteId"] = "42"
        elif method == "notes.search" and mutation == "bad-cursor" and "cursor" in request["params"]:
            reply["result"]["nextCursor"] = request["params"]["cursor"]
        elif method == "cards.getMany" and mutation == "new-note":
            fake.notes["10"] = {}
        elif method == "cards.getMany" and mutation == "profile-changed":
            fake.profile = "Other synthetic profile"
        return status, json.dumps(reply).encode()

    with pytest.raises(AnkiReadError, match=message):
        AnkiReadClient(partial(each, transport)).read_snapshot(PROFILE, batch_size=2, page_size=2)


@pytest.mark.parametrize("status, body, message", [
    (401, b"", "HTTP 401"),
    (302, b"", "HTTP 302"),
    (200, b"invalid-json", "Invalid Anki JSON"),
])
def test_transport_errors_stop_before_collection_read(status, body, message):
    with pytest.raises(AnkiReadError, match=message):
        AnkiReadClient(lambda payload: (status, body)).read_snapshot(PROFILE)


def test_write_method_is_rejected_before_transport():
    fake = SyntheticAnki()
    with pytest.raises(AnkiReadError, match="outside the read contract"):
        AnkiReadClient(fake.exchange)._call("notes.create")
    assert fake.requests == []


@pytest.mark.loopback
def test_real_http_transport_only_contacts_fixture():
    fake = SyntheticAnki()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/api/v1"
            status, body = fake.exchange(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    class LoopbackServer(HTTPServer):
        def server_bind(self):
            TCPServer.server_bind(self)
            self.server_name, self.server_port = self.server_address

    with LoopbackServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            reader = AnkiReadClient(lambda payload: post_local("127.0.0.1", server.server_port, payload))
            assert len(reader.read_snapshot(PROFILE).notes) == 4
        finally:
            server.shutdown()
            thread.join(timeout=5)
    with pytest.raises(ValueError, match="local"):
        post_local("example.invalid", 8765, b"{}")
