"""Content-addressed, validated local audio assets and optional generation cache."""

import hashlib
import io
import json
import os
import re
import tempfile
import wave
from datetime import datetime, timedelta, timezone

from . import storage
from .png import canonical_png

SLOTS = ("audio", "audio_meaning", "audio_example", "image")

MAX_AUDIO_BYTES = 4 * 1024 * 1024


def canonical_wave(raw):
    if not raw or len(raw) > MAX_AUDIO_BYTES:
        raise ValueError("Choose a PCM WAV file of up to 4 MiB.")
    try:
        with wave.open(io.BytesIO(raw), "rb") as source:
            channels, width, rate, frames = (
                source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getnframes())
            if (channels not in (1, 2) or width not in (1, 2, 3, 4) or not 8000 <= rate <= 48000
                    or not 0 < frames <= rate * 30 or frames * channels * width > MAX_AUDIO_BYTES - 44):
                raise ValueError("Use mono or stereo PCM audio no longer than 30 seconds.")
            data = source.readframes(frames)
            if len(data) != frames * width * channels:
                raise ValueError("WAV audio is truncated.")
    except (wave.Error, EOFError) as exc:
        raise ValueError("Invalid or unsupported WAV audio.") from exc
    result = io.BytesIO()
    with wave.open(result, "wb") as target:
        target.setnchannels(channels)
        target.setsampwidth(width)
        target.setframerate(rate)
        target.writeframes(data)
    return result.getvalue(), {"channels": channels, "sample_width": width,
                               "sample_rate": rate, "frames": frames}


def file_path(database, digest, format_name):
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or format_name not in ("wav", "mp3", "png", "jpeg"):
        raise ValueError("Invalid media reference.")
    directory = database.parent / "media"
    if directory.is_symlink():
        raise ValueError("Unsafe media directory.")
    path = directory / f"{digest}.{format_name}"
    if path.is_symlink():
        raise ValueError("Unsafe media file.")
    return path


def read_bytes(database, asset):
    path = file_path(database, asset["digest"], asset["format"])
    if not path.is_file() or path.stat().st_size != asset["byte_count"]:
        raise ValueError("Local media file is missing or damaged.")
    with path.open("rb") as stream:
        data = stream.read(MAX_AUDIO_BYTES + 1)
    if len(data) != asset["byte_count"] or hashlib.sha256(data).hexdigest() != asset["digest"]:
        raise ValueError("Local media checksum does not match.")
    return data


def store_asset(database, data, metadata, kind, format_name):
    digest = hashlib.sha256(data).hexdigest()
    path = file_path(database, digest, format_name)
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".asset-", delete_on_close=False) as temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, path)
            except FileExistsError:
                pass
    asset = {"digest": digest, "format": format_name, "byte_count": len(data)}
    read_bytes(database, asset)
    with storage.connection(database) as db:
        db.execute("""INSERT INTO asset(digest,kind,format,byte_count,metadata_json,created_at)
                      VALUES (?,?,?,?,?,?) ON CONFLICT(digest) DO NOTHING""",
                   (digest, kind, format_name, len(data), storage.encode(metadata), storage.now()))
    return digest


def store_audio(database, raw):
    data, metadata = canonical_wave(raw)
    return store_asset(database, data, metadata, "audio", "wav")


def store_image(database, raw):
    data, metadata = canonical_png(raw)
    return store_asset(database, data, metadata, "image", "png")


def get_asset(db, digest):
    row = db.execute("SELECT * FROM asset WHERE digest=?", (digest,)).fetchone()
    if not row:
        raise ValueError("Unknown media.")
    return dict(row)


def attachments(db, draft_id):
    return [dict(row, provenance=json.loads(row["provenance_json"]),
                 recipe=json.loads(row["recipe_json"]) if row["recipe_json"] else None) for row in db.execute(
        """SELECT a.*,da.slot,da.recipe_key,da.provenance_json,da.stale,r.recipe_json
           FROM draft_asset da JOIN asset a ON a.digest=da.digest
           LEFT JOIN asset_recipe r ON r.recipe_key=da.recipe_key WHERE da.draft_id=?
           ORDER BY da.slot""", (draft_id,))]


