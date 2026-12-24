"""Optional local speech providers and one sequential pronunciation worker."""

import hashlib
from importlib import metadata, util
import json
import os
import select
from contextlib import contextmanager, nullcontext
from time import monotonic
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread

from . import drafts, media, storage
from .speech_errors import (SpeechEngineError, worker_error, worker_type_error,
                            BATCH_HEADER, BATCH_AUDIO, BATCH_ERROR, BATCH_ITEM_ERROR)


class PiperProvider:
    """Use an explicitly provisioned local voice, with no automatic download."""

    def __init__(self, root: Path, model_name: str, language: str):
        if util.find_spec("piper_tts") is None:
            raise ValueError("Piper is not installed.")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.onnx", model_name) or model_name.startswith("."):
            raise ValueError("Choose a local Piper ONNX filename.")
        self.model = root / model_name
        self.config = root / (model_name + ".json")
        self.language = language.strip().lower()
        self.version = metadata.version("piper-tts")
        if root.is_symlink() or any(path.is_symlink() or not path.is_file()
                                   for path in (self.model, self.config)):
            raise ValueError("Piper voice and configuration are unavailable.")
        digest = hashlib.sha256()
        for path in (self.model, self.config):
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
        self.model_revision = digest.hexdigest()
        self.signature = self._signature()
        self.label = "Piper · " + self.model.name

    def _signature(self):
        signature = []
        for path in (self.model, self.config):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise SpeechEngineError("Unsafe local voice file.")
            signature.append((info.st_size, info.st_mtime_ns, info.st_ino))
        return signature

    def recipe(self, draft, spoken="", rate=1.0):
        if draft["language"].split("-")[0] != self.language.split("-")[0]:
            raise ValueError("The configured voice does not match this study language.")
        return {"text": spoken.strip() or draft["fields"]["term"], "language": draft["language"],
                "provider": "piper-tts-" + self.version, "model_revision": self.model_revision,
                "voice": self.model.name, "rate": rate}

    def __call__(self, recipe):
        try:
            if self._signature() != self.signature:
                raise SpeechEngineError("Voice files changed. Restart the configured provider.")
        except OSError:
            raise SpeechEngineError("Voice files are unavailable. Restart the configured provider.") from None
        try:
            result = subprocess.run(
                [sys.executable, "-m", "vocab.piper_worker", str(self.model)],
                input=json.dumps({"text": recipe["text"], "rate": recipe["rate"]}).encode(),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=True,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            raise worker_error("Piper", exc) from None
        return result.stdout


KOKORO_BATCH_TIMEOUT_SECONDS = 30


class KokoroBatch:
    """A bounded request/response stream for one explicit group of drafts."""

    def __init__(self, model, voices):
        self.command = [sys.executable, "-m", "vocab.kokoro_worker",
                        str(model), str(voices), "--batch"]
        self.process = None

    def read_exact(self, size, deadline):
        descriptor = self.process.stdout.fileno()
        result = bytearray()
        while len(result) < size:
            remaining = deadline - monotonic()
            if remaining <= 0 or not select.select([descriptor], [], [], remaining)[0]:
                raise SpeechEngineError("Kokoro worker timed out (TimeoutExpired).")
            chunk = os.read(descriptor, size - len(result))
            if not chunk:
                raise SpeechEngineError("Kokoro worker stopped (EOFError).")
            result.extend(chunk)
        return bytes(result)

    def synthesize(self, request):
        try:
            if self.process is None:
                self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                stderr=subprocess.DEVNULL)
            deadline = monotonic() + KOKORO_BATCH_TIMEOUT_SECONDS
            self.process.stdin.write(json.dumps(request, ensure_ascii=False).encode("utf-8") + b"\n")
            self.process.stdin.flush()
            status, size = BATCH_HEADER.unpack(self.read_exact(BATCH_HEADER.size, deadline))
            limit = media.MAX_AUDIO_BYTES if status == BATCH_AUDIO else 64
            if status not in (BATCH_AUDIO, BATCH_ERROR, BATCH_ITEM_ERROR) or not 0 < size <= limit:
                raise SpeechEngineError("Kokoro worker returned an invalid response.")
            data = self.read_exact(size, deadline)
            if status != BATCH_AUDIO:
                raise worker_type_error("Kokoro", data)
            return data
        except OSError as exc:
            raise worker_error("Kokoro", exc) from None

    def interrupt(self):
        if self.process is not None and self.process.poll() is None:
            self.process.kill()

    def close(self):
        if self.process is None:
            return
        try:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.interrupt()
                self.process.wait(timeout=5)
        finally:
            self.process.stdout.close()


