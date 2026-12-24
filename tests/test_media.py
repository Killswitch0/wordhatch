import io
import zipfile
from uuid import uuid4
import wave

import pytest

from vocab import drafts, exports, maintenance, media, registry, storage
from test_exports import setup, approved, prepare_one
from test_capture import BASE
from vocab.web import create_app


def sample_wave():
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(16000)
        target.writeframes(b"\x01\x00" * 1600)
    return output.getvalue()


def capture(database, text):
    storage.save(database, str(uuid4()), text)
    registry.process_pending(database)
    return drafts.list_drafts(database)[0]


def test_audio_cache_recipe_and_preview(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "cat")
    recipe = {"text": "cat", "language": "en", "provider": "fixture", "model_revision": "1",
              "voice": "fixture-a", "rate": 1}
    calls = []
    def provider(request):
        calls.append(request)
        return sample_wave()
    first = media.generate_audio(database, draft["id"], 1, recipe, provider)
    with storage.connection(database) as db:
        changed = drafts.get(db, draft["id"])
    assert changed["revision"] == 2
    assert media.generate_audio(database, draft["id"], 2, recipe, provider) == first
    assert len(calls) == 1
    media.generate_audio(database, draft["id"], 2, dict(recipe, voice="fixture-b"), provider)
    assert len(calls) == 2
    web = create_app(database).test_client()
    response = web.get(f"/media/{first}", base_url=BASE)
    assert response.status_code == 200 and response.mimetype == "audio/wav"
    assert response.data == sample_wave()
    assert web.get(f"/drafts/{draft['id']}", base_url=BASE).status_code == 200


def test_manual_audio_backup_and_restore(tmp_path):
    directory = tmp_path / "original"
    database = directory / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "cat")
    digest = media.store_audio(database, sample_wave())
    media.attach_audio(database, draft["id"], draft["revision"], digest, {"source": "manual"})
    backup = io.BytesIO()
    manifest = maintenance.backup(directory, backup)
    assert manifest["assets"][0]["digest"] == digest
    backup.seek(0)
    restored = tmp_path / "restored"
    maintenance.restore(restored, backup)
    with storage.connection(restored / "registry.sqlite3") as db:
        recovered = drafts.get(db, draft["id"])
    assert media.read_bytes(restored / "registry.sqlite3", recovered["assets"][0]) == sample_wave()
    with pytest.raises(ValueError, match="WAV"):
        media.store_audio(database, b"not-a-wave")


def test_large_media_manifest_round_trip(tmp_path):
    original = tmp_path / "original"
    database = original / "registry.sqlite3"
    storage.initialize(database)
    sample = sample_wave()
    for index in range(650):
        # Preserve the WAV header and create distinct, valid PCM payloads.
        actual = sample[:-2] + index.to_bytes(2, "little")
        media.store_audio(database, actual)
    archive = io.BytesIO()
    manifest = maintenance.backup(original, archive)
    assert len(manifest["assets"]) == 650
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.getinfo("manifest.json").file_size > 64 * 1024
    archive.seek(0)
    restored = tmp_path / "restored"
    maintenance.restore(restored, archive)
    with storage.connection(restored / "registry.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM asset").fetchone()[0] == 650
    last = manifest["assets"][-1]
    assert media.read_bytes(restored / "registry.sqlite3", last) == media.read_bytes(database, last)


def test_optional_cache_prune_keeps_referenced_recipes(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "cat")
    recipe = {"text": "cat", "language": "en", "provider": "fixture", "model_revision": "1",
              "voice": "fixture", "rate": 1}
    digest = media.generate_audio(database, draft["id"], draft["revision"], recipe, lambda _: sample_wave())
    with storage.connection(database) as db:
        original = drafts.get(db, draft["id"])
        recipe_key = original["assets"][0]["recipe_key"]
        db.execute("UPDATE asset SET created_at='2020-01-01T00:00:00+00:00'")
    assert maintenance.media_unused(tmp_path, include_cache=True)["count"] == 0
    replacement = media.store_audio(database, sample_wave()[:-2] + b"\x02\x00")
    with storage.connection(database) as db:
        db.execute("UPDATE asset_recipe SET digest=? WHERE recipe_key=?", (replacement, recipe_key))
        db.execute("UPDATE asset SET created_at='2020-01-01T00:00:00+00:00'")
    assert maintenance.media_unused(tmp_path, include_cache=True)["count"] == 0
    media.remove_audio(database, draft["id"], original["revision"])
    assert {asset["digest"] for asset in maintenance.media_unused(tmp_path)["assets"]} == {digest}
    candidates = maintenance.media_unused(tmp_path, include_cache=True)["assets"]
    assert {asset["digest"] for asset in candidates} == {digest, replacement}
    assert maintenance.prune_media(tmp_path, [replacement], include_cache=True) == 1
    assert not media.file_path(database, replacement, "wav").exists()
    assert media.file_path(database, digest, "wav").exists()
    with storage.connection(database) as db:
        assert db.execute("SELECT count(*) FROM asset_recipe").fetchone()[0] == 0