def put_asset(db, draft_id, slot, digest, provenance, recipe_key):
    db.execute("""INSERT INTO draft_asset(draft_id,slot,digest,recipe_key,provenance_json)
                  VALUES (?,?,?,?,?) ON CONFLICT(draft_id,slot) DO UPDATE SET
                  digest=excluded.digest,recipe_key=excluded.recipe_key,provenance_json=excluded.provenance_json,stale=0""",
               (draft_id, slot, digest, recipe_key, storage.encode(provenance)))


def attach_asset(database, draft_id, revision, slot, digest, provenance, recipe_key=None):
    if slot not in SLOTS:
        raise ValueError("Unknown media slot.")
    from .drafts import get
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = get(db, draft_id)
        if draft["revision"] != revision or draft["state"] not in ("draft", "approved"):
            raise ValueError("Draft changed. Review before attaching media.")
        storage.guard_term_edits(db, draft["term_id"])
        asset = get_asset(db, digest)
        if asset["kind"] != slot.split("_")[0]:
            raise ValueError("Wrong media type.")
        existing = db.execute("SELECT * FROM draft_asset WHERE draft_id=? AND slot=?", (draft_id, slot)).fetchone()
        if existing and existing["digest"] == digest and existing["recipe_key"] == recipe_key and not existing["stale"]:
            return revision
        storage.cancel_ready(db, draft_id)
        put_asset(db, draft_id, slot, digest, provenance, recipe_key)
        db.execute("""UPDATE draft SET state='draft',approved_revision=NULL,revision=revision+1,
                      updated_at=? WHERE id=?""", (storage.now(), draft_id))
        return revision + 1


def attach_audio(database, draft_id, revision, digest, provenance, recipe_key=None):
    return attach_asset(database, draft_id, revision, "audio", digest, provenance, recipe_key)


def remove_asset(database, draft_id, revision, slot):
    if slot not in SLOTS:
        raise ValueError("Unknown media slot.")
    from .drafts import get
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = get(db, draft_id)
        if draft["revision"] != revision or draft["state"] not in ("draft", "approved"):
            raise ValueError("Draft changed. Review before removing media.")
        storage.guard_term_edits(db, draft["term_id"])
        if db.execute("DELETE FROM draft_asset WHERE draft_id=? AND slot=?", (draft_id, slot)).rowcount:
            storage.cancel_ready(db, draft_id)
            db.execute("""UPDATE draft SET state='draft',approved_revision=NULL,revision=revision+1,
                          updated_at=? WHERE id=?""", (storage.now(), draft_id))


def remove_audio(database, draft_id, revision):
    remove_asset(database, draft_id, revision, "audio")


def check_audio_recipe(recipe):
    required = {"text", "language", "provider", "model_revision", "voice", "rate"}
    if not required <= recipe.keys() or any(not recipe.get(key) for key in required):
        raise ValueError("Incomplete pronunciation recipe.")
    if (not isinstance(recipe["text"], str) or len(recipe["text"]) > 500
            or type(recipe["rate"]) not in (int, float) or not 0.5 <= recipe["rate"] <= 2):
        raise ValueError("Draft changed or pronunciation request is invalid.")


def record_text(database, recipe, provider, slot):
    """Read a text out without putting it on a card. Returns (digest, recipe key)."""
    check_audio_recipe(recipe)
    return make_cached(database, recipe, provider, slot, "wav", store_audio)


def generate_audio(database, draft_id, revision, recipe, provider, slot="audio"):
    """Call an explicitly supplied offline provider on a cache miss.

    This function is tested with synthetic PCM. No voice provider is installed
    or enabled by default.
    """
    check_audio_recipe(recipe)
    with storage.connection(database) as db:
        from .drafts import get
        draft = get(db, draft_id)
        if (draft["revision"] != revision or draft["state"] not in ("draft", "approved")
                or recipe["language"] != draft["language"]):
            raise ValueError("Draft changed or pronunciation request is invalid.")
    return generate_cached(database, draft_id, revision, recipe, provider, slot, "wav", store_audio)


