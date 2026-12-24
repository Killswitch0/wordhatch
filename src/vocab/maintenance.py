"""Portable local backup and export commands. Run with the application stopped."""

import argparse
import base64
from contextlib import closing
import csv
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import zipfile

from . import storage, media

MAX_DATABASE_BYTES = 1024 * 1024 * 1024
MAX_MEDIA_BYTES = 1024 * 1024 * 1024
MAX_ASSETS = 50_000
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
# Allow the validated database and media plus ZIP metadata, compression
# overhead and the manifest itself. Many small assets have nontrivial headers.
MAX_ARCHIVE_BYTES = MAX_DATABASE_BYTES + MAX_MEDIA_BYTES + MAX_MANIFEST_BYTES + 64 * 1024 * 1024
TABLES = ("batch", "term", "occurrence", "draft", "scan", "observation", "delivery", "deck_creation",
          "glossary_import", "glossary_entry", "asset", "asset_recipe", "draft_asset",
          "field_suggestion", "settings")


def schema_records(db):
    return [(kind, name, table, re.sub(r"\s+", " ", sql or "").strip())
            for kind, name, table, sql in db.execute(
                """SELECT type,name,tbl_name,sql FROM sqlite_master
                   WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name""")]


def expected_schema(version):
    with closing(sqlite3.connect(":memory:")) as db:
        for migration in sorted(storage.MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))[:version]:
            db.executescript(migration.read_text(encoding="utf-8"))
        return schema_records(db)


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def database_manifest(path):
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Database integrity check failed.")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        supported = len(list(storage.MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")))
        if version < 1 or version > supported:
            raise ValueError("Unsupported backup schema version.")
        if schema_records(db) != expected_schema(version):
            raise ValueError("Backup schema differs from its numbered migrations.")
        schema = db.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
        if any(kind not in ("table", "index") or
               (kind == "table" and (name not in TABLES or not sql.upper().startswith("CREATE TABLE")))
               for kind, name, sql in schema):
            raise ValueError("Unexpected database schema object.")
        names = {name for kind, name, sql in schema if kind == "table"}
        if not {"batch", "occurrence"} <= names:
            raise ValueError("Missing registry tables.")
        counts = {name: db.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
                  for name in TABLES if name in names}
        assets = ([{"digest": row[0], "format": row[1], "byte_count": row[2]}
                   for row in db.execute("SELECT digest,format,byte_count FROM asset ORDER BY digest")]
                  if "asset" in names else None)
    manifest = {"format": 1, "schema_version": version, "app_version": "0.1.0",
                "sha256": checksum(path), "bytes": path.stat().st_size, "counts": counts}
    if assets is not None:
        manifest["assets"] = assets
    return manifest