def test_generation_thread_start_failure_releases_shared_gate(tmp_path, monkeypatch):
    from threading import Lock, Thread
    from vocab import illustration, suggestions, tts

    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    gate = Lock()
    def fail_start(self):
        raise RuntimeError("synthetic worker exhaustion")
    monkeypatch.setattr(Thread, "start", fail_start)
    audio = tts.AudioRunner(database, None, gate)
    with pytest.raises(ValueError, match="Could not start"):
        audio.start([(1, 1)])
    assert not gate.locked() and not audio.status()["active"]
    suggestion = suggestions.SuggestionRunner(database, None, gate)
    with pytest.raises(ValueError, match="Could not start"):
        suggestion.start(1, 1, "answer", "", "")
    assert not gate.locked() and not suggestion.status()["active"]
    provider = illustration.DrawThingsProvider("fixture.ckpt", "1", "fixture", 10, 4, None)
    image = illustration.ImageRunner(database, provider, gate)
    with pytest.raises(ValueError, match="Could not start"):
        image.start(1, 1, "fixture", 1)
    assert not gate.locked() and not image.status()["active"]


def test_espeak_provider_uses_installed_voice_utf8_stdin_and_recipe(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from vocab import tts

    calls = []
    def fake_run(arguments, **kwargs):
        calls.append((arguments, kwargs))
        if arguments[-1] == "--voices":
            return SimpleNamespace(stdout=b"Pty Language Age/Gender VoiceName File\n 5 en-us M American gmw/en-US\n 5 de M German gmw/de\n")
        output = Path(arguments[arguments.index("-w")+1])
        output.write_bytes(sample_wave())
        return SimpleNamespace(stdout=None)
    monkeypatch.setattr(tts.subprocess, "run", fake_run)
    provider = tts.EspeakProvider("en-us", "en", "1.51+fixture")
    recipe = provider.recipe({"language": "en", "fields": {"term": "café"}}, rate=0.8)
    assert recipe["provider"] == "espeak-ng" and recipe["voice"] == "en-us"
    assert recipe["model_revision"] == "1.51+fixture" and recipe["speed_wpm"] == 140
    assert provider(recipe) == sample_wave()
    arguments, options = calls[-1]
    assert arguments[:8] == ["/usr/bin/espeak-ng", "--stdin", "-b", "1", "-v", "en-us", "-s", "140"]
    assert options["input"] == "café".encode("utf-8") and options["timeout"] == 15
    with pytest.raises(ValueError, match="study language"):
        provider.recipe({"language": "de", "fields": {"term": "Wort"}})
    with pytest.raises(ValueError, match="not installed"):
        tts.EspeakProvider("en-gb", "en", "1.51+fixture")


def test_optional_configuration_errors_surface_without_disabling_manual_editor(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "cat")
    client = create_app(database, provider_messages={"audio": "Test voice unavailable", "image": "Test image unavailable",
                                                      "model": "Test model unavailable", "anki": "Test route unavailable"}).test_client()
    html = client.get(f"/drafts/{draft['id']}", base_url=BASE).get_data(as_text=True)
    assert all(message in html for message in ("Test voice unavailable", "Test image unavailable", "Test model unavailable"))
    assert 'id="save-card"' in html and "Attach or replace audio" in html
    assert "Test route unavailable" in client.get("/anki", base_url=BASE).get_data(as_text=True)


def attach_to_approved(database, selection, digest):
    draft_id, revision = selection
    revision = media.attach_audio(database, draft_id, revision, digest, {"source": "manual"})
    assert drafts.approve(database, [(draft_id, revision)])[0][1] == "Approved"
    return draft_id, revision


def test_media_collision_verification_and_reuse(tmp_path):
    database, client, fake = setup(tmp_path, allow_media=True)
    digest = media.store_audio(database, sample_wave())
    desired = f"vocab_{digest}.wav"
    fake.media[desired] = b"existing unrelated bytes"
    first = attach_to_approved(database, approved(database, "novel"), digest)
    identifier = prepare_one(database, client, first)
    assert exports.send(database, client, identifier) == "confirmed"
    item = exports.list_deliveries(database)[0]
    actual = item["media_bindings"][digest]
    assert actual != desired and fake.media[desired] == b"existing unrelated bytes"
    assert fake.media[actual] == sample_wave()
    assert f"[sound:{actual}]" in fake.notes[item["remote_note_id"]]["fields"]["Gloss"]
    second = attach_to_approved(database, approved(database, "another novel"), digest)
    assert exports.send(database, client, prepare_one(database, client, second)) == "confirmed"
    assert fake.media_uploads == 1


def test_missing_local_media_blocks_export(tmp_path):
    database, client, fake = setup(tmp_path, allow_media=True)
    digest = media.store_audio(database, sample_wave())
    selection = attach_to_approved(database, approved(database, "novel"), digest)
    media.file_path(database, digest, "wav").unlink()
    outcomes = exports.prepare(database, client, [selection])
    assert outcomes[0][1] is None and "missing" in outcomes[0][2]
    assert fake.creations == 0 and fake.media_uploads == 0


def test_sequential_audio_worker_and_late_edit_protection(tmp_path):
    from threading import Event
    from vocab.tts import AudioRunner
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "cat")
    started, resume = Event(), Event()

    class Provider:
        def recipe(self, row, spoken, rate):
            return {"text": spoken or row["fields"]["term"], "language": row["language"],
                    "provider": "fixture", "model_revision": "1", "voice": "fixture", "rate": rate}

        def __call__(self, recipe):
            started.set()
            assert resume.wait(timeout=3)
            return sample_wave()

    runner = AudioRunner(database, Provider())
    runner.start([(draft["id"], draft["revision"])])
    try:
        assert started.wait(timeout=2)
        revision = drafts.update(database, draft["id"], draft["revision"],
                                 {"term": "cat", "answer": "new manual edit", "example": ""}, [], {})
    finally:
        resume.set()
    runner.thread.join(timeout=3)
    assert not runner.status()["active"]
    with storage.connection(database) as db:
        current = drafts.get(db, draft["id"])
    assert current["revision"] == revision and current["fields"]["answer"] == "new manual edit"
    assert not current["assets"]
    runner.start([(draft["id"], revision)])
    runner.thread.join(timeout=3)
    with storage.connection(database) as db:
        assert drafts.get(db, draft["id"])["assets"]