def check_image_recipe(recipe):
    required = {"prompt", "provider", "model_revision", "width", "height", "seed"}
    if (not required <= recipe.keys() or not isinstance(recipe.get("prompt"), str)
            or not 0 < len(recipe["prompt"]) <= 2200 or not recipe.get("provider")
            or not recipe.get("model_revision") or type(recipe.get("width")) is not int
            or type(recipe.get("height")) is not int or not 0 < recipe["width"] <= 1024
            or not 0 < recipe["height"] <= 1024 or type(recipe.get("seed")) is not int):
        raise ValueError("Incomplete or invalid image recipe.")


def generate_image(database, draft_id, revision, recipe, provider):
    """Optional image provider boundary. A new seed produces a new recipe."""
    check_image_recipe(recipe)
    with storage.connection(database) as db:
        from .drafts import get
        draft = get(db, draft_id)
        if draft["revision"] != revision or draft["state"] not in ("draft", "approved"):
            raise ValueError("Draft changed before image generation.")
    return generate_cached(database, draft_id, revision, recipe, provider, "image", "png", store_image)


def draw_image(database, recipe, provider):
    """Make a picture without putting it on a card. Returns (digest, recipe key)."""
    check_image_recipe(recipe)
    return make_cached(database, recipe, provider, "image", "png", store_image)


def generate_cached(database, draft_id, revision, recipe, provider, slot, format_name, store):
    digest, recipe_key = make_cached(database, recipe, provider, slot, format_name, store)
    attach_asset(database, draft_id, revision, slot, digest,
                 {"source": "generated", "recipe_key": recipe_key}, recipe_key)
    return digest


def make_cached(database, recipe, provider, slot, format_name, store):
    recipe_json = storage.encode(dict(recipe, format=format_name))
    recipe_key = hashlib.sha256(recipe_json.encode("utf-8")).hexdigest()
    with storage.connection(database) as db:
        cached = db.execute("SELECT digest FROM asset_recipe WHERE recipe_key=?", (recipe_key,)).fetchone()
        asset = get_asset(db, cached["digest"]) if cached else None
    if asset:
        try:
            read_bytes(database, asset)
        except ValueError:
            asset = None
    if not asset:
        digest = store(database, provider(recipe))
        with storage.connection(database) as db:
            if slot == "image":
                metadata = json.loads(get_asset(db, digest)["metadata_json"])
                if (metadata["width"], metadata["height"]) != (recipe["width"], recipe["height"]):
                    raise ValueError("Generated image dimensions differ from the requested recipe.")
            db.execute("""INSERT INTO asset_recipe(recipe_key,digest,recipe_json) VALUES (?,?,?)
                          ON CONFLICT(recipe_key) DO UPDATE SET digest=excluded.digest""",
                       (recipe_key, digest, recipe_json))
    else:
        digest = asset["digest"]
    return digest, recipe_key


def unused_assets(db, *, include_cache=False):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="microseconds")
    return [dict(row) for row in db.execute(
        """SELECT a.*, (SELECT count(*) FROM asset_recipe r WHERE r.digest=a.digest) AS recipe_count
           FROM asset a WHERE a.created_at < ?
           AND NOT EXISTS (SELECT 1 FROM draft_asset d WHERE d.digest=a.digest)
           AND NOT EXISTS (SELECT 1 FROM draft d WHERE json_extract(d.field_meta_json,'$.image.trial.digest')=a.digest)
           AND NOT EXISTS (SELECT 1 FROM draft d, json_each(d.field_meta_json,'$.image.trial.audio') t
                           WHERE json_extract(t.value,'$.digest')=a.digest)
           AND NOT EXISTS (SELECT 1 FROM asset_recipe r WHERE r.digest=a.digest AND
                           (?=0 OR EXISTS (SELECT 1 FROM draft_asset d WHERE d.recipe_key=r.recipe_key)))
           AND NOT EXISTS (SELECT 1 FROM delivery e, json_each(e.snapshot_json,'$.media') m
                           WHERE json_extract(m.value,'$.digest')=a.digest)
           ORDER BY a.created_at""", (cutoff, int(include_cache)))]