class KokoroProvider:
    """Full-precision Kokoro with a locally provisioned American English voice."""

    def __init__(self, root: Path, voice="af_heart"):
        if util.find_spec("kokoro_onnx") is None:
            raise ValueError("Kokoro is not installed.")
        if not re.fullmatch(r"a[fm]_[a-z]+", voice):
            raise ValueError("Choose an American English Kokoro voice.")
        self.voice = voice
        self.model = root / "kokoro-v1.0.onnx"
        self.voices = root / "voices-v1.0.bin"
        self.version = metadata.version("kokoro-onnx")
        if root.is_symlink() or any(path.is_symlink() or not path.is_file()
                                   for path in (self.model, self.voices)):
            raise ValueError("Kokoro model and voice files are unavailable.")
        digest = hashlib.sha256()
        for path in (self.model, self.voices):
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
        self.model_revision = digest.hexdigest()
        self._batch = None
        self.signature = self._signature()
        self.label = "Kokoro · Heart (American English)" if voice == "af_heart" else "Kokoro · " + voice

    def _signature(self):
        signature = []
        for path in (self.model, self.voices):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise SpeechEngineError("Unsafe local voice file.")
            signature.append((info.st_size, info.st_mtime_ns, info.st_ino))
        return signature

    # Kokoro's own speed 1.0 reads sentences at 180 to 260 words per minute, which rushes a learner.
    # Its speed steps are uneven: 0.80 is about 5% faster than 0.78, but 0.803 is already 10% faster.
    SENTENCE = {"pace": 0.80, "style": None, "sentence_pause": 0.5, "clause_pause": 0.2}
    # A long expression that is itself the word to learn keeps the calmer pace. Sentences recorded before
    # 24 December 2026 used it too, so they still count as current.
    EXPRESSION = {**SENTENCE, "pace": 0.78}
    # A single word must not be slowed down, given a full stop or the style of a longer text. Each of these made
    # the model add a sound before the word or ticks after it. The other paces are tried only if ticks remain.
    SHORT = {"silence": [0.15, 0.25], "sentence_pause": 0.5, "clause_pause": 0.2}
    WORD = {"pace": 1.1, "other_paces": [1.05, 1.0], **SHORT}
    PHRASE = {"pace": 0.9, "other_paces": [0.95, 1.0], **SHORT}

    @classmethod
    def current(cls, recipe):
        return any(all(recipe.get(key) == value for key, value in delivery.items())
                   for delivery in (cls.SENTENCE, cls.EXPRESSION, cls.WORD, cls.PHRASE))

    def recipe(self, draft, spoken="", rate=1.0):
        if draft["language"].split("-")[0] != "en":
            raise ValueError("The configured voice does not match this study language.")
        # Separate lines are separate sentences.
        spoken = spoken.strip() or draft["fields"]["term"].strip()
        lines = [line.strip() for line in spoken.splitlines() if line.strip()]
        text = " ".join([line if line[-1] in ".!?,;:" else line + "." for line in lines[:-1]] + lines[-1:])
        words = len(text.split())
        long = self.EXPRESSION if spoken == draft["fields"]["term"].strip() else self.SENTENCE
        delivery = long if words > 4 or text[-1:] in ".!?" else self.WORD if words == 1 else self.PHRASE
        return {"text": text, "language": draft["language"],
                "provider": "kokoro-onnx-" + self.version, "model_revision": self.model_revision,
                "voice": self.voice, "rate": rate, "accent": "en-us", **delivery}

    @contextmanager
    def batch(self):
        self._batch = KokoroBatch(self.model, self.voices)
        try:
            yield
        finally:
            batch, self._batch = self._batch, None
            batch.close()

    def interrupt_batch(self):
        batch = self._batch
        if batch is not None:
            batch.interrupt()

    def __call__(self, recipe):
        try:
            if self._signature() != self.signature:
                raise SpeechEngineError("Voice files changed. Restart the configured provider.")
        except OSError:
            raise SpeechEngineError("Voice files are unavailable. Restart the configured provider.") from None
        paces = [recipe["pace"], *recipe.get("other_paces", [])]
        request = {"text": recipe["text"], "voice": self.voice,
                   "rates": [min(2.0, max(0.5, recipe["rate"] * pace)) for pace in paces],
                   "silence": recipe.get("silence", [0, 0]),
                   **{name: recipe[name] for name in ("sentence_pause", "clause_pause")}}
        if self._batch is not None:
            return self._batch.synthesize(request)
        try:
            result = subprocess.run(
                [sys.executable, "-m", "vocab.kokoro_worker", str(self.model), str(self.voices)],
                input=json.dumps(request).encode(),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=True,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            raise worker_error("Kokoro", exc) from None
        return result.stdout


class EspeakProvider:
    """Use the explicitly installed Debian eSpeak NG executable and voice."""

    executable = "/usr/bin/espeak-ng"

    def __init__(self, voice, language, revision):
        self.voice, self.language = voice.strip().lower(), language.strip().lower()
        self.revision = revision.strip()
        if (not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{1,8})*", self.voice)
                or not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", self.language)
                or self.voice.split("-")[0] != self.language.split("-")[0]
                or not self.revision or len(self.revision) > 200):
            raise ValueError("Choose an eSpeak voice for the study language and a package revision.")
        try:
            listing = subprocess.run([self.executable, "--voices"], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, timeout=5, check=True)
        except (subprocess.SubprocessError, OSError) as exc:
            raise ValueError("Local eSpeak NG voices are unavailable.") from exc
        voices = {parts[1].lower() for line in listing.stdout.decode("utf-8", errors="replace").splitlines()
                  if len(parts := line.split()) >= 2 and parts[0].isdigit()}
        if self.voice not in voices:
            raise ValueError("The selected eSpeak voice is not installed.")
        self.label = "eSpeak NG · " + self.voice

    def recipe(self, draft, spoken="", rate=1.0):
        if draft["language"].split("-")[0] != self.language.split("-")[0]:
            raise ValueError("The configured voice does not match this study language.")
        return {"text": spoken.strip() or draft["fields"]["term"], "language": draft["language"],
                "provider": "espeak-ng", "model_revision": self.revision, "voice": self.voice,
                "rate": rate, "speed_wpm": round(175 * rate)}

    def __call__(self, recipe):
        try:
            with TemporaryDirectory(prefix="vocab-espeak-") as directory:
                output = Path(directory) / "speech.wav"
                subprocess.run([self.executable, "--stdin", "-b", "1", "-v", self.voice,
                                "-s", str(recipe["speed_wpm"]), "-w", str(output)],
                               input=recipe["text"].encode("utf-8"), stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15, check=True)
                if output.is_symlink() or not output.is_file():
                    raise SpeechEngineError("eSpeak produced no WAV output.")
                with output.open("rb") as stream:
                    return stream.read(media.MAX_AUDIO_BYTES+1)
        except (subprocess.SubprocessError, OSError) as exc:
            raise worker_error("eSpeak", exc) from None