@pytest.mark.parametrize("terminal", ["failed", "missing"])
def test_terminal_media_operation_can_be_retried(tmp_path, monkeypatch, terminal):
    from vocab.anki import AnkiReadError, AnkiRPCError
    database, client, fake = setup(tmp_path, allow_media=True)
    digest = media.store_audio(database, sample_wave())
    identifier = prepare_one(database, client, attach_to_approved(database, approved(database, "retry audio"), digest))
    original = client._together

    def together(calls):
        if calls[0][0] == "operations.get" and fake.media_uploads == 1:
            fake.media.clear()
            return [AnkiRPCError(1001) if terminal == "missing" else {"state": "failed"}]
        return original(calls)

    monkeypatch.setattr(client, "_together", together)
    with pytest.raises(AnkiReadError):
        exports.send(database, client, identifier)
    assert exports.send(database, client, identifier) == "confirmed"
    assert fake.media_uploads == 2
    assert fake.creations == 1


def test_media_preview_range(tmp_path):
    from vocab.web import create_app
    from test_capture import BASE
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    data = sample_wave()
    digest = media.store_audio(database, data)
    client = create_app(database).test_client()
    response = client.get("/media/" + digest, base_url=BASE, headers={"Range": "bytes=0-15"})
    assert response.status_code == 206
    assert response.data == data[:16]
    assert response.headers["Accept-Ranges"] == "bytes"