def asset_members(manifest):
    assets = manifest.get("assets", [])
    if not isinstance(assets, list) or len(assets) > MAX_ASSETS:
        raise ValueError("Invalid media manifest.")
    entries = {}
    total = 0
    for asset in assets:
        if (not isinstance(asset, dict) or not isinstance(asset.get("digest"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", asset["digest"])
                or asset.get("format") not in ("wav", "mp3", "png", "jpeg")
                or type(asset.get("byte_count")) is not int
                or not 0 < asset["byte_count"] <= media.MAX_AUDIO_BYTES):
            raise ValueError("Invalid media manifest entry.")
        name = f"media/{asset['digest']}.{asset['format']}"
        if name in entries:
            raise ValueError("Duplicate media manifest entry.")
        entries[name] = asset
        total += asset["byte_count"]
    if total > MAX_MEDIA_BYTES:
        raise ValueError("Media backup exceeds the size limit.")
    return entries


def validate_archive(archive, destination):
    with zipfile.ZipFile(archive, "r") as bundle:
        members = bundle.infolist()
        names = {member.filename for member in members}
        if len(members) != len(names) or not {"registry.sqlite3", "manifest.json"} <= names:
            raise ValueError("Unexpected backup files.")
        for member in members:
            mode = member.external_attr >> 16
            if member.is_dir() or stat.S_ISLNK(mode) or member.flag_bits & 1:
                raise ValueError("Unsupported backup member.")
        if bundle.getinfo("manifest.json").file_size > MAX_MANIFEST_BYTES:
            raise ValueError("Backup manifest too large.")
        manifest = json.loads(bundle.read("manifest.json"))
        if not isinstance(manifest, dict) or not isinstance(manifest.get("app_version"), str):
            raise ValueError("Invalid backup manifest.")
        assets = asset_members(manifest)
        if names != {"registry.sqlite3", "manifest.json", *assets}:
            raise ValueError("Unexpected backup files.")
        member = bundle.getinfo("registry.sqlite3")
        if member.file_size > MAX_DATABASE_BYTES or member.file_size != manifest.get("bytes"):
            raise ValueError("Backup database size is invalid.")
        with bundle.open(member) as source, destination.open("xb") as target:
            total = 0
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                total += len(chunk)
                if total > MAX_DATABASE_BYTES:
                    raise ValueError("Backup database exceeds the limit.")
                target.write(chunk)
        verified = database_manifest(destination)
        verified["app_version"] = manifest["app_version"]
        if verified != manifest:
            raise ValueError("Backup checksum, schema or counts do not match.")
        if assets:
            extracted = destination.parent / (destination.stem + "-media")
            extracted.mkdir()
            for name, asset in assets.items():
                if bundle.getinfo(name).file_size != asset["byte_count"]:
                    raise ValueError("Media member size does not match.")
                data = bundle.read(name)
                if hashlib.sha256(data).hexdigest() != asset["digest"]:
                    raise ValueError("Media member checksum does not match.")
                if asset["format"] == "wav":
                    canonical, _ = media.canonical_wave(data)
                elif asset["format"] == "png":
                    canonical, _ = media.canonical_png(data)
                else:
                    raise ValueError("Unsupported backup media encoding.")
                if canonical != data:
                    raise ValueError("Backup media is not in its validated canonical format.")
                with (extracted / name.removeprefix("media/")).open("xb") as output:
                    output.write(data)
    return manifest


def backup(directory, output):
    database = directory / "registry.sqlite3"
    if not database.is_file() or database.is_symlink():
        raise ValueError("No registry database to back up.")
    with storage.exclusive_writer(directory), tempfile.TemporaryDirectory(dir=directory) as scratch:
        stage = Path(scratch)
        copy = stage / "copy.sqlite3"
        with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(copy)) as target:
                source.backup(target)
        manifest = database_manifest(copy)
        if manifest["bytes"] > MAX_DATABASE_BYTES:
            raise ValueError("Backup database exceeds the size limit.")
        manifest_text = storage.encode(manifest)
        if len(manifest_text.encode("utf-8")) > MAX_MANIFEST_BYTES:
            raise ValueError("Backup manifest too large.")
        members = asset_members(manifest)
        archive = stage / "backup.zip"
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.write(copy, "registry.sqlite3")
            bundle.writestr("manifest.json", manifest_text)
            for name, asset in members.items():
                bundle.writestr(name, media.read_bytes(database, asset))
        validate_archive(archive, stage / "verified.sqlite3")
        with archive.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                output.write(chunk)
        output.flush()
        return manifest


def restore(directory, source):
    database = directory / "registry.sqlite3"
    with storage.exclusive_writer(directory):
        if any(path.name != "app.lock" for path in directory.iterdir()):
            raise ValueError("Restore requires a fresh data volume.")
        with tempfile.TemporaryDirectory(dir=directory) as scratch:
            stage = Path(scratch)
            archive = stage / "backup.zip"
            with archive.open("xb") as target:
                total = 0
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    total += len(chunk)
                    if total > MAX_ARCHIVE_BYTES:
                        raise ValueError("Backup archive exceeds the limit.")
                    target.write(chunk)
            candidate = stage / "restored.sqlite3"
            manifest = validate_archive(archive, candidate)
            storage.initialize(candidate)
            with storage.connection(candidate) as db:
                db.execute("""INSERT INTO settings(key,value_json,revision) VALUES ('restore_review_required','true',1)
                              ON CONFLICT(key) DO UPDATE SET value_json='true',revision=revision+1""")
                for table in ("delivery", "deck_creation"):
                    db.execute(f"""UPDATE {table} SET state='uncertain',
                                attempts_json=json_insert(attempts_json,'$[#]',json(?))
                                WHERE state IN ('ready','sending','uncertain')""",
                               (storage.encode({"event": "restored for reconciliation", "at": storage.now()}),))
            database_manifest(candidate)
            extracted = stage / "restored-media"
            if extracted.exists():
                extracted.rename(directory / "media")
            os.link(candidate, database)
        return manifest


def portable(directory, output, format_name):
    database = directory / "registry.sqlite3"
    if not database.is_file() or database.is_symlink():
        raise ValueError("No registry database to export.")
    with storage.exclusive_writer(directory), storage.connection(database) as db:
        if format_name == "jsonl":
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            for name in TABLES:
                if name not in names:
                    continue
                for row in db.execute(f"SELECT * FROM {name}"):
                    data = {key: ({"base64": base64.b64encode(value).decode()} if isinstance(value, bytes)
                                  else value) for key, value in dict(row).items()}
                    output.write(storage.encode({"table": name, "record": data}) + "\n")
        else:
            writer = csv.writer(output, delimiter="\t", lineterminator="\n")
            writer.writerow(["Term", "Answer", "Example", "Tags"])
            for row in db.execute("SELECT fields_json,tags_json FROM draft WHERE state = 'approved' ORDER BY id"):
                fields = json.loads(row["fields_json"])
                values = [fields.get(key, "") for key in ("term", "answer", "example")]
                values.append(" ".join(json.loads(row["tags_json"])))
                writer.writerow(["'" + value if value.lstrip().startswith(("=", "+", "-", "@"))
                                 else value for value in values])
        output.flush()


def media_unused(directory, *, include_cache=False):
    database = directory / "registry.sqlite3"
    if not database.is_file() or database.is_symlink():
        raise ValueError("No registry database.")
    with storage.exclusive_writer(directory), storage.connection(database) as db:
        assets = media.unused_assets(db, include_cache=include_cache)
    return {"count": len(assets), "bytes": sum(asset["byte_count"] for asset in assets),
            "assets": [{"digest": asset["digest"], "format": asset["format"],
                        "bytes": asset["byte_count"], "cached_recipes": asset["recipe_count"]} for asset in assets]}


def prune_media(directory, digests, *, include_cache=False):
    database = directory / "registry.sqlite3"
    if not digests or not database.is_file() or database.is_symlink():
        raise ValueError("Select unused asset digests from a preview.")
    with storage.exclusive_writer(directory):
        with storage.connection(database) as db:
            db.execute("BEGIN IMMEDIATE")
            eligible = {asset["digest"]: asset for asset in media.unused_assets(db, include_cache=include_cache)}
            if not set(digests) <= eligible.keys():
                raise ValueError("An asset is referenced, too recent, or unknown. Refresh the preview.")
            paths = [media.file_path(database, digest, eligible[digest]["format"])
                     for digest in dict.fromkeys(digests)]
            for digest in dict.fromkeys(digests):
                if include_cache:
                    db.execute("DELETE FROM asset_recipe WHERE digest=?", (digest,))
                db.execute("DELETE FROM asset WHERE digest=?", (digest,))
        # No application can run against this volume while the lock is held.
        # A crash after deleting metadata can leave an unreferenced file only.
        for path in paths:
            path.unlink(missing_ok=True)
    return len(paths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("backup", "restore", "jsonl", "tsv", "media-unused", "media-prune"))
    parser.add_argument("--data-dir", type=Path, default=Path("/data"))
    parser.add_argument("--digest", action="append", default=[])
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--include-cache", action="store_true", help="Include old unattached generation cache entries in media preview or pruning.")
    args = parser.parse_args()
    try:
        if args.command == "backup":
            backup(args.data_dir, sys.stdout.buffer)
        elif args.command == "restore":
            restore(args.data_dir, sys.stdin.buffer)
            print("Restore verified. Review the registry offline before exporting.", file=sys.stderr)
        elif args.command == "media-unused":
            print(storage.encode(media_unused(args.data_dir, include_cache=args.include_cache)))
        elif args.command == "media-prune":
            if not args.confirm:
                raise ValueError("Preview unused assets first, then explicitly confirm selected digests.")
            print(f"Pruned {prune_media(args.data_dir, args.digest, include_cache=args.include_cache)} unused assets.")
        else:
            portable(args.data_dir, sys.stdout, args.command)
    except (ValueError, OSError, RuntimeError, sqlite3.Error, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Maintenance failed: {exc}\n")


if __name__ == "__main__":
    main()
