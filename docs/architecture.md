# Runtime and module contracts

## Deployment

```mermaid
flowchart LR
  UI[Local browser] -->|127.0.0.1 port 8787| Web
  subgraph Docker
    subgraph One Linux process
      Web[Flask and Waitress] --> Core[Capture, registry, drafts]
      Web --> Worker[Capture and delivery workers]
      Worker --> Core
      Worker --> Client[Anki client]
    end
    Core --> Data[(Named volume)]
    Worker --> Data
    Worker -. optional .-> CPU[CPU media subprocess]
  end
  Client -->|verified local route| AC[Host AnkiConnect]
  AC --> Desktop[Anki Desktop]
  Worker -. optional local inference .-> Runtime[Host model runtime]
```

Use a multi-stage Dockerfile with a pinned Python slim base for ARM64 and x86-64 and pinned uv build stage. Keep virtual environment path and interpreter compatible across stages. The base runtime installs only Flask and Waitress with their locked dependencies. The daily Kokoro image adds the Kokoro group. Separate Piper and eSpeak targets support optional voices. Copy only allowlisted project files. Use an allowlist build context, exclude runtime data and never mount the repository at runtime. Run as an unprivileged UID with a writable, pre-owned `/data` volume and bounded temporary storage. Test ownership on a fresh volume. Do not mount the Docker socket, host home, Anki files or credential paths. Drop unneeded capabilities. No privileged mode, public proxy, telemetry or startup model pull.

The launcher uses Compose project `vocab` for routine use and `vocab-trial` for the in-memory trial. Both use the Kokoro override. Setup builds both project-tagged app images. The trial override replaces `/data` with tmpfs. Claude Code or Codex on the host supplies text, and the host stable-diffusion.cpp process pictures. Docker Model Runner with a local text model is optional. See [provider details](enrichment.md).

Compose service `app` publishes **127.0.0.1:8787:8787** only. Waitress listens on 0.0.0.0:8787 **inside the isolated bridge**. One process, no reloader or replicas. Use a fixed volume name `vocab_registry` and an exclusive application lock on it. If a previously initialized volume disappears, show explicit initialization/restore before connecting anything. A `test` profile targets the test image with synthetic fixtures, temporary storage, no published port, no production volume and network disabled. A separate opt-in test run can target an authorized synthetic integration environment. Health checks report local database readiness, independent of Anki or providers.

### Host connection gate