def test_pending_media_operation_keeps_handle(tmp_path, monkeypatch):
    from vocab import anki
    database, client, fake = setup(tmp_path, allow_media=True)
    digest = media.store_audio(database, sample_wave())
    identifier = prepare_one(database, client, attach_to_approved(database, approved(database, "pending audio"), digest))
    original = client._together
    ticks = iter(range(0, 1000, 20))
    monkeypatch.setattr(anki, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(anki, "sleep", lambda _: None)

    def together(calls):
        if calls[0][0] == "operations.get":
            fake.media.clear()
            return [{"state": "running"}]
        return original(calls)

    monkeypatch.setattr(client, "_together", together)
    for _ in range(2):
        with pytest.raises(anki.AnkiReadError, match="pending"):
            exports.send(database, client, identifier)
    assert fake.media_uploads == 1 and fake.creations == 0


def test_lost_media_response_reuses_uploaded_bytes(tmp_path, monkeypatch):
    from vocab.anki import AnkiReadError
    database, client, fake = setup(tmp_path, allow_media=True)
    digest = media.store_audio(database, sample_wave())
    identifier = prepare_one(database, client, attach_to_approved(database, approved(database, "lost audio reply"), digest))
    original = client._together

    def together(calls):
        result = original(calls)
        if calls[0][0] == "media.store":
            raise AnkiReadError("fixture lost reply after upload")
        return result

    monkeypatch.setattr(client, "_together", together)
    with pytest.raises(AnkiReadError):
        exports.send(database, client, identifier)
    assert exports.send(database, client, identifier) == "confirmed"
    assert fake.media_uploads == 1 and fake.creations == 1


def test_piper_worker_disables_runtime_telemetry_before_model_load(monkeypatch):
    import sys
    from types import SimpleNamespace
    from vocab import piper_worker

    calls = []

    class Voice:
        @classmethod
        def load(cls, path, **kwargs):
            calls.append(("load", path, kwargs))
            return cls()

        def synthesize_wav(self, text, output, syn_config):
            calls.append(("synthesize", text, syn_config.length_scale))
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(b"\x01\x00" * 1600)

    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(
        disable_telemetry_events=lambda: calls.append(("disable_telemetry",))))
    monkeypatch.setitem(sys.modules, "piper_tts", SimpleNamespace(PiperVoice=Voice, SynthesisConfig=SimpleNamespace))
    monkeypatch.setattr(sys, "argv", ["piper_worker", "fixture.onnx"])
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"text":"fixture","rate":1.0}'))
    output = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
    piper_worker.main()
    assert calls == [("disable_telemetry",), ("load", "fixture.onnx", {"use_cuda": False}),
                     ("synthesize", "fixture", 1.0)]
    assert output.getvalue() == sample_wave()


def test_kokoro_provider_preserves_voice_and_pronunciation_recipe(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from vocab import tts

    (tmp_path / "kokoro-v1.0.onnx").write_bytes(b"synthetic model")
    (tmp_path / "voices-v1.0.bin").write_bytes(b"synthetic voice")
    monkeypatch.setattr(tts.util, "find_spec", lambda name: object() if name == "kokoro_onnx" else None)
    monkeypatch.setattr(tts.metadata, "version", lambda name: "0.6.1")
    calls = []

    def run(command, **kwargs):
        calls.append((command, json.loads(kwargs["input"])))
        return SimpleNamespace(stdout=sample_wave())

    monkeypatch.setattr(tts.subprocess, "run", run)
    provider = tts.KokoroProvider(tmp_path)
    recipe = provider.recipe({"language": "en", "fields": {"term": "record"}}, "I will record it.", 0.9)
    assert recipe["voice"] == "af_heart" and recipe["provider"] == "kokoro-onnx-0.6.1"
    assert recipe["text"] == "I will record it." and recipe["language"] == "en"
    assert provider(recipe) == sample_wave()
    assert calls[0][1] == {"text": "I will record it.", "voice": "af_heart", "rates": [pytest.approx(0.9 * recipe["pace"])],
                           "silence": [0, 0], "sentence_pause": 0.5, "clause_pause": 0.2}
    assert "vocab.kokoro_worker" in calls[0][0]
    with pytest.raises(ValueError, match="study language"):
        provider.recipe({"language": "de", "fields": {"term": "Wort"}})
    (tmp_path / "voices-v1.0.bin").write_bytes(b"changed synthetic voice file")
    with pytest.raises(ValueError, match="Voice files changed"):
        provider(recipe)
    assert len(calls) == 1


def test_kokoro_worker_preserves_punctuation_and_disables_telemetry(monkeypatch):
    import os
    import sys
    from types import SimpleNamespace
    from vocab import kokoro_worker

    calls = []

    class Kokoro:
        def __init__(self, model, voices):
            calls.append(("load", model, voices, os.environ.get("ONNX_PROVIDER")))

        def create_timed(self, text, **kwargs):
            calls.append(("create", text, kwargs))
            return [0.1, -0.1] * 1200, 24000, []

    monkeypatch.setenv("ONNX_PROVIDER", "test")
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(
        disable_telemetry_events=lambda: calls.append(("disable_telemetry",))))
    monkeypatch.setitem(sys.modules, "kokoro_onnx", SimpleNamespace(Kokoro=Kokoro))
    monkeypatch.setattr(sys, "argv", ["kokoro_worker", "fixture.onnx", "voices.bin"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        '{"text":"Wait, really? Yes!","voice":"af_heart","rates":[0.9],"silence":[0,0],"sentence_pause":0.5,"clause_pause":0.2}'))
    output = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
    kokoro_worker.main()
    assert calls == [
        ("disable_telemetry",),
        ("load", "fixture.onnx", "voices.bin", "CPUExecutionProvider"),
        ("create", "Wait, really? Yes!", {"voice": "af_heart", "speed": 0.9, "lang": "en-us",
                                         "sentence_pause": 0.5, "clause_pause": 0.2}),
    ]
    _, metadata = media.canonical_wave(output.getvalue())
    assert metadata == {"channels": 1, "sample_width": 2, "sample_rate": 24000, "frames": 2400}


