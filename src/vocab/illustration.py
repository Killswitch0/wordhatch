"""Local image generation through stable-diffusion.cpp or opt-in Draw Things."""

import base64
import http.client
import json
import re
import sqlite3
from threading import Lock, Thread
from time import monotonic

from . import media, storage
from .png import canonical_png


def local_image_request(host, payload=None):
    if host not in ("host.docker.internal", "127.0.0.1"):
        raise ValueError("Draw Things must be local.")
    connection = http.client.HTTPConnection(host, 7860, timeout=180 if payload else 3)
    try:
        if payload is None:
            connection.request("GET", "/sdapi/v1/sd-models")
        else:
            connection.request("POST", "/sdapi/v1/txt2img", body=storage.encode(payload).encode(),
                               headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Draw Things returned HTTP {response.status}.")
        raw = response.read(6 * 1024 * 1024 + 1)
        if len(raw) > 6 * 1024 * 1024:
            raise ValueError("Image response exceeds the limit.")
        return json.loads(raw)
    except (OSError, http.client.HTTPException, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Local image generation unavailable or timed out. Inspect Draw Things before retrying.") from exc
    finally:
        connection.close()


class DrawThingsProvider:
    def __init__(self, model, revision, sampler, steps, guidance, request):
        if (not re.fullmatch(r"[A-Za-z0-9_.-]+\.ckpt", model) or model.startswith(".")
                or not revision.strip() or len(revision) > 200 or not sampler.strip()
                or len(sampler) > 80 or not 1 <= steps <= 40 or not 0 < guidance <= 20):
            raise ValueError("Specify a tested local checkpoint and generation settings.")
        self.model, self.revision, self.sampler = model, revision, sampler
        self.steps, self.guidance, self.request = steps, guidance, request

    def recipe(self, prompt, seed):
        if not prompt.strip() or len(prompt) > 2000 or type(seed) is not int or not 0 <= seed < 2**32:
            raise ValueError("Enter a concrete illustration prompt and a valid seed.")
        return {"provider": "draw-things-http", "model": self.model, "model_revision": self.revision,
                "prompt": prompt.strip(), "width": 512, "height": 512, "steps": self.steps,
                "sampler": self.sampler, "guidance": self.guidance, "seed": seed}

    def __call__(self, recipe):
        result = self.request(self.payload(recipe))
        images = result.get("images") if isinstance(result, dict) else None
        if not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], str):
            raise ValueError("Draw Things did not return exactly one image.")
        try:
            raw = base64.b64decode(images[0].removeprefix("data:image/png;base64,"), validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid image response encoding.") from exc
        data, metadata = canonical_png(raw)
        if (metadata["width"], metadata["height"]) != (recipe["width"], recipe["height"]):
            raise ValueError("Image dimensions differ from the requested recipe.")
        return data


    def payload(self, recipe):
        return {"model": recipe["model"], "prompt": recipe["prompt"], "width": recipe["width"],
                "height": recipe["height"], "steps": recipe["steps"], "sampler": recipe["sampler"],
                "cfg_scale": recipe["guidance"], "seed": recipe["seed"]}


class InstalledImages(DrawThingsProvider):
    """Use the local picture engine whenever it is running. Never downloads a model."""

    # For FLUX.2 klein 4B and its compact version Bonsai. Both are made for four steps without guidance
    # or negative prompts. Two steps left blurred parts.
    steps, guidance, sampler = 4, 1.0, "euler"
    settings = {"style": "film-1"}
    PROMPT = ("{}. Polished illustration in the style of a modern animated film, expressive characters, soft warm light, "
              "rich harmonious colors, one clear focal point, simple softly blurred background")

    def __init__(self, request, check_seconds=15):
        self.request, self.check_seconds = request, check_seconds
        self.checked = None
        self.model = None
        self.seen = False
        self.lock = Lock()

    def available(self):
        with self.lock:
            if self.checked is None or monotonic() - self.checked > self.check_seconds:
                try:
                    listing = self.request()
                    names = [entry.get("title") or entry.get("model_name") for entry in listing]
                    self.model = next((name for name in names if isinstance(name, str) and name), None)
                except (ValueError, AttributeError, TypeError):
                    self.model = None
                self.checked = monotonic()
                self.seen = self.seen or self.model is not None
            return self.model is not None

    @classmethod
    def current(cls, recipe):
        return all(recipe.get(key) == value for key, value in cls.settings.items())

    def recipe(self, prompt, seed):
        if not self.available():
            raise ValueError("The picture engine is not running.")
        self.revision = "local"
        return dict(super().recipe(self.PROMPT.format(prompt.strip().rstrip(".")), seed),
                    provider="stable-diffusion.cpp", **self.settings)


class ImageRunner:
    def __init__(self, database, provider, heavy_gate):
        self.database, self.provider, self.heavy_gate = database, provider, heavy_gate
        self.lock = Lock()
        self.thread = None
        self.message = None

    def start(self, draft_id, revision, prompt, seed):
        recipe = self.provider.recipe(prompt, seed)
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise ValueError("An illustration is already generating.")
            if not self.heavy_gate.acquire(blocking=False):
                raise ValueError("Another local generation task is running.")
            self.message = "Generating local illustration"
            self.thread = Thread(target=self.run, args=(draft_id, revision, recipe),
                                 daemon=True, name="image-worker")
            try:
                self.thread.start()
            except RuntimeError as exc:
                self.thread = None
                self.message = "Could not start local illustration."
                self.heavy_gate.release()
                raise ValueError(self.message) from exc

    def run(self, draft_id, revision, recipe):
        try:
            media.generate_image(self.database, draft_id, revision, recipe, self.provider)
            message = "Illustration saved. Review the result."
        except (ValueError, OSError, sqlite3.Error, RuntimeError):
            message = "Illustration unavailable or draft changed. Inspect the local engine before retrying."
        finally:
            self.heavy_gate.release()
        with self.lock:
            self.message = message

    def status(self):
        with self.lock:
            return {"active": bool(self.thread and self.thread.is_alive()), "message": self.message}

    def close(self):
        if self.thread:
            self.thread.join(timeout=5)