1. Install Desktop and AnkiConnect separately on the host. Leave the listener on 127.0.0.1:8765. No wildcard bind, broad CORS rule or forwarded add-on port. Connect only from the server. No API key handling by the coding agent. If auth is required and no approved secret provisioning exists, keep integration disabled.
2. Try `host.docker.internal:8765` from the actual Compose service using non-mutating capability checks on a disposable target. [Docker documents this name](https://docs.docker.com/desktop/features/networking/networking-how-tos), but a host-only listener may be unreachable. Container loopback in bridge mode refers to the container.
3. If bridge fails, test the opt-in [Desktop host networking](https://docs.docker.com/engine/network/drivers/host/) option (4.34+, layer 4, incompatible with Enhanced Container Isolation). Use the opt-in `docker compose -f compose.yaml -f compose.host.yaml up -d` configuration with `network_mode: host`, **no ports**, server bound to **127.0.0.1** and client targeting 127.0.0.1. It reduces isolation. Require affirmative validation of loopback reachability and lack of LAN exposure. Never weaken isolation settings automatically.
   With Docker Engine on Linux, a bridge container cannot reach a listener on the host's 127.0.0.1, so Anki needs this override there. A stand-in listener confirmed this. Real Anki on Linux is untested.
4. If neither route passes, retain offline mode. Accept exported Anki text as dated evidence of past vocabulary, never authoritative absence. Investigate a narrow approved local relay only if needed. No silent browser-to-Anki fallback. Validate no unrelated port or service. See [port publishing](https://docs.docker.com/engine/network/port-publishing), including older Engine loopback caveats.

## Small modules, introduced when used

Use plain functions and typed records. Pass a connection for a transaction and an explicit client or callable where a fake is useful. The names describe ownership, not required packages. Related modules may share a file. Tests refer to [acceptance scenarios](verification.md) and open gates to [validation](validation.md).

| Module and boundary | Contract, dependencies and ownership | Failure, invariant, non-goal and proof |
|---|---|---|
| web | Forms and small JSON endpoints call use cases with submission ID, item IDs, revisions and choices. Owns presentation, navigation and validation. Reads view queries. | Return field errors, stale-revision conflict or durable acknowledgment. No canonical state in browser or remote API proxy. Test B, G, I, K and keyboard flow. |
| storage | open, migrate, transaction, backup. sqlite3 and local paths. Owns schema version, locking and connection pragmas. | Abort failed migration and report recovery. No domain logic or ORM. Test I, M and fresh volume V1. |
| registry, parsing | save(input, options, request_id) → batch ID, parse(batch) → ordered occurrences and issues. Standard CSV/text and storage. | Raw commit first. Retry by ID. No NLP inference from arbitrary prose. Test B, I, K. Extend only with explicit parsers. |
| identity | keys(text, language) → strict key and hints. decide(candidate, evidence, policy) → category, reasons, related IDs and required action. Pure functions, Unicode and optional linguistic lookup. | No silent loss or database mutation. Missing lookup is visible. Test B–E, V3. |
| registry | record, find, resolve, save_draft, approve. Joins occurrences, observation history and receipts via SQL. Owns terms, decisions, mappings and draft revisions. | Atomic claim or attach. Reject stale edits and invalid approvals. No remote writes. Test A–E, I, J. |
| anki | probe, catalog, read_notes, read_cards, search_marker, create_deck, add_one, media. Typed HTTP records, no database. sync(client, mapping) stages and publishes observation data through storage. | Distinguish rejection, unavailable, incomplete and uncertain. No implicit write retries or arbitrary methods. Test A, J, L and V2/V4. |
| exports, decks | send(selection) and reconcile(intent) use registry, Anki and optional media. Owns immutable payloads, tags, attempt outcomes and receipts. | Check revisions and scope, block unverified delivery. No bulk fire-and-forget or edits to Anki. Test C, E, F, L, M. |
| registry, exports, autopilot | Capture worker and delivery runner, per-thread connections. Optional generation runners share one heavy-work lock. Domain tables own restart facts. | No distributed scheduler. Fail per item and preserve results. Test F, G, I, N. |
| automatic | Permission, progress and summary of one batch export. Runs on the preparation thread and uses Sender. | Compare with live Anki before each export. Any difference ends the permission. No own writes to Anki. |
| glossary, suggestions, tts, phonetics, illustration, media, png | Select local glossary fields, request a local suggestion, speak, illustrate or attach. Media verifies bytes, stores digest and produces safe references. | Suggestions can fill blank unlocked fields automatically. Changes to existing text require review. No automatic approval or delivery. Test G, H, N and V5–V7. |

### Requests and background work

Use ordinary POST/redirect/GET for saves. Example routes are POST /captures, POST /drafts/{id}/approve, POST /refresh, POST /exports and GET /work/{id}. Return the persisted resource ID immediately after commit. Poll progress only while active. Refresh from domain records after reload. Keep capture and edits short even during scans. Coalesce redundant refreshes.

Capture uses a wakeable worker over persisted batches, and delivery uses a separate sequential runner over persisted export intents. Save batch metadata or intents before signaling. Workers read persisted revisions. Report processed/total, skipped and per-item errors. Process batches in chunks, commit each completed item or bounded group. Cancel between items. Capture failures record the exception type and retain committed chunks; temporary locks get bounded retries and remain resumable. SIGTERM enters the ordinary cleanup path, and the export runner requests a stop after its current item with a bounded 30-second wait inside the 60-second Compose grace period. Never infer remote cancellation from a local timeout. Optional audio, image and language model runners share one nonconcurrent generation gate. `autopilot.py` adds two threads: Autopilot prepares cards using the existing refresh, glossary, audio and suggestion functions, and Sender runs one confirmed selection through the existing prepare and export functions. They share a lock so a refresh never overlaps sending. Neither stores state of its own, so a restart continues from the cards. User-triggered synchronous local operations remain bounded; measure refresh latency and UI contention on the actual host.

On restart reparse unfinished raw rows idempotently, discard unpublished scans and reload drafts. Present unsent approvals for explicit resume and reconcile in-flight writes. Persist completed optional outputs and recipe keys. An interrupted optional request can be requested again using its existing parameters. Piper uses a bounded child process. Model Runner and Draw Things execute outside the app and may keep models resident even after requests return. The shared lock sequences requests, while actual model unloading and combined memory pressure require V5–V7 experiments. Docker VM limits and total unified memory both matter.

## Local security

- Restrict Host (including allowed port) and Origin to the exact local UI, require a CSRF token for mutations, use SameSite cookies if needed and no broad CORS. Keep reads free of mutations and disable the debug console and remote assets. Use a restrictive CSP, nosniff and a same-origin referrer policy. Card previews use a restricted same-origin iframe with inert template rendering. [Flask security guidance](https://flask.palletsprojects.com/en/stable/web-security/) applies even on localhost. Trusted local users and processes remain a trust assumption.
- Enforce size, cell, row, decompression and request limits before expensive work. Show limits before upload. Do not acknowledge refused data as saved. Never accept archives for vocabulary. Do not interpret spreadsheets, execute formulae or automatically fetch URLs. Parameterize SQL. Escape HTML on display and export. Render imported fields as inert text. No imported scripts, CSS, templates, SVG or arbitrary links.
- Generate identifiers and paths internally, disallow symlinks and traversal, decode only validated media. Fixed executable and argument arrays, input over stdin, no shell. Restrict outbound clients to configured endpoints, disable redirects and environment proxies for local calls. Do not log payloads, source URLs, personal identifiers or secrets. Error codes, counts and durations suffice.
- The only external providers are Claude Code and Codex, through their own command line tools and logins ([exchange](enrichment.md#exchange-with-the-ai-provider)). They are equal choices. If one is installed and signed in, new words with their hints, meanings and examples are sent to it by default. If both are, nothing is sent until the learner chooses ([D31](decisions.md)). A visible box turns this off and remembers the choice ([D24](decisions.md)). The app handles no API keys. Any other external provider requires explicit opt-in, endpoint and field disclosure and cost consent. Never put secrets in this repository, database, image, browser, logs or prompts. Do not inspect secret stores. Disable unprovisioned providers. Local files and backups are private plaintext unless protected by the user’s storage.
