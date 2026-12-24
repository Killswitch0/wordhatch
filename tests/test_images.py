import io
import base64
import struct
import zlib

import pytest

from vocab import drafts, exports, maintenance, media, storage
from vocab.png import SIGNATURE, canonical_png, chunk
from vocab.illustration import DrawThingsProvider
from test_capture import BASE
from test_exports import setup, approved, prepare_one
from test_media import capture, sample_wave, attach_to_approved
from vocab.web import create_app


def fixture_png():
    header = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    row = b"\0" + b"\x11\x22\x33" * 2
    return (SIGNATURE + chunk(b"IHDR", header) + chunk(b"tEXt", b"Comment\0Synthetic fixture")
            + chunk(b"IDAT", zlib.compress(row * 2)) + chunk(b"IEND", b""))


def test_png_rebuild_strips_metadata_and_rejects_corruption():
    raw = fixture_png()
    canonical, metadata = canonical_png(raw)
    assert b"Synthetic fixture" not in canonical
    assert metadata == {"width": 2, "height": 2, "color": "rgb"}
    assert canonical_png(canonical)[0] == canonical
    with pytest.raises(ValueError, match="checksum"):
        canonical_png(raw[:-5] + bytes([raw[-5] ^ 1]) + raw[-4:])
    header = struct.pack(">IIBBBBB", 10000, 2, 8, 2, 0, 0, 0)
    with pytest.raises(ValueError, match="1024"):
        canonical_png(SIGNATURE + chunk(b"IHDR", header) + chunk(b"IEND", b""))


def test_image_preview_cache_and_backup(tmp_path):
    directory = tmp_path / "original"
    database = directory / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "cat")
    recipe = {"prompt": "synthetic illustration", "provider": "fixture", "model_revision": "1",
              "width": 2, "height": 2, "seed": 123}
    calls = []
    def provider(options):
        calls.append(options)
        return fixture_png()
    digest = media.generate_image(database, draft["id"], 1, recipe, provider)
    assert media.generate_image(database, draft["id"], 2, recipe, provider) == digest
    assert len(calls) == 1
    media.generate_image(database, draft["id"], 2, dict(recipe, seed=124), provider)
    assert len(calls) == 2
    web = create_app(database).test_client()
    response = web.get(f"/media/{digest}", base_url=BASE)
    assert response.status_code == 200 and response.mimetype == "image/png"
    assert b"Synthetic fixture" not in response.data
    archive = io.BytesIO()
    maintenance.backup(directory, archive)
    archive.seek(0)
    restored = tmp_path / "restored"
    maintenance.restore(restored, archive)
    with storage.connection(restored / "registry.sqlite3") as db:
        asset = media.get_asset(db, digest)
    assert media.read_bytes(restored / "registry.sqlite3", asset) == response.data


def test_image_and_audio_export_and_history_pins_media(tmp_path):
    database, client, fake = setup(tmp_path, allow_media=True)
    audio = media.store_audio(database, sample_wave())
    image = media.store_image(database, fixture_png())
    draft_id, revision = attach_to_approved(database, approved(database, "novel"), audio)
    revision = media.attach_asset(database, draft_id, revision, "image", image, {"source": "manual"})
    assert drafts.approve(database, [(draft_id, revision)])[0][1] == "Approved"
    identifier = prepare_one(database, client, (draft_id, revision))
    assert exports.send(database, client, identifier) == "confirmed"
    item = exports.list_deliveries(database)[0]
    answer = fake.notes[item["remote_note_id"]]["fields"]["Gloss"]
    assert '[sound:vocab_' in answer and '<img src="vocab_' in answer
    assert len(fake.media) == 2


def test_prune_requires_old_unreferenced_assets(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "cat")
    used = media.store_image(database, fixture_png())
    unused = media.store_audio(database, sample_wave())
    media.attach_asset(database, draft["id"], 1, "image", used, {"source": "manual"})
    with storage.connection(database) as db:
        db.execute("UPDATE asset SET created_at='2020-01-01T00:00:00+00:00'")
    preview = maintenance.media_unused(tmp_path)
    assert preview["count"] == 1 and preview["assets"][0]["digest"] == unused
    with pytest.raises(ValueError, match="referenced"):
        maintenance.prune_media(tmp_path, [used])
    assert maintenance.prune_media(tmp_path, [unused]) == 1
    assert media.file_path(database, used, "png").exists()
    assert not media.file_path(database, unused, "wav").exists()


def test_experimental_draw_things_contract(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "cat")
    header = struct.pack(">IIBBBBB", 512, 512, 8, 2, 0, 0, 0)
    raw = SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(
        (b"\0" + b"\x21\x30\x40" * 512) * 512)) + chunk(b"IEND", b"")
    calls = []
    def request(payload):
        calls.append(payload)
        return {"images": [base64.b64encode(raw).decode()]}
    provider = DrawThingsProvider("fixture.ckpt", "fixture-1", "Fixture sampler", 12, 4, request)
    recipe = provider.recipe("an illustration of a cat", 42)
    digest = media.generate_image(database, draft["id"], 1, recipe, provider)
    assert calls == [{"model": "fixture.ckpt", "prompt": "an illustration of a cat",
                      "width": 512, "height": 512, "steps": 12, "sampler": "Fixture sampler",
                      "cfg_scale": 4, "seed": 42}]
    assert media.generate_image(database, draft["id"], 2, recipe, provider) == digest
    assert len(calls) == 1
    failed = DrawThingsProvider("fixture.ckpt", "fixture-1", "Fixture sampler", 12, 4,
                                lambda payload: {"images": []})
    with pytest.raises(ValueError, match="exactly one"):
        media.generate_image(database, draft["id"], 2, failed.recipe("other scene", 43), failed)


def test_image_only_editor_does_not_offer_audio_remove(tmp_path):
    database = tmp_path / "registry.sqlite3"
    storage.initialize(database)
    draft = capture(database, "image only fixture")
    image = media.store_image(database, fixture_png())
    media.attach_asset(database, draft["id"], draft["revision"], "image", image, {"source": "manual"})
    page = create_app(database).test_client().get(f"/drafts/{draft['id']}", base_url=BASE).get_data(as_text=True)
    assert "Remove image" in page and "Remove audio" not in page