@pytest.mark.parametrize("piper_model,expected", [("", True), ("conflict.onnx", False)])
def test_main_selects_kokoro_or_reports_conflicting_providers(tmp_path, monkeypatch, piper_model, expected):
    import signal
    from vocab import tts, web

    original_handler = signal.getsignal(signal.SIGTERM)
    monkeypatch.setenv("VOCAB_ANKI_MODE", "disabled")
    monkeypatch.setenv("VOCAB_KOKORO_VOICE", "af_heart")
    monkeypatch.setenv("VOCAB_PIPER_MODEL", piper_model)
    monkeypatch.delenv("VOCAB_ESPEAK_VOICE", raising=False)
    monkeypatch.delenv("VOCAB_DMR_MODEL", raising=False)
    monkeypatch.delenv("VOCAB_DRAW_THINGS_MODEL", raising=False)
    monkeypatch.setattr(web, "Path", lambda _: tmp_path)
    constructed = []

    def provider(root, voice):
        constructed.append((root, voice))
        return type("FixtureProvider", (), {"label": "Kokoro · Heart (American English)"})()

    def serve(app, **kwargs):
        context = {}
        with app.test_request_context("/"):
            app.update_template_context(context)
        assert context["audio_enabled"] is expected
        if expected:
            assert context["audio_provider"] == "Kokoro · Heart (American English)"
        else:
            assert context["audio_error"] == "Choose one pronunciation provider."

    monkeypatch.setattr(tts, "KokoroProvider", provider)
    monkeypatch.setattr(web, "serve", serve)
    try:
        web.main()
    finally:
        signal.signal(signal.SIGTERM, original_handler)
    assert constructed == ([(tmp_path, "af_heart")] if expected else [])


def _kokoro_fixture_provider(tmp_path, monkeypatch):
    from vocab import tts
    (tmp_path / "kokoro-v1.0.onnx").write_bytes(b"synthetic model")
    (tmp_path / "voices-v1.0.bin").write_bytes(b"synthetic voice")
    find_spec, version = tts.util.find_spec, tts.metadata.version
    monkeypatch.setattr(tts.util, "find_spec", lambda name: object() if name == "kokoro_onnx" else find_spec(name))
    monkeypatch.setattr(tts.metadata, "version", lambda name: "0.6.1" if name == "kokoro-onnx" else version(name))
    return tts.KokoroProvider(tmp_path)


