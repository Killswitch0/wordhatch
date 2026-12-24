# SQLite contract and data lifecycle

## Storage

Use the Docker named volume at `/data`. Keep `registry.sqlite3`, `media/` and temporary staging under it. Keep rebuildable model files separate. Use one connection per thread, foreign keys on **each** connection, short busy timeout, default rollback journal with synchronous FULL initially. Avoid network shares and host-mounted live database files. SQLite [foreign keys](https://www.sqlite.org/foreignkeys.html) and [partial unique indexes](https://www.sqlite.org/partialindex.html) enforce invariants. Consider [WAL](https://www.sqlite.org/wal.html) only if measured contention warrants it, after checking the bundled SQLite patch level and backup behavior.

## Logical schema

Each row has local integer primary key `id` unless named otherwise. Arrows denote restrictive foreign keys. Required unless marked ?, JSON is validated at the boundary. UTC timestamps, integer revisions, CHECK for finite states and nonempty required strings. Remote IDs are opaque decimal text, kept out of JavaScript numeric conversions. U means unique. Introduce rows only at the phase that consumes them.

| Table | Columns and constraints | Why it exists |
|---|---|---|
| settings | key TEXT PK, value_json, revision | Small typed settings, active source UUID, expected profile, last complete scan ID, mapping revisions, scope, language and policy. `anki_profiles` keeps the binding and default note type of each profile that was set up. `auto_export:<batch id>` keeps the permission, state and summary of one automatic export. `ai_request` lists the words of the last copied request, to notice missing ones. No secrets. |
| batch | request_id U, source_kind, received_at, raw BLOB, options_json, state, issues_json | Exact accepted bytes and initial options. Capture text as received, before trimming. Retain original file bytes. No local path. Use saved/processing/partial/complete. |
| term | language, key, display, key_version, hints_json, ignored_at?, merged_into? → term, created_at. U(language,key) | One surface identity even for multiple senses. Hints are rebuildable, never unique. A merged key becomes a redirect. |
| occurrence | batch_id → batch, locator, raw_form, context_json, encountered_at, term_id? → term, decision_json, state. U(batch_id,locator) | One submitted position, including repeats. Context contains original sentence, title, URL, date, notes and original form if provided. Retain parse/review errors with nullable term. |
| draft | term_id → term, purpose, state, revision, approved_revision?, fields_json, tags_json, target_json, reason?, updated_at | A single proposed note, not one row per Anki card. Purpose defaults to empty string. Separate normalized nonempty label and reason for an exception. States draft/approved/rejected/exported. |
| scan | source, started_at, finished_at?, state, config_revision, coverage_json, counts_json | Complete, failed, running or superseded. Summary and mapping coverage, no full raw collection. |
| observation | source, note_id, slot, term_id → term, raw_form, type_id, decks_json, first_scan → scan, last_scan → scan, ended_scan? → scan, end_reason? | One interval of stable mapped form, note and card/deck evidence. Slot is a stable extraction label. Store card ID, deck ID/path and known home ID per card. Multiple notes per term are valid. |
| delivery | operation_uuid U, draft_id → draft, revision, source, group_id, snapshot_json, state, remote_note_id?, created_at, confirmed_at?, attempts_json. U(draft_id,revision) | Stable logical intent, exact mapped payload, marker, deck/type IDs, config revision, approval evidence, media bindings and attempt outcomes. One active or confirmed delivery per draft. |
| asset | digest TEXT PK, kind, format, byte_count, metadata_json, created_at | Immutable local bytes by content hash. Generation inputs and provenance accompany the reference. |
| asset_recipe | recipe_key TEXT PK, digest → asset, recipe_json | Exact reusable generation inputs and model revision. |
| draft_asset | draft_id → draft, slot, digest → asset, recipe_key? → asset_recipe, provenance_json, stale, PK(draft_id,slot) | Selected sound or picture. Slots are audio (the word), audio_meaning, audio_example and image. Staleness requires review. Retained delivery snapshots pin exported bytes. |
| deck_creation | request_id U, source, name, snapshot_json, state, deck_id?, created_at, attempts_json | Explicit deck creation intent and recovery. Unique unresolved path per source. |
| glossary_import and glossary_entry | Import source, language, raw, date; entries with import_id FK, language, key, display, answer, example | Imported dictionary rows with provenance and separate selectable senses. |
| field_suggestion | draft_id → draft, revision, field, value, provenance_json, state, created_at | Revision-bound suggested content requiring acceptance. |

Migrations 001–011 define the executable schema, including the legacy capture probe migration. Additional columns `batch.confirmed_at` and `batch.parent_batch_id` preserve import preview and reinterpretation, `term.merge_history_json` retains explicit merge decisions, `draft.field_meta_json` records per-field provenance, and under `image` the picture description, its `prompt_source` (`manual`, `external`, or none for the local AI) and the unchanged `imported_prompt`, and `delivery.media_json` binds verified remote filenames. Catalog and scope facts reside in `scan.coverage_json`. Imported historical Anki evidence uses `batch.options_json` and accepted occurrences, with no invented note IDs or live coverage.

Note-specific Anki resolutions reside in the bound collection's `settings` JSON, keyed by remote note ID and carrying the reviewed fingerprint, local decision, reason and timestamp. Applied resolutions and bounded unresolved field previews reside in the scan coverage. A successful manual mapping still produces an ordinary observation with the original mapped raw field. Historical import and batch membership derive from active occurrence decisions; the batch preparation list reads their explicit `draft_id` values and deduplicates the IDs. A fingerprint of matching draft IDs and revisions guards all-matching actions against stale selections.

Use a small JSON list of dated decisions in occurrence for corrections and overrides, not a generic event log. Use stable row/column/subindex locators. Repeated requests with identical ID and bytes return the original batch. A reused ID with different content is an error. Intentional repaste uses a fresh ID and adds encounters. Retry failed positions only. A deliberate reinterpretation saves a linked replacement batch, marks previous interpretations superseded and requires review of affected drafts. Never erase original bytes.

### Critical indexes

```sql
CREATE UNIQUE INDEX pending_purpose ON draft(term_id, purpose)
    WHERE state IN ('draft', 'approved');
CREATE UNIQUE INDEX current_slot ON observation(source, note_id, slot)
    WHERE ended_scan IS NULL;
CREATE UNIQUE INDEX protected_delivery ON delivery(draft_id)
    WHERE state IN ('ready', 'sending', 'uncertain', 'confirmed');
CREATE UNIQUE INDEX receipt_note ON delivery(source, remote_note_id)
    WHERE state = 'confirmed';
```

Also index occurrence(term_id,encountered_at), observation(term_id,source,ended_scan), draft(state,updated_at), delivery(group_id,state), scan(source,state) and draft_asset(recipe_key). Enforce approved_revision = revision and non-null when approved, and non-null remote ID plus timestamp iff confirmed (use attempts for provisional IDs). CHECK no self-redirect. Reject redirect cycles and flatten redirects in a transaction. All writes resolve to canonical term IDs. Validate source on scan joins. Add a table for mappings or hints only if queries require it.

## Atomic operations

- Commit batch raw and options before parsing. Only then acknowledge. In a short BEGIN IMMEDIATE group, claim the locator, load prior evidence, upsert the term, attach occurrence and claim at most one pending draft. Self-evidence must exclude this occurrence. On conflict reload and attach. A blank term row alone is never evidence. Use small chunks so interrupted imports resume.
- Concurrent tabs submit expected revision. Check update row count. Any change to field, media, tags, purpose or target increments revision and clears approval. Policy, mapping or observation changes require fresh checks. Protect sending/uncertain drafts against edits. Cancel a ready intent atomically before editing. Preserve snapshots. On definitive rejection close the intent and reapprove a new revision for a corrected request.
- Stage scans in memory at this scale. Publish changed intervals, issues, counts and latest complete pointer in one transaction. Old scan remains usable on failure. A changed deck path closes an interval and opens another without losing vocabulary. Distinguish removed note, changed field, changed mapping, moved deck and unknown coverage. Never infer deletion from missing coverage.
- Persist intent before any side effect. Commit sending **before** the note request. Finalize receipt and exported draft together after verification. Read receipt facts immediately even before the next scan. Perform no HTTP, parsing or inference while holding a write transaction. See [delivery rules](anki.md).
- Corrections attach a new interpretation to the occurrence with original decision retained. A typo must not poison matching forever. Exclude superseded decisions from suppression. For merge, preview collisions, refuse unresolved exports, resolve conflicting pending purposes explicitly, then redirect and move open work. Preserve original closed receipts and observations through the redirect chain. Never merge Anki notes. Unignore explicitly. No automatic purging.

### Derive answers

First/last collected = min/max occurrence date, distinct from first/last observed in Anki. Seen = valid occurrence, observation or receipt. Current = open observation under verified coverage as of its scan, plus newly verified receipts labeled with verification time. Former = historical evidence and later complete negative evidence. Count by distinct note, list all decks. A changed word can disappear while its old note ID still exists. Pending = open draft or unfinished occurrence. Ignored is independent. A term can be exported, ignored and currently absent simultaneously. Never infer familiarity from any of these.

## Migrations and recovery

Number SQL migrations and track PRAGMA user_version. Serialize at startup, take a consistent copy before each upgrade, execute each forward migration transactionally and verify foreign_key_check and integrity_check. Refuse unknown newer versions. Rehearse with an old fixture. Restore the prior backup and matching image on failure.

## Operator workflow

The maintenance commands use the application image and volume lock to stream a backup with the app stopped. The archive contains a SQLite backup via [the backup API](https://www.sqlite.org/backup.html), registered assets, schema and app versions, counts and checksums. Keep a private copy outside Docker and source control. Back up before upgrades and periodically after meaningful changes. Never use volume deletion as recovery. Python-level archive and restore tests pass with synthetic data; Docker recreation remains a validation gate.

The current safety bounds are 1 GiB of database data, 1 GiB of media, 50,000 media entries and a 16 MiB manifest, with additional archive overhead allowed. The bounds apply equally to backup and restore and are checked before streaming success. The manifest size supports thousands of small assets; a 650-asset round trip is covered by regression tests. Revisit the byte limits if a growing media collection reaches them. Provide enough free volume storage for staging and archive verification.

Restore into a **fresh** volume with app stopped. Validate allowed member names, sizes, types, digests, schema, integrity, foreign keys, counts and a sample asset. Start offline, verify history and pending work and keep the old volume until accepted. An older backup can predate successful exports. Require a fresh scan and review of matching notes and operation tags before new sends, even for ready intents. No automatic replay. Anki's own backups remain separate. Offer UTF-8 JSONL of terms, occurrences, decisions and receipts plus plain TSV of approved fields for portability. A spreadsheet-safe derivative must never replace raw data.

### Maintenance commands

Run from the project folder. Stop the daily/trial launcher and any separately started base Compose app before accessing the shared volume. Use a new filename and a fresh volume name for every restore. The commands have been exercised through synthetic Python fixtures; the named-volume Docker rehearsal remains open.

```sh
./vocab stop
docker compose --env-file /dev/null stop
mkdir -p backups
umask 077
set -o noclobber
docker compose --env-file /dev/null run --rm --build -T app python -m vocab.maintenance backup > backups/registry-backup.zip
docker compose --env-file /dev/null run --rm -T app python -m vocab.maintenance jsonl > backups/registry.jsonl
docker compose --env-file /dev/null run --rm -T app python -m vocab.maintenance tsv > backups/approved.tsv
VOCAB_VOLUME_NAME=vocab_registry_restored docker compose --env-file /dev/null run --rm -T app python -m vocab.maintenance restore < backups/registry-backup.zip
VOCAB_VOLUME_NAME=vocab_registry_restored VOCAB_ANKI_MODE=disabled docker compose --env-file /dev/null up -d
```

Keep the original volume. Review the restored copy and stop it before restarting the daily app.

### Local media cleanup

With the app stopped, preview registered assets older than one day that have no protected references:

```sh
docker compose --env-file /dev/null run --rm -T app python -m vocab.maintenance media-unused
```

Add `--include-cache` to consider old unused generation recipes as well. Deleting cached assets can slow later regeneration. After reviewing the count and bytes, remove only explicitly chosen digests with:

```sh
docker compose --env-file /dev/null run --rm -T app python -m vocab.maintenance media-prune --digest YOUR_SELECTED_DIGEST --confirm
```

Pass `--include-cache` again for a selected cached asset. Attached media and retained delivery snapshots are protected. This command evaluates registered assets; files without asset records are outside its inventory. Anki media is outside this maintenance workflow.