class AudioRunner:
    """Process explicit selections one at a time. Successful outputs persist."""

    def __init__(self, database, provider, heavy_gate=None):
        self.database = database
        self.provider = provider
        self.lock = Lock()
        self.heavy_gate = heavy_gate or Lock()
        self.stop_requested = Event()
        self.thread = None
        self.total = 0
        self.results = []
        self.error = None

    def start(self, selections, *, spoken="", rate=1.0):
        selections = list(dict.fromkeys(selections))
        if not selections or len(selections) > 20_000:
            raise ValueError("Select vocabulary for audio.")
        if spoken and len(selections) != 1:
            raise ValueError("A spoken-text override applies to one draft.")
        if not 0.5 <= rate <= 2.0:
            raise ValueError("Choose speech speed from 0.5 to 2.")
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError("Audio generation is already running.")
            if not self.heavy_gate.acquire(blocking=False):
                raise ValueError("Another local generation task is running.")
            self.total, self.results = len(selections), []
            self.error = None
            self.stop_requested.clear()
            self.thread = Thread(target=self.run, args=(selections, spoken, rate), daemon=True,
                                 name="audio-worker")
            try:
                self.thread.start()
            except RuntimeError as exc:
                self.thread = None
                self.total = 0
                self.heavy_gate.release()
                raise ValueError("Could not start audio generation. Retry when resources are available.") from exc

    def run(self, selections, spoken, rate):
        batch = self.provider.batch() if isinstance(self.provider, KokoroProvider) and len(selections) > 1 else nullcontext()
        try:
            with batch:
                for draft_id, revision in selections:
                    if self.stop_requested.is_set():
                        break
                    try:
                        with storage.connection(self.database) as db:
                            draft = drafts.get(db, draft_id)
                        recipe = self.provider.recipe(draft, spoken, rate)
                        media.generate_audio(self.database, draft_id, revision, recipe, self.provider)
                        result = "Audio ready"
                    except SpeechEngineError as exc:
                        with self.lock:
                            self.error = str(exc)
                            self.results.append((draft_id, self.error))
                        break
                    except ValueError as exc:
                        result = str(exc)
                    except (OSError, RuntimeError, sqlite3.Error) as exc:
                        result = f"Audio unavailable ({type(exc).__name__}). Review and retry."
                    with self.lock:
                        self.results.append((draft_id, result))
        except (OSError, subprocess.SubprocessError) as exc:
            with self.lock:
                self.error = f"Speech batch cleanup failed ({type(exc).__name__})."
        finally:
            self.heavy_gate.release()

    def stop(self):
        self.stop_requested.set()

    def status(self):
        with self.lock:
            active = bool(self.thread and self.thread.is_alive())
            return {"active": active, "total": self.total, "completed": len(self.results),
                    "results": list(self.results), "error": self.error,
                    "not_tried": 0 if active else self.total - len(self.results)}

    def close(self):
        self.stop()
        if self.thread:
            self.thread.join(timeout=5)
            if self.thread.is_alive() and isinstance(self.provider, KokoroProvider):
                self.provider.interrupt_batch()
                self.thread.join(timeout=2)