@pytest.mark.parametrize("failure,expected", [("crash", "OSError"), ("timeout", "timed out")])
def test_voice_engine_failure_stops_batch_and_reports_type(tmp_path, monkeypatch, failure, expected):
    from vocab import tts
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "fixture apple\nfixture banana\nfixture pear")
    registry.process_pending(database)
    selections = [(item["id"], item["revision"]) for item in drafts.list_drafts(database)]
    provider = _kokoro_fixture_provider(tmp_path, monkeypatch)
    from contextlib import nullcontext
    monkeypatch.setattr(provider, "batch", nullcontext)
    calls = []

    def fail(command, **kwargs):
        calls.append(command)
        if failure == "timeout":
            raise tts.subprocess.TimeoutExpired(command, 30, output=b"private spoken text")
        raise tts.subprocess.CalledProcessError(1, command, output=b"VOCAB_SPEECH_ERROR:OSError",
                                                stderr=b"private spoken text")

    monkeypatch.setattr(tts.subprocess, "run", fail)
    runner = tts.AudioRunner(database, provider)
    runner.start(selections)
    runner.thread.join(3)
    status = runner.status()
    assert not status["active"] and len(calls) == 1
    assert status["not_tried"] == 2 and expected in status["error"]
    assert expected in status["results"][0][1] and "private spoken text" not in str(status)
    assert not runner.heavy_gate.locked()
    page = create_app(database, audio_runner=runner).test_client().get("/drafts", base_url=BASE)
    html = page.get_data(as_text=True)
    assert expected in html and "2 not tried" in html
    assert "private spoken text" not in html


def test_audio_batch_continues_after_draft_specific_errors(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from vocab import tts
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "German fixture", language="de")
    storage.save(database, str(uuid4()), "stale fixture\nlong fixture\nvalid fixture")
    registry.process_pending(database)
    rows = {item["fields"]["term"]: item for item in drafts.list_drafts(database)}
    provider = _kokoro_fixture_provider(tmp_path, monkeypatch)
    from contextlib import nullcontext
    monkeypatch.setattr(provider, "batch", nullcontext)
    calls = []

    def run(command, **kwargs):
        import json
        text = json.loads(kwargs["input"])["text"]
        calls.append(text)
        if text == "long fixture":
            raise tts.subprocess.CalledProcessError(1, command, output=b"VOCAB_SPEECH_ERROR:AudioTooLong")
        return SimpleNamespace(stdout=sample_wave())

    monkeypatch.setattr(tts.subprocess, "run", run)
    selected = [(rows[word]["id"], rows[word]["revision"] - (1 if word == "stale fixture" else 0))
                for word in ("German fixture", "stale fixture", "long fixture", "valid fixture")]
    runner = tts.AudioRunner(database, provider)
    runner.start(selected)
    runner.thread.join(3)
    status = runner.status()
    messages = [message for _, message in status["results"]]
    assert "study language" in messages[0]
    assert "Draft changed" in messages[1]
    assert "30 seconds" in messages[2]
    assert messages[3] == "Audio ready"
    assert status["not_tried"] == 0 and not status["error"]
    assert calls == ["long fixture", "valid fixture"]


def test_worker_reports_only_exception_type(monkeypatch):
    import sys
    from types import SimpleNamespace
    from vocab.speech_errors import run_worker
    output = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))

    def fail():
        raise OSError("private spoken text")

    with pytest.raises(SystemExit) as exc:
        run_worker(fail)
    assert exc.value.code == 1
    assert output.getvalue() == b"VOCAB_SPEECH_ERROR:OSError"


def _fake_kokoro_batch_process(monkeypatch, *, mode="normal"):
    import base64
    import sys
    from vocab import tts
    real_popen = tts.subprocess.Popen
    processes = []
    source = """
import base64, json, struct, sys, time
mode, encoded = sys.argv[1:]
for line in sys.stdin.buffer:
    request = json.loads(line)
    if mode == "timeout":
        time.sleep(5)
    if mode == "crash":
        status, payload = 1, b"OSError"
    elif request["text"] == "long fixture":
        status, payload = 2, b"AudioTooLong"
    elif request["text"] == "'":
        status, payload = 2, b"NoSpeech"
    else:
        status, payload = 0, base64.b64decode(encoded)
    sys.stdout.buffer.write(struct.pack("!BI", status, len(payload)) + payload)
    sys.stdout.buffer.flush()
    if status == 1:
        break
"""

    def start(command, **kwargs):
        assert command[-1] == "--batch"
        process = real_popen([sys.executable, "-B", "-c", source, mode,
                              base64.b64encode(sample_wave()).decode("ascii")], **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(tts.subprocess, "Popen", start)
    return processes


def test_kokoro_batch_reuses_one_process_and_cache(tmp_path, monkeypatch):
    from vocab import tts
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "fixture apple\nfixture banana\nfixture pear")
    registry.process_pending(database)
    provider = _kokoro_fixture_provider(tmp_path, monkeypatch)
    processes = _fake_kokoro_batch_process(monkeypatch)
    runner = tts.AudioRunner(database, provider)
    selections = [(item["id"], item["revision"]) for item in drafts.list_drafts(database)]
    runner.start(selections)
    runner.thread.join(5)
    assert not runner.status()["active"]
    assert len(processes) == 1 and processes[0].poll() is not None
    assert all(message == "Audio ready" for _, message in runner.results)
    runner.start([(item["id"], item["revision"]) for item in drafts.list_drafts(database)])
    runner.thread.join(5)
    assert len(processes) == 1 and all(message == "Audio ready" for _, message in runner.results)


@pytest.mark.parametrize("mode,expected", [("crash", "OSError"), ("timeout", "timed out")])
def test_kokoro_batch_process_failure_stops_and_closes(tmp_path, monkeypatch, mode, expected):
    from vocab import tts
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "fixture apple\nfixture banana")
    registry.process_pending(database)
    provider = _kokoro_fixture_provider(tmp_path, monkeypatch)
    processes = _fake_kokoro_batch_process(monkeypatch, mode=mode)
    monkeypatch.setattr(tts, "KOKORO_BATCH_TIMEOUT_SECONDS", 0.2, raising=False)
    runner = tts.AudioRunner(database, provider)
    runner.start([(item["id"], item["revision"]) for item in drafts.list_drafts(database)])
    runner.thread.join(5)
    status = runner.status()
    assert not status["active"] and len(processes) == 1
    assert processes[0].poll() is not None and not runner.heavy_gate.locked()
    assert status["not_tried"] == 1 and expected in status["error"]


def test_kokoro_batch_continues_after_long_audio(tmp_path, monkeypatch):
    from vocab import tts
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "long fixture\nvalid fixture")
    registry.process_pending(database)
    provider = _kokoro_fixture_provider(tmp_path, monkeypatch)
    processes = _fake_kokoro_batch_process(monkeypatch)
    items = {item["fields"]["term"]: item for item in drafts.list_drafts(database)}
    runner = tts.AudioRunner(database, provider)
    runner.start([(items[term]["id"], items[term]["revision"]) for term in ("long fixture", "valid fixture")])
    runner.thread.join(5)
    assert len(processes) == 1 and processes[0].poll() is not None
    assert "30 seconds" in runner.results[0][1]
    assert runner.results[1][1] == "Audio ready"


def test_kokoro_batch_stop_closes_process_after_current_item(tmp_path, monkeypatch):
    from vocab import tts
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "fixture first\nfixture second")
    registry.process_pending(database)
    provider = _kokoro_fixture_provider(tmp_path, monkeypatch)
    processes = _fake_kokoro_batch_process(monkeypatch)
    runner = tts.AudioRunner(database, provider)
    original = media.generate_audio

    def generate(*args):
        result = original(*args)
        runner.stop()
        return result

    monkeypatch.setattr(media, "generate_audio", generate)
    runner.start([(item["id"], item["revision"]) for item in drafts.list_drafts(database)])
    runner.thread.join(5)
    assert len(processes) == 1 and processes[0].poll() is not None
    assert runner.status()["not_tried"] == 1 and not runner.error
    assert runner.results[0][1] == "Audio ready"


def test_kokoro_batch_worker_classifies_only_empty_phonemes_as_item_error(monkeypatch):
    import json
    import sys
    from types import SimpleNamespace
    from vocab import kokoro_worker
    from vocab.speech_errors import BATCH_HEADER, BATCH_ITEM_ERROR, BATCH_AUDIO, BATCH_ERROR

    class Model:
        def create_timed(self, text, **kwargs):
            if text == "'":
                raise ValueError(f"Nothing to synthesize, {text!r} produced no phonemes")
            if text == "broken fixture":
                raise ValueError("Broken synthetic model")
            return [0.1, -0.1] * 1200, 24000, []

    monkeypatch.setattr(kokoro_worker, "load_model", Model)
    requests = b"".join(json.dumps({"text": text, "voice": "af_heart", "rates": [1], "silence": [0, 0],
                                    "sentence_pause": 0.5, "clause_pause": 0.2}).encode() + b"\n"
                        for text in ("'", "valid fixture", "broken fixture", "unattempted fixture"))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(requests)))
    output = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
    kokoro_worker.run_batch()
    output.seek(0)
    frames = []
    while header := output.read(BATCH_HEADER.size):
        status, size = BATCH_HEADER.unpack(header)
        frames.append((status, output.read(size)))
    assert frames[0] == (BATCH_ITEM_ERROR, b"NoSpeech")
    assert frames[1][0] == BATCH_AUDIO
    assert media.canonical_wave(frames[1][1])[1]["sample_rate"] == 24000
    assert frames[2:] == [(BATCH_ERROR, b"ValueError")]


def test_kokoro_worker_takes_the_first_pace_without_ticks(monkeypatch):
    from types import SimpleNamespace
    from vocab import kokoro_worker

    tried = []

    class Model:
        def create_timed(self, text, speed, **kwargs):
            tried.append(speed)
            return [speed / 4] * 240, 24000, [SimpleNamespace(start=0.0)]

    request = {"text": "fragile", "voice": "af_heart", "rates": [1.1, 1.05, 1.0], "silence": [0.1, 0.2],
               "sentence_pause": 0.5, "clause_pause": 0.2}
    found = iter([2, 0])
    monkeypatch.setattr(kokoro_worker, "count_ticks", lambda *args: next(found))
    _, metadata = media.canonical_wave(kokoro_worker.synthesize(Model(), request))
    assert tried == [1.1, 1.05] and metadata["frames"] == 2400 + 240 + 4800
    found = iter([3, 1, 2])
    audio, _ = kokoro_worker.cleanest(Model(), request)
    assert audio[0] == 1.05 / 4


def test_tick_check_hears_a_click_but_not_a_fading_vowel():
    np = pytest.importorskip("numpy", reason="only the voice image has numpy")
    from vocab import kokoro_worker

    time = np.arange(24000) / 24000
    fading = 0.2 * np.sin(2 * np.pi * 180 * time) * np.exp(-6 * time)
    clicked = fading.copy()
    clicked[18000:18024] += np.random.default_rng(1).normal(0, 0.05, 24)
    assert kokoro_worker.count_ticks(fading, 24000, 0.5) == 0
    assert kokoro_worker.count_ticks(clicked, 24000, 0.5) >= 1
    assert kokoro_worker.count_ticks(clicked, 24000, 0.8) == 0


def test_kokoro_no_speech_is_a_draft_error_and_next_item_is_generated(tmp_path, monkeypatch):
    from vocab import tts
    from vocab.speech_errors import SpeechEngineError, worker_type_error
    error = worker_type_error("Kokoro", b"NoSpeech")
    assert isinstance(error, ValueError) and not isinstance(error, SpeechEngineError)
    assert "produced no speech" in str(error)

    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    storage.save(database, str(uuid4()), "'\nvalid fixture")
    registry.process_pending(database)
    provider = _kokoro_fixture_provider(tmp_path, monkeypatch)
    processes = _fake_kokoro_batch_process(monkeypatch)
    items = {item["fields"]["term"]: item for item in drafts.list_drafts(database)}
    runner = tts.AudioRunner(database, provider)
    runner.start([(items[term]["id"], items[term]["revision"]) for term in ("'", "valid fixture")])
    runner.thread.join(5)
    assert len(processes) == 1 and processes[0].poll() is not None
    assert "produced no speech" in runner.results[0][1]
    assert runner.results[1][1] == "Audio ready"
    assert not runner.error and runner.status()["not_tried"] == 0


def test_damaged_upload_stops_before_the_card_is_created(tmp_path, monkeypatch):
    from vocab.anki import AnkiReadError
    database, client, fake = setup(tmp_path, allow_media=True)
    digest = media.store_audio(database, sample_wave())
    identifier = prepare_one(database, client, attach_to_approved(database, approved(database, "damaged audio"), digest))
    original = client._together

    def together(calls):
        result = original(calls)
        if calls[0][0] == "media.store":
            fake.media = {name: b"damaged" for name in fake.media}
        return result

    monkeypatch.setattr(client, "_together", together)
    with pytest.raises(AnkiReadError, match="could not be verified"):
        exports.send(database, client, identifier)
    assert fake.creations == 0 and exports.list_deliveries(database)[0]["state"] == "ready"
