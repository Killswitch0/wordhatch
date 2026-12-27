# Open questions and validation gates

**23 December 2026.** Earlier Docker, Chrome, disposable-profile and real-generation checks passed as described below. Named-volume recreation, interrupted real Anki sends, playback and appearance in Anki, Safari/Firefox, and the latest image quality review remain open. See the [current roadmap](roadmap.md) for status. The sections below preserve dated experimental evidence and earlier open questions. Record evidence here with date, versions, architecture, fixture, observed result, decision and remaining risk. Keep all records free of private content. [Roadmap](roadmap.md) tracks feature completion separately.

## Questions and defaults

| Question | Resolution and impact |
|---|---|
| Can this Mac run the planned image and reach loopback? | Local V1/V2 required for Docker and live connectivity respectively. Keep offline path useful. Do not inspect host configurations or credentials. |
| Desktop/add-on version, available methods, profile and normal deck detection? | V2 blocks live writes. Use synthetic fixtures until authorized. User selects the intended profile in Desktop. |
| Actual note types, fields, mixed languages, clozes, shared types or templates? | User maps them in the running app during onboarding. Blocks claims of full real coverage only. No project agent access to a personal collection. |
| Study language, translation language and regional policy? | Suggest English from examples, require visible confirmation or choice. Translation off until selected. No locale inference from the computer. Other languages start conservative. |
| Preferred front/back, tags and included decks? | Default plain term and one gloss, optional example, all mapped decks, existing regular note type. User previews before first export. |
| Different senses and former vocabulary? | Default warn/block repeats with explicit labeled exceptions. Confirm preference in UI. No phase blocked. |
| Are operation tags acceptable? | Explain before first export. If declined, require an alternative verified marker field or idempotent API and revise V4 before writes. |
| RAM, available model storage and desired host helpers? | User can supply memory tier and Docker limit without filesystem inspection. Conservative 8 GB policy until known. Deferred to media/LLM trials. |
| Accent, target devices, acceptable audio and image latency? | User preference before choosing a voice and enabling batch media. Test actual playback and set acceptable wait after comparison. |
| Any paid API, model license issue, external transfer or weakened isolation? | Off. Requires explicit decision and policy-compatible setup before relevant extension. Does not block core. |

## Experiments

**V1 · Docker and UI.** Within approved workspace and permitted execution, build a minimal ARM64 Compose image with one Flask form, SQLite and pytest. Check architecture inside the image, lock reproducibility, SQLite version, file ownership, volume persistence across stop and container recreation, offline operation after build and refused second writer. Verify UI is usable via loopback only using a controlled test, never probe unrelated hosts. In a temporary volume, submit a phrase and 4,000 synthetic rows while a delayed worker runs. Record startup to first usable form, commit latency versus full parse and ability to type. No frontend comparison unless form interactions actually fail. Pass when capture is responsive and committed data survives recreation.

### V1 evidence · 22 December 2026

- Created ARM64 Compose targets for app and tests, pinned Python 3.13.18-slim-bookworm and uv 0.9.11 image tags, and generated a universal uv lock from public PyPI metadata. The lock resolved 15 packages, including Flask 3.1.3, Waitress 3.0.2 and pytest 9.2.0. Offline lock check passed.
- On the approved Mac workspace, Python 3.13.5 reported arm64 and SQLite 3.53.2. Six tests passed in 0.81 seconds. They cover lossless capture, request replay, changed payload conflict, escaped HTML, Host and Origin restrictions, failed saves, a 4,000-line synthetic batch, an exclusive writer lock, and a real loopback Waitress request followed by a process restart. The test client reached its first form in 0.003 seconds and saved the 4,000-line batch in 0.004 seconds while a separate delayed task was active. Waitress subprocess readiness was 0.262 and 0.256 seconds. These are host measurements.
- The prototype intentionally uses a small capture_probe table. Phase 1a must preserve any saved prototype rows when introducing numbered migrations. The delayed task is a synthetic reader test, and parsing and persistent queues belong to later slices.
- Docker runtime remains unverified. The user's global security policy protects the entire personal Docker configuration directory. [Docker Desktop's documented Mac socket setup](https://docs.docker.com/desktop/setup/install/mac-permission-requirements) ordinarily uses that directory, including through the system socket symlink. No Docker daemon, configuration or credential access was attempted. The host tests used an isolated workspace-local dependency installation and synthetic SQLite files.
- With a policy-compliant Docker endpoint available, run the README commands. Verify the ARM64 interpreter, clean volume ownership, health, loopback binding, test tmpfs isolation and restart/recreation persistence using a disposable synthetic target. Confirm that a second writer is rejected. Full V1 acceptance remains pending until those checks pass.

**V2 · Anki round trip, read only.** On an explicitly authorized isolated synthetic setup only, user opens the disposable profile and confirms the target. Install add-on via Desktop, verify upstream release and supported Desktop versions, probe the [two possible transports](architecture.md) with a nonmutating version/schema request. Stop if profile identity cannot be established before collection reads. Check official upstream against installed behavior, especially v1 versus compatibility, responses, pagination, original deck evidence and limits. Choose one adapter. Verify complete discovery against known counts and sampled inert field projections. Measure 50/100/250-ID search pages, clamping bulk chunks to advertised limits, and record requests, response size and wall time. Introduce sibling cards, custom fields, HTML, filtered decks and an interrupted read. No false removal allowed. If blocked, keep fixtures and record the exact missing proof.

### V2 evidence · 22 December 2026

- The public maintainer repository is active. Verified the published machine-readable schema at [bf0684b15c02406849f505a9b258f2c040c28dd4](https://github.com/FooSoft/anki-connect/blob/bf0684b15c02406849f505a9b258f2c040c28dd4/api-v1.schema.json). Selected JSON-RPC v1. The nine read methods in [the contract](anki.md) have synchronous completion and no undo effects. The schema specifies a maximum bulk size of 100, search page size of 1000 and request size of 16 MiB. Actual installed limits must come from api.describe.
- src/vocab/anki.py implements a read-only probe. tests/anki_fixture.py generates synthetic note types, note/card associations, HTML fields, duplicate surfaces, cloze data, filtered cards and IDs beyond JavaScript's safe integer range. The tests exercise the exact JSON envelope, session parameters, pagination and indexed bulk outcomes. Wrong profile, unavailable methods, incomplete items, malformed replies, changed IDs and changed profile/membership fail the probe. Transport rejection, invalid JSON and attempted write methods are also covered. It returns only candidate in-memory data and has no application entry point.
- On the Mac's workspace-local Python 3.13.5, 28 total tests passed in 1.55 seconds. A local HTTP fixture used an automatically assigned loopback port. The larger in-memory fixture contained 4000 notes and 4001 cards. Page/chunk request size 50 yielded 332 requests and 3,111,761 response bytes in 0.058 s. Size 100 yielded 172 requests and 3,101,382 bytes in 0.056 s. Requested size 250 capped bulk calls at 100, yielding 124 requests and 3,097,206 bytes in 0.056 s. These are synthetic JSON processing measurements, not Desktop latency. Start with size 100 for live trials.
- Actual Desktop/add-on version, profile binding, sentinel, Docker-to-host route, installed method availability, note structures and scan latency remain unverified. The security policy permits project-local synthetic fixtures and prohibits access to personal profiles. No request was sent to Anki Desktop. Keep live integration disabled while other slices proceed. If a permitted disposable endpoint is available, verify the V2 gates using the actual runtime. A candidate snapshot checks ID membership and catalog at the end. Phase 1c must additionally implement modification checks, mappings and transactional observation publication.

**V3 · Identity.** With locked ARM64 dependencies, run all [identity examples](identity.md) in both directions, then 50 hand-labeled synthetic pairs including unrelated words and expressions. Check lookup coverage, time to import and warm throughput. Record false suppressions separately from missed hints. Require zero incorrect automatic merges in this fixture. If the English dependency fails, ship exact checks independently and keep D explicitly pending until a verified small dictionary or reviewed rules provide the tested relations.

### V3 and Phase 1a–1b evidence · 22 December 2026

- The workspace-local uv invocation for offline resolution of LemmInflect 0.2.4 failed during macOS system-configuration initialization inside the current sandbox. Dependency feasibility is unverified. A reviewed, dependency-free table implements the named English examples and warns on every attested relationship. 25 related and 25 unrelated pairs were checked bidirectionally, plus Unicode, case collision, and language isolation. All 51 identity tests passed. Coverage outside the table is intentionally limited. No automatic lemma suppression.
- Numbered migrations preserve probe data, commit original bytes before processing, and preserve replay tokens. A single worker processes saved batches in bounded transactions. Synthetic tests cover migration, repeated/concurrent requests, chunk interruption/resume, historical encounter retention and ignore/restore. 84 tests passed in the full run. Two prior loopback tests failed at socket bind with sandbox PermissionError, so the current session runs them separately using `pytest -m loopback` in an environment that permits local TCP. `pytest -m 'not loopback'` exercises the rest. Docker remains pending.

### Phase 1c–3 evidence · 22 December 2026

- Complete synthetic reads now double-check note/type details and card membership as well as session and ID sets. A staged 4,000-note, 4,001-card collection yielded 3,997 normalized terms, 3,998 mapped notes, one explicit exclusion and one unresolved blank. Ten known captures and five novel captures produced five drafts. Tests preserve intervals for deck rename, card move, changed headword, deletion, failed scan and changed field mapping.
- File and explicit delimited imports retain raw UTF-8 bytes or invalid original bytes before preview. Tests include quoted multiline CSV, empty/malformed rows, HTML escaping, linked reinterpretation, and retries. Registry search, distinct-purpose idempotency, correction with original retained, ignore/restore, approval revision conflict, batch selection and policy invalidation pass on synthetic data.
- Archive maintenance uses SQLite's backup API, checksums, exact ZIP member validation, schema checks, integrity/foreign keys, counts and fresh-volume restore. Tampering and overwrite attempts fail. JSONL preserves raw bytes in base64, and TSV protects spreadsheet formula cells. Restored ready/sending intents become uncertain, and a new full read and explicit review precede future delivery.
- Dry-run delivery freezes revisions, field mappings, current observation/receipt evidence, operation tags and user exceptions. Text export escapes field HTML and media directives. A fake API tests lost replies before and after commit, edited payload, missing or duplicated marker, repeated retry and restart. Three selected notes pause after an uncertain second outcome; reconciliation confirms it and an explicit resume sends the third. A nested deck path requires preview and explicit create, with an idempotent readback. Historical receipt and current-only re-add scenarios pass. These results are fixture-only, not live V4 evidence.
- Full permitted test command: `python -m pytest -m 'not loopback'`. 113 passed, two socket tests deselected due to sandbox EPERM. Existing loopback tests were previously run before the sandbox changed. Docker and live profile tests remain pending.

**V4 · Delivery safety.** Requires V2, explicit isolated-write authorization and safeguards in [verification](verification.md). Verify one add, exact tag query, note/card readback and differing template behavior. Exercise preflight on duplicate, intentional purpose, wrong field, normal vs filtered targets, moved deck and profile mismatch. Drop a reply **after** forwarding a successful add using a test client wrapper. Restart and reconcile. Test zero/two markers and an edited payload. Compare note counts before and after retries. No second add on unknown, no false confirmations. Benchmark 1, 10 and 100 approved rows against 4,000 existing notes. If per-item scans dominate, test complete drift detection before revising the contract. Independently test media collision with two generated different byte sequences in disposable storage before enabling uploads.

### Phase 4a and media implementation evidence · 22 December 2026

The local TSV glossary imports exact term keys with source and edition, offers multiple alternatives, and applies a chosen field against the current draft revision. Manual edits carry provenance and remain protected. Validated PCM WAV attachments, per-recipe caching, content checksums, browser playback and verified media upload are implemented. Synthetic tests cover file collisions using non-replacing storage, reusing the actual returned filename, matching remote bytes before confirming a note, missing local files, and backup/restore of media. The suite reached 119 passing non-socket tests. Real Piper, MP3 encoding, pronunciation quality, memory and client playback remain unverified. The current workspace has neither Piper nor Pillow installed. Dependency installation is blocked by the active environment. Default media transfer remains disabled until V4 media validation.

**V5 · Audio.** With a user-selected accent, compare Piper, lightweight fallback and optionally Kokoro. Use the same 30 prompts including irregular words, short phrases, both senses of lead, read and record, abbreviations and five sentences. Check against permitted reference pronunciations. Blind-rate correctness, naturalness, clipping and editing time. Measure first request after process start separately from model download and 30 warm requests, median and slowest, peak process/container memory, installed footprint and failures. Replay in browser and intended Anki clients. Accept a voice only after user review, with ambiguous words visibly flagged. Confirm 100% reuse on identical repeat, new generation on voice or hint change.

### Additional synthetic media and local-provider evidence · 22 December 2026

- The Piper adapter uses the current documented piper_tts API in a bounded subprocess, with explicitly supplied ONNX voice/config, content revision, voice and rate. The package and model are absent and default images contain no optional inference dependencies. A synthetic sequential audio runner verifies cache reuse and preservation of manual edits across a late result. The real provider, encoding and pronunciation trials remain open.
- Manual truecolor 8-bit PNG (RGB/RGBA, non-interlaced, at most 1024 px and 4 MiB) attachments are validated with bounded decompression, CRC checks and essential chunk reconstruction. Metadata and unsupported animation/palette features are removed or rejected. The app has no general image decoder. Synthetic tests verify image preview, seed-specific recipe cache, mixed image/audio upload, media backup and explicit prune of old unreferenced assets. No actual image generation trial was performed.
- The optional local Model Runner path follows the documented OpenAI-compatible JSON mode. It checks the installed model list, restricts requests to the fixed local endpoint, validates a two-key suggestion result, and persists separate pending suggestions with provider revision and selected context. Synthetic tests reject unlisted models, malformed output, attempted action keys, uncertainty and stale acceptance. Real quality, latency and memory remain unverified. No request was sent to a real model.
- Deck-scoped matching preserves excluded observations and uses home-deck membership for filtered cards. An explicit stdin capture route rejects browser-origin calls and enforces request-ID replay. The suite reached 132 passing non-socket tests. Two loopback tests and Docker runtime remain pending under the current sandbox.

### Final synthetic workflow and scale checks (22 December 2026)

- The complete browser workflow fixture maps a synthetic collection, captures, edits and approves, previews a delivery, sends to the stateful fake, records a receipt and verifies history after restart. Explicit identity merges preserve aliases and old records and refuse stale previews or conflicting active purposes. Offline imported Anki fields remain original bytes with date-bearing historical evidence and unknown live presence. Importing history invalidates conflicting approvals while preserving manual fields. Rejected drafts can be reopened and ignoring/restoring a default draft retains edited content.
- A workspace-local synthetic run staged 4,000 notes in 0.199 seconds, committed 10,000 lines in 0.001 seconds, processed the batch in 0.581 seconds and returned 100 registry results in 0.134 seconds. It recorded 10,000 encounters and 1,256 drafts. SQLite integrity was valid. These are one-off host timings on generated data, without actual Anki RPC or Docker overhead.
- A fake Draw Things endpoint verified bounded image responses, explicit prompts, seed and checkpoint revision in recipe keys and protection against stale results. Actual HTTP compatibility, model quality, latency, license fit and unified memory remain V6 gates.
- Latest permitted host suite `python -m pytest -m 'not loopback'` reported **146 passed, 2 deselected** in 2.95 seconds, including the explicit historical text preview and confirmation. Static base Compose checks passed for ARM64, loopback publishing, named app volume, and network-disabled volume-free test service. Core dependency lock structure and local documentation links passed. No standalone Node executable was available for JS syntax checking. The two socket tests remain excluded because the sandbox refuses bind. No Docker daemon or personal data was accessed. Docker image build, container execution and actual provider/Anki tests are the remaining release gates.

### Large-batch workflow follow-up (22 December 2026)

- The explicit Anki text format interprets supported leading headers using the current [Anki text files documentation](https://docs.ankiweb.net/manual/importing/text-files#file-headers). Synthetic tests cover separator and HTML directives, a named headword column, GUID and deck metadata column rejection, and unchanged original bytes. This is an offline historical import, with no inferred live presence.
- Inbox paging and filters expose old unresolved encounters even after a large capture. Capture-history paging includes batches older than the recent list using bounded text excerpts. A competing reinterpretation cannot supersede a parent twice. Confirming a mapping checks live catalog fields before changing the binding; existing mapping and scope choices persist in the preview. Study language persists across restarts and defaults to English until configured.
- The current permitted regression suite reported **153 passed, 2 deselected** in 3.42 seconds. Existing Docker, physical keyboard, live Anki and actual model gates remain open. The tests used synthetic records only.

### Reliability and daily preparation follow-up (22 December 2026)

- Deck creation records a verified-response ID provisionally and checks that ID and preexisting parent IDs before confirming. The fixture replaces a deck identity after the creation response; retries retain uncertainty and issue no second creation. Source replacement is refused while that uncertainty is unresolved. A renamed destination invalidates a stale unsent note intent, preserving the edited draft. Export progress distinguishes blocked, sending, ready, cancelled, rejected, uncertain and confirmed. Dismissed outcomes remain visible in history and protect against replay.
- Regular English form candidates use the existing composite surface identity index. A synthetic host run captured 4,000 generated base surfaces in 0.470 seconds, followed by 4,000 regular past forms and 2,000 distinct bases in 0.738 seconds. It recorded 6,000 new encounters, 4,000 possible matches, 6,000 drafts and a valid SQLite integrity check. The query plan uses `(language,key)` equality lookups. This measures deterministic lookup mechanics, not linguistic accuracy on natural vocabulary.
- A 650-asset synthetic WAV archive exceeded the previous 64 KiB manifest bound and now backs up and restores successfully. The optional cache-prune preview and explicit digest selection preserve every attached asset, referenced recipe and delivery snapshot. The updated bounds are documented in [persistence](data.md).
- Context annotations preserve prior values and detect stale submissions. Approve and next follows the pending queue after success. Normal note types can map the term outside the first Anki field, provided the required answer occupies the first field and the existing collection mapping agrees. The fixture verifies both mapped-term and unrelated first-field conflict protection before mutation.
- A synthetic thread-start failure confirms recovery of the shared generation lock for each optional provider. A failed export-worker start keeps ready intents available for explicit retry. The latest permitted host suite reported **182 passed, 2 deselected** in 5.25 seconds. The two socket tests remain excluded under the active sandbox. Browser autosave before auxiliary form submission was updated, with physical-browser validation pending. Actual Docker runtime, Anki compatibility, local NLP dictionary installation and model/voice performance remain the outstanding environment-dependent gates. Static base Compose, dependency-lock structure and local documentation link checks passed again.

### Anki onboarding and batch preparation (23 December 2026)

- A read-only proposed mapping preview shows mapped, excluded and unresolved counts and example projections. A stale mapping form is rejected. Individual unresolved-note review can supply a vocabulary term or exclude an exact problematic field. Tests verify fingerprint changes, ambiguous scope rejection, stable raw evidence, old-scan rejection, explicit restore and atomic multiple-note exclusion. A changed previously blank field becomes eligible for regular matching and blocks an otherwise prepared duplicate. Note-specific review preserves an otherwise compatible default target.
- Batch preparation uses draft IDs recorded in active encounters, including explicit links to pending work. The matching-selection fingerprint verifies identifiers and revisions before batch approval, target changes, generation or export. The complete approved batch produces only its selected synthetic intents. Approve and next follows the selected batch. Registry views show imported and approved filters, first and last capture dates, normalized search and older encounter pages. Linking historical Anki evidence invalidates conflicting target approval while retaining edits.
- Target controls list compatible normal note types and deck scope, with actual field-name suggestions. Defaults apply to their configured study language. Incompatible field, scope and language selections fail during preparation. Restart recovery marks unpublished scans failed, preserves the previous complete observations and records interrupted deck creation evidence. The inbox offers direct refresh and browser navigation protection for unsaved capture input.
- Latest permitted host suite **196 passed, 2 deselected** in 6.22 seconds. The two socket cases remain pending under the active sandbox. Manual browser interaction and Docker runtime checks, real Anki V2/V4, actual local inference and broader dictionary installation remain open. All test records were synthetic and workspace-local.

### Enrichment, storage and worker follow-up (23 December 2026)

- The local glossary batch fill proposes only unique exact-key entries for blank unlocked answers. Existing manual examples, multiple senses and separate purposes remain available for individual review. Revision changes, new conflicting glossary entries and simulated storage interruption preserve manual edits and completed work. A synthetic host run imported 4,000 entries in 0.016 seconds, previewed 4,000 drafts in 0.187 seconds and filled them in 3.685 seconds. All 4,000 remained unapproved and SQLite integrity was valid. These are local fixture timings without Docker overhead.
- Verified [Debian Bookworm ARM64 eSpeak NG package availability](https://packages.debian.org/bookworm/espeak-ng) and [the installed-version CLI reference](https://manpages.debian.org/bookworm/espeak-ng/espeak-ng.1.en.html). Added a separately selected `runtime-espeak` image target with package revision `1.51+dfsg-10+deb12u2` and matching library and voice data. Synthetic provider tests verify exact voice-list matching, UTF-8 stdin, speed, WAV output and language mismatch. Static Compose checks confirm that the override preserves the ordinary service's port and data-volume configuration. Actual image build, speech synthesis, accent quality and Anki playback remain V1/V5/V4 gates.
- Configured optional-provider failures now appear in the editor or Anki mapping screen. A linked database, lock or data directory is rejected in synthetic tests. The real in-process capture worker processes saved batches at startup and after new capture signals. A requested shutdown stops between committed chunks and later startup resumes without duplicates. New match decisions record the selected policy and dated partial or complete mapped coverage when available; offline or failed reads retain unknown coverage.
- Latest permitted host suite **205 passed, 2 deselected** in 6.21 seconds. The two loopback tests remain blocked by the active sandbox. Actual Docker Desktop runtime, live Anki and voice/model experiments remain open. No personal data or protected Docker paths were accessed.

**V6 · Pictures.** Trial 12 concrete nouns, 6 actions and 6 ambiguous or abstract controls with intended senses. Compare manual attach with one chosen local engine at 512². Log cold start, warm median, slowest, peak memory/pressure reported in the test environment, swap symptoms, disk use, retained count, wrong sense and time to an acceptable picture. Test cancellation and a 10-item sequential batch beside normal capture. Proceed only if the user prefers results to manual selection, accepts latency and the system stays responsive. Stop on pressure. Do not infer results from unrelated hardware.

**V7 · Text assistance.** Compare manual/lookup baseline with one model on 30 synthetic sentences in the chosen pair, including ambiguous terms, idioms, distractions and prompt-like text. Evaluate sense correctness, translation accuracy with a competent reviewer, unsupported claims, valid schema rate, edits and time to approve. Record exact quantization, context bound, first and warm latency, peak memory and unload behavior. Reject untrusted output and ensure zero triggered actions. Keep disabled if it increases correction time or quality cannot be judged.

None of V5–V7 is a prerequisite to shipping a manual daily workflow. Use an explicit time and storage budget before downloading models. If a local probe would require access outside the approved workspace or restricted data, leave it pending and continue independent work with synthetic inputs.

### Reviewer baseline · 23 December 2026

The user-provided review prompt records 207 passing tests in the isolated Docker test image (Linux ARM64, Python 3.13.18) and 207 on the Mac (Python 3.13.5), including both loopback cases. A throwaway runtime with networking disabled returned HTTP 200 from /health on SQLite 3.40.1, aarch64. The runtime-espeak image built and produced valid WAV files in en-us, en-gb and de; subjective voice quality and Anki playback are still open. The reviewer checked adapter parameters and result fields against the pinned v1 API schema and Piper imports against current documentation. These are reviewer-run results for the pre-fix baseline, independent of the agent-run host tests. Named-volume recreation, Docker second-writer check, updated image regression and shutdown, V2/V4 live Anki, physical browser keyboard, real voice and local model trials remain open.

### Reviewer fixes · 23 December 2026

- Slice A covers verified manual noncreation, restored ready intents, late original arrival, refusal codes and failed readback, NFC and tag case, exact marker verification, and terminal, pending and lost-response media operations. Ready payloads produced by the old serialization rules may require reapproval. Live Anki behavior and the waiting period under real Desktop latency still require V4.
- Slice B covers expired CSRF tokens, sanitized batch failures, lock retries, incomplete target autosave, stale catalog fallback, SIGTERM cleanup and the stop-after-current export behavior. The user approved the 60-second Compose shutdown grace period. Node 18.0.0 syntax checking and a stubbed concurrent autosave experiment verified two serial saves at revisions 1 and 2 followed by revision 3. Physical browser behavior and actual container shutdown remain unverified.
- Slice C covers open-draft filtering, quote parsing and line diagnostics, complete and incomplete reinterpretation, superseded history, ID bounds, image-only controls and media byte ranges.
- Slice D synthetic 4,000-note fixture, ten selected exports, measured after preparation. Full preflight retained in both runs. Before 5,256 requests, 120,897,826 fixture response bytes, 3.990 s. After 2,975 requests, 66,495,973 bytes, 2.217 s. This is approximately 526 to 298 requests per note. Fixture schema responses are empty and the transport has no actual Desktop latency.
- Registry fixture with one persisted encounter and default draft per generated phrase. One-off host timings in seconds, before and after selecting the page ahead of counts and collecting draft-state matches efficiently. At 4,000 rows All 0.1777 → 0.0055, Coverage unknown 0.1919 → 0.0093, Pending 7.1432 → 0.0071. At 20,000 rows All 0.9753 → 0.0119, Coverage unknown 1.0258 → 0.0310, Pending 202.1482 → 0.0199. The slow baseline includes fixture contention and one-off execution variability. All returned the same first-page size and pagination flag. Existing filter, alias, search and lifecycle tests passed.

- Final agent-run host regression: **245 passed, 2 deselected** in 7.59 seconds on the workspace Python environment, using `pytest -m 'not loopback'` and isolated synthetic test databases. The two socket tests and updated Docker suite remain pending in this sandbox. Initial regression tests for the reproduced defects were run before fixes; additional edge-case tests were added after fixes. The user-reported baseline predates these changes. No live Anki or Docker daemon access occurred.

### Convenience follow-up · 23 December 2026

- Reproduced missing row keyboard metadata and mandatory reason text in four failing tests; the corrected implementation passes those cases and the explicit correction reason check. Node 18.0.0 syntax and stubbed keyboard tests verify row focus, Up/Down, Space selection, native-control exclusion, and Esc return. Real browser navigation and keyboard focus remain part of V1.
- [Piper 1.9.2](https://pypi.org/project/piper-tts/1.9.2/) lists a 34.8 MB Linux ARM64 abi3 wheel and Python 3.13 support. The [upstream Python API](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/API_PYTHON.md) matches the existing worker. The optional image is conditional on approval of the Docker diff and a complete lock. An isolated lock probe using uv 0.9.11 with offline mode and workspace-only cache configuration panicked during macOS system configuration initialization. No live image build or voice model was attempted.
- Latest permitted regression: **250 passed, 2 deselected** in 7.69 seconds. The two loopback cases, Docker re-run, physical browser, and live Anki gates remain open.

### Optional Piper image · 23 December 2026

- The user approved the Dockerfile and Compose override. The initial uv 0.9.11 sandbox crash was resolved by an approved isolated resolver invocation. The offline cache lacked Piper; a separate approved public PyPI resolution produced a 21-package lock, adding `piper-tts==1.9.2`, `onnxruntime==1.32.0`, `numpy==2.5.5`, `flatbuffers==26.12.11`, `protobuf==7.37.1` and `pathvalidate==3.3.1`. Every existing non-project package record is identical.
- The final lock includes Python 3.13-compatible Linux ARM64 wheels, including abi3 and platform-independent wheels where appropriate. An isolated `uv sync --locked --no-dev --group piper --python-platform aarch64-manylinux_2_36 --offline --dry-run` selected 15 runtime packages. The base runtime dry run selected its original eight packages. The approved Dockerfile target and Compose override mount only the selected workspace models directory read-only and keep model downloads explicit.
- Actual Docker build and runtime, named-volume and second-writer checks, voice synthesis quality and Anki V4 playback remain open. Model downloads and actual Anki calls were not performed.

- The locked optional dependencies installed successfully into an isolated macOS ARM64 validation environment. Piper 1.9.2 and ONNX Runtime 1.32.0 imported, the CPU provider was available and the documented synthesis/configuration signatures were confirmed. ONNX Runtime emitted a host initialization warning about an in-memory telemetry device identifier. The worker now explicitly disables platform telemetry before loading the voice and selects CPU execution. A failing synthetic test verified that this call was previously missing; the corrected test checks call order and valid WAV bytes. The [ONNX Runtime Python API](https://onnxruntime.ai/docs/api/python/api_summary.html) documents the telemetry control.
- Parsed the base and Piper Compose files with the standard YAML parser, verified the distinct volume targets, loopback port, ARM64 platform, build target and read-only bind options. [Compose merging rules](https://docs.docker.com/reference/compose-file/merge/#unique-resources) preserve the base data mount when the new mount has a different target. Actual Compose execution remains pending.
- Final host regression **251 passed, 2 deselected** in 7.65 seconds. The two excluded cases need loopback socket permission. The Docker daemon and real Anki collection were outside the authorized validation scope.

### American English quality trial · 23 December 2026

- The user prioritized naturalness, intonation, rhythm, pauses, punctuation and accurate pronunciation and approved downloading full-precision Kokoro for an isolated comparison. The public v1.1 release files `kokoro-v1.0.onnx` (325,505,369 bytes) and `voices-v1.0.bin` (28,214,398 bytes) matched the published SHA-256 digests. The example Piper Lessac ONNX also matched its published checksum. Dependencies resolved in a separate 29-package lock, including `kokoro-onnx==0.6.1`, and 23 runtime packages were installed in a scratch environment. The application's production lock is unchanged for this experiment.
- On M2 macOS CPU, Kokoro full precision loaded in 0.627 s, using the CPU execution provider. For 12 identical synthetic vocabulary and sentence prompts, Heart synthesized in 5.797 s (28.93 s track, including gaps), Bella in 6.048 s (28.18 s), and Michael in 6.558 s (31.33 s). Peak process RSS during the sequential Kokoro run was 587 MiB. Piper Lessac loaded in 0.219 s and synthesized the 27.84 s track in 2.031 s, with 232 MiB peak RSS. These are one-off host measurements, not Linux Docker timings. Host native cache and telemetry initialization warnings were denied by the sandbox. Inference ran in the sandbox and explicit ONNX Runtime telemetry disabling preceded model load.
- Kokoro's phonemizer produced distinct stresses for the verb and noun in “I will record the record.” All four tracks were valid mono PCM WAV files, peak-normalized for listening and separated by 0.65 s gaps between prompts. The Heart track passed the app's existing WAV validator. The actual Piper provider generated an individual WAV accepted by the app's media storage function. No actual Anki connection or export was made.
- A local listening comparison page and WAV tracks are in the ignored workspace experiment directory `.local-validation/tts-quality-_pe4odj_/samples`. User listening and accuracy review remain open. Docker integration of a preferred Kokoro voice would require an optional locked dependency group and approved Docker changes. Sources: [Kokoro model](https://huggingface.co/hexgrad/Kokoro-82M), [Kokoro ONNX assets](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1), [Piper Lessac model card](https://huggingface.co/rhasspy/piper-voices/blob/main/en/en_US/lessac/medium/MODEL_CARD).

### Selected Kokoro Heart integration · 23 December 2026

- The user selected American English Kokoro Heart and approved the separate Docker build and Compose override. The production lock now resolves 29 packages and retains all existing non-project package records. `kokoro-onnx==0.6.1` is in its own optional group. The Linux ARM64 Bookworm dry run selected 21 runtime packages and the locked files include the compatible bundled eSpeak loader wheel. The standard, Piper and eSpeak runtime targets remain independently selectable.
- Both full-precision model files were SHA-256 verified against their public release digests and provisioned in the project-local models directory by hardlinking the previously downloaded copies within the same workspace. The model and voice files have readable regular-file permissions and the Docker build allowlist excludes them. The approved Compose override selects Heart by default and mounts the models read-only while preserving the registry volume.
- An actual host card-editor test used the real provider, background worker and Flask test client to generate the synthetic word “epitome.” The operation took 1.744 seconds and produced mono 16-bit PCM WAV, 24 kHz, 24,064 frames. The audio preview endpoint returned the valid WAV. A repeated request with the same recipe reused the cached asset without launching the provider again. The production provider passes the original punctuation and speed to Kokoro, disables runtime telemetry before loading the model, selects CPU, and uses the same punctuation pause settings as the listening comparison.
- Final host regression **255 passed, 2 deselected** in 8.10 seconds. The new cases cover provider provenance and stale files, worker PCM generation and explicit telemetry control, and startup selection or provider conflict. A separate run of both loopback tests confirmed that the active sandbox denied both synthetic server binds with PermissionError (EPERM). The actual Docker image build, named-volume recreation and Anki playback remain open under the existing security policy.


### Round 3 reviewer evidence · 23 December 2026

The reviewer supplied these results for the pre-fix Round 3 baseline. They are independent of the agent-run synthetic tests.

| Check | Reviewer result |
|---|---|
| Isolated Docker test image, no network, read-only | 257 passed, Linux ARM64 |
| Mac test suite | 257 passed, including both loopback tests |
| Docker idle stop | Exit code 0 in under one second |
| Docker second writer on the same volume | Refused with the exclusive-writer message |
| Container replacement | A captured word survived on the same temporary unnamed volume |
| Autosave concurrent changes | Serialized saves in a Node stub-page experiment |
| Ten exports against a 4,000-note fixture | 2,975 requests, previously 5,256 |
| Registry with 20,000 terms | Approximately 0.02 seconds, previously 3.5 seconds |
| Piper runtime image | Built and imported piper_tts, actual Docker synthesis remains untested |
| Kokoro runtime image | Built, failed on every word with noexec /tmp, and produced valid WAVs when exec mapping was permitted |

The reviewer measured Kokoro with the executable mount at 1.6–1.9 seconds for a word, 8.8 seconds for 475 characters and approximately 750 MiB peak memory. The agent applied the approved one-line Kokoro-only configuration exception and verified it through YAML parsing. The final Compose invocation needs a separate real Docker smoke check. Prior agent-run Kokoro speech tests were on macOS. Named-volume recreation, real browser keyboard, live Anki reads/writes and playback, and real image/text models remain unverified. See decision D11.

Round 3 synthetic regressions reproduce the speech failure-reporting and batch-stop issue, the note-review deadlock and profile mismatch guidance, and invalid selection errors before the fixes. The recovery cases verify that the original frozen approval survives a note-specific resolution and that note exclusions cannot hide a marker. The new selection tests check invalid IDs and revisions at all three requested draft endpoints and both merge routes.

### Approved follow-up decisions · 23 December 2026

- The user approved batch reuse of the Kokoro model, reducing false inflection warnings, retaining the optional eSpeak image and a user-operated V2 walkthrough. A lazy worker now serves a multi-item audio batch through bounded local pipes, with per-item timeout, cache-first generation, sanitized errors and cleanup after stop. No new dependencies or migrations were required. Synthetic tests verify one subprocess per group, no subprocess on a cached repeat, item-level duration errors, engine shutdown, timeout, and stop after the current item.
- In an actual isolated M2 CPU benchmark of six synthetic words, six one-off Heart requests took 9.308 s and a single six-item batch took 3.078 s. A repeat of the cached batch took 0.009 s. Valid media was persisted for all six words. These timings are macOS host measurements. The final Docker image and batch behavior still need validation under the actual container configuration.
- The reviewed English rules no longer relate the/thing or new/news through regular inflection. The corresponding tests failed before the change and passed after it. Genuine short inflections remain reviewable. Historical decisions and exact identity are retained.
- Final host regression **300 passed, 2 deselected** in 10.65 seconds. The two loopback tests were not attempted again under the socket-restricted sandbox. The reviewer independently passed them on the pre-fix baseline. A real Kokoro word also passed the app WAV validator on the host after the safe diagnostic changes. The user must run the updated Docker regression and the actual Kokoro Compose smoke check. The separate disposable-profile V2 walkthrough is in [verification](verification.md#read-only-v2-fixture-walkthrough); the agent has not connected to Anki.


### Round 4 reviewer evidence · 23 December 2026

The reviewer supplied the pre-fix baseline and scratch-copy browser results below. These are independently reported results, separate from agent-run tests.

| Check | Reviewer result |
|---|---|
| Isolated Docker test image, no network, read-only | 302 passed, Linux ARM64 |
| Mac test suite | 302 passed, including both loopback tests |
| Real Chrome before Round 4 | Forms returned 403; autosave requested an invalid URL; the first Save or Approve click was ignored. The pre-fix tests missed all three defects. |
| Synthetic Chrome scratch copy with all three fixes | Capture shortcut, list keyboard controls and row focus, autosave, incomplete-target confirmation, note-type field suggestions, first-click Save/Approve and reject-with-unsaved-text, audio preview, fake Anki export of two confirmed cards, and 390 px viewport all passed. |
| Kokoro with project Compose and temporary data folder | Ten words in 6.6 seconds using one worker |
| Kokoro Docker edge cases | Oversized audio failed individually; stop took 0.35 seconds; a killed worker was reported, could be retried, and left no remaining child process. |
| Unresolved note export recovery | Review, verified noncreation and explicit manual resend passed. |
| Renamed profile | Expected profile named in recovery guidance. |
| Invalid selection and merge IDs | Normal 409 response. |
| AnkiConnect | Reviewer reports regular public repository releases, latest 8 December 2026, and a forum report that the AnkiWeb add-on moved to v1 on 13 October 2026. Actual compatibility remains untested. |

Round 4 agent checks: Flask tests verify the `same-origin` referrer policy on success and error pages, and reject both null and foreign Origins. The Node test file `tests/test_editor_browser.js` deliberately models a named form control shadowing the action URL and a browser ignoring synchronous reentrant submission. All seven cases failed against the original script and passed after the fix. Run it manually with `node tests/test_editor_browser.js`. This is a stub regression check, not a real-browser run.

The actual locked Kokoro 0.6.1 model reproduced an apostrophe-only input yielding zero phonemes and the specific empty-phoneme ValueError. The worker now classifies only that exact diagnostic as no speech, with a safe per-draft message. Two new regression cases failed before the change and passed after it. Actual isolated macOS generation verified both single and batch no-speech results, followed by valid WAV generation for epitome, café and a question. Other ValueErrors continue to stop a failed engine batch.

Open gates: updated real Docker test image, real-browser check on the final build, Safari and Firefox, live Anki V2/V4 and playback, Piper Docker speech, named-volume recreation, and actual image/text models. The reviewer's Chrome scratch tests do not establish the final application's browser behavior.

Final agent host regression: **303 passed, 2 deselected** in 10.94 seconds, plus **7 passing Node stub tests**. The active sandbox has previously denied local loopback server binds, so the real-browser and Docker checks were left to the user in accordance with the review prompt. No live Anki profile was contacted.


### Direct review evidence · 23 December 2026

- Before the fixes, headless Chrome with synthetic data and a fake Anki showed that Enter on a ticked export checkbox sent the card immediately. Enter in a target field or on a ticked card approved every selected card. A browser presses the first submit button of the form.
- A disabled first button stops Enter in text fields. Chrome skips that button for checkboxes, so `inbox.js` also cancels Enter there. Both paths were rechecked in Chrome, and the Approve, Assign target and Send buttons still work. Safari and Firefox were not tested.
- The Chrome walkthrough also passed for note-type mapping, blank-note exclusion, CSV import, glossary fill, audio and image attachment, approve and next, export of two cards with media, review of a possible match, merge, separate meaning and deck creation. No page scrolled sideways by more than 1 px at 390 px wide.
- The final runtime image, read-only with temporary storage, passed capture, autosave, first-click Save and approval checks in Chrome, then stopped with exit code 0. This closes the Round 4 Docker and Chrome recheck.
- Final regression **324 passed** in Docker without network and on macOS, including the loopback tests, plus **8 passing Node stub tests**.
- Still open: live Anki V2/V4 and playback in Anki, Piper speech in Docker, named-volume recreation, Safari and Firefox, and real image/text models.

### One-page redesign evidence · 23 December 2026

- Headless Chrome with a fake Anki, voice and model passed the full flow: paste a comma list, split it, answer a duplicate question, connect Anki with suggested values, edit a card, untick one, send four and read the result. No script errors.
- Typing for several seconds while audio and AI filled the other cards kept focus and text. Remove and Undo, word correction, unclear Anki notes, no model installed, and a 390 px dark layout also passed.
- With 4,000 fixture notes and 600 new words, the home page took about 50 ms and the polled board about 30 ms on macOS.
- **347 passed** in Docker without network and on macOS, plus **8 passing Node stub tests**.
- **User-reported, 23 December 2026:** the walkthrough on a disposable profile passed with real Anki. It covered connecting, duplicate checks, sending two cards with audio, and checking text, an accent and playback in Anki. No counts or logs were recorded.
- Still open: a real local model, interrupted sends with live Anki, Safari and Firefox, and earlier open items.

### Complete cards with real engines · 23 December 2026

Run on an M2 with 16 GB, real Anki 26.11 on the disposable profile, Kokoro Heart in Docker, Qwen3 4B in Docker Model Runner and SD-Turbo in stable-diffusion.cpp. The learner's "4000 EEW" note type was created there from the template files.

- **Batch.** lantern, whisper, reluctant, freedom, spill the beans, bank, orchard (already in Anki) and a repeated lantern gave six new cards and two recognized words. All text, IPA and audio fields were filled. About 13 seconds per card.
- **Anki.** All six cards were confirmed. Every audio and picture file read back from Anki matched byte for byte. Anki's own rendered HTML and the app's preview, both shown in Chrome, had the same text, layout, colors and picture size on both sides of all six cards.
- **Review.** Editing, new example with undo, new picture, own picture, remove picture, keyboard approval and playback passed in headless Chrome. A typed meaning reached Anki unchanged.
- **Recovery.** Pasting sent words again made no new cards. After the picture engine was stopped and the app restarted halfway, only the missing pictures were made. The first send stopped after one card because Anki paused. The other five stayed unsent and went through on the next click, without duplicates.
- **Found and fixed by this run.** Saving failed for a chosen note type without notes, the picture engine refused Docker's host name, shortcuts stopped after leaving a field, and the Anki timeout was too short.
- **Audio measurements.** 24 kHz, no clipping, natural pauses between clauses and no cut endings in 18 recordings. Nobody has judged how the sentences sound yet.
- **Still open.** Listening quality, how cards look and play inside the Anki window, a lost connection during note creation, Safari and Firefox, and exact picture memory use.

### Card quality round · 23 December 2026

- **Pictures.** About 80 test pictures on the M2: five styles, seven sampler settings and several starting pages on the same objects. The chosen recipe gave a recognizable single object in nearly all final pictures. An anchor and a thunderstorm were only fair. About 8 to 9 seconds each.
- **Text.** The same 13 words before and after, plus five more. *bank* became "A financial institution where you can save or spend money." Ideas and idioms got no picture, and "reciept" was reported as a possible misspelling. Remaining small flaws: "We laid on the hammock" and "A long pole with rungs" for *ladder*.
- **Speech.** Pace, pauses and pitch were measured on several settings. The pitch range stayed the same at the slower pace. Nobody has listened yet, so naturalness is unverified.
- **Flow.** Three cards from the previous version were remade on request and a typed meaning stayed. Four new cards reached real Anki on the disposable profile with identical media files. A card takes about 15 seconds.
- "My own meaning: a bank keeps money safe." on the *bank* card was typed by the test script to check that edits survive. The AI did not write it.

### Click-free words and new pictures · 23 December 2026

M2 with 16 GB, other apps and a local cluster running. Nobody has listened to the new recordings yet.

- **Cause of the *fragile* click.** Isolated bursts at 1.01 and 1.04 s in the raw model output, before trimming, storage or playback. Recordings end at a sample value near zero, without clipping or sudden jumps.
- **Words.** On 24 words, ticks after the last sound were found in 24 with the old settings and in 1 with the new ones. A speech recognizer (Whisper small.en) wrote 12 of the 24 exactly with the old settings and 22 with the new ones. Before, it heard "and asked" for *asked* and "Be comfortable" for *comfortable*. On 24 other words the new settings gave 24 of 24, and 2 kept one tick. *sixth* was written as "Six of them" or similar in every version.
- **Sentences.** 12 sentences and phrases had no ticks at the end at any pace. The eight sentences recorded with the app's code were all recognized. They keep their settings.
- **Pictures.** Same 12 descriptions, same style. SD-Turbo took 7 to 8 seconds after the first and drew a two-headed donkey and an unrecognizable anchor. Bonsai took 28 to 40 seconds, and about 9 of 12 were clear at once. A further 12 from the app's own descriptions took 37 to 52 seconds during other work. The engine's own memory peaked below 300 MB. The mapped model files, up to 3 GB, come on top as file cache.
- **Whole app.** The final Docker image prepared *lonely* and *fragile* with temporary storage and Anki disabled. In an earlier build of the same day, preview bytes matched the stored files.
- **369 passed** and 1 skipped in Docker and on macOS. The skipped tick test needs numpy and passed separately.
- **Still open.** Listening by the learner and playback of the new recordings inside Anki. Export was only tested with the fake Anki, where media is checked byte for byte. Compare old and new in `.local-validation/quality-review/index.html`.

### One-command start · 23 December 2026

- **Real project on the M2.** `./vocab setup`, `./vocab try`, `./vocab stop` and `./vocab` all ran. A trial with two words made text, audio, one picture and both preview sides, with Anki off. App and engine started in 4 to 7 seconds with Docker already open.
- **Separate copy.** Missing files, low disk space, an interrupted and a damaged download, a failed rebuild, and saved words after a restart. A stopped trial kept no cards.
- **Still open.** Starting Docker Desktop when it is closed, and full setup downloads of the two largest picture files and the text model. The links of the picture files return the expected checksums.

### Pictures that show the right meaning · 23 December 2026

M2 with 16 GB, other apps open, 13 to 14 GB of swap in use. 512 × 512, first try with one seed, nothing picked by hand.

- **Cause reproduced.** The app's own text step turned *Jesus* into "a man with a calm face holding a book" and gave no picture for *bank* and *break the ice*.
- **Models, same descriptions.** Median time per picture was 36 s for Bonsai (15 words), 39 s for FLUX.2 klein 4B Q4 (15) and 95 s for Z-Image-Turbo Q4 (11). The engine's own memory stayed below 330 MB each. The mapped model files come on top. Swap grew by up to 1.6 GB with klein and 3.2 GB with Z-Image.
- **Mistakes seen.** Bonsai drew a crane with three legs and extra hands on *generous*. Klein had no such body mistakes in 15 pictures. All three failed *whisper*. *reluctant* stayed vague.
- **Final rules** were drawn with Bonsai only, 11 words. Klein was tested with the version just before.
- **370 passed** and 1 skipped in Docker and on macOS.
- **Still open.** The new pictures have not been made inside the running app or sent to Anki. One seed per word is a small sample. Compare in `.local-validation/image-review/index.html`.


### Cleanup audit · 23 December 2026

**Scope.** Reviewed the project source, tests, templates, static assets, migrations, launcher, Dockerfile, six Compose files, dependency lock and Markdown docs. Inspected only project-local resource metadata and known public model weights. No personal collection, existing registry contents, logs, credential stores or shared caches were read.

- All templates and static assets have references. Python callback, route and subprocess references were checked. All declared dependency groups reach their lock records, and every Python configuration variable is supplied by Compose or an override. The two unused imports were removed. Optional speech, text and image adapters remain supported.
- Rendered base, daily Kokoro, trial, Piper, eSpeak and host-network Compose configurations using Docker Compose. The daily and trial images use the same build target but have distinct project tags. Layer sharing and actual image sizes require Docker daemon access. The isolated test has no network or data volume. The trial mounts tmpfs at `/data`. The base and daily versions use the named registry volume and loopback UI.
- All seven installed setup file hashes match the pinned SHA-256 values in the launcher. The configured Qwen models serve different runtimes and use different quantizations. After the checksum process finished, a targeted open-file check showed `sd-server` still using Bonsai and the FLUX.2 klein weights no longer open. Retain both until the learner restarts into klein, checks image generation and decides whether the fallback is still useful.
- With approval, removed the obsolete Round 4 prompt, stale Python bytecode and Finder metadata (60 files, 2,240,512 allocated bytes, about 2.14 MiB). The prompt's fixes and checks are recorded above. Simplified the README, roadmap, enrichment and implementation prompt, relocated the fixture and backup procedures, and corrected stale status and configuration references. Removed only audit-owned synthetic scratch after testing.
- Remaining workspace cleanup opportunities (allocated MiB, hard links counted once; APFS snapshots/clones can affect actual free space):

| Item | Estimated reclaimable MiB | Reason to retain for now |
|---|---:|---|
| `models/image/bonsai_image_4b-q8_0-q2_0.gguf` | 1,258 | Open during audit and still a coded fallback. |
| `.local-validation/tts-quality-_pe4odj_` | 248.45 | Synthetic experiment, comparison recordings and environment. Includes a 60 MiB Piper voice and 183 MiB dependency environment. Preserve database and review evidence. Its 337 MiB Kokoro files are hardlinked to active models, so removing the scratch links alone would free zero model bytes. |
| `.local-validation/image-review` and `quality-review` | 11.12 | Synthetic image/audio comparison outputs documented in the quality checks. Pending user review. |
| `.local-validation/uv` and Piper lock probe | 40.14 | Historical validation tooling, unused by the Docker launcher. Useful for future local checks. |
| `.venv` | 14.97 | Host validation environment used by this audit. Docker runtime has separate dependencies. |

The active registry, registered media and Docker Model Runner storage are outside the verified inventory. The app's stopped-instance media-unused procedure can preview old unreferenced registered assets when the user authorizes access to their project data. No estimate for Docker image, volume or generated-media savings can be verified from this sandbox.

**Regression results.** Python 3.13.5 with project-local locked core and voice dependencies ran the complete suite: 369 passed, two failed because local sockets could not be bound (EPERM). This includes the NumPy tick-detection test. Eight Node editor regression tests and both frontend scripts' syntax checks passed. A real synthetic Kokoro Heart word (lantern) produced IPA and a validated 64,300-byte, 24 kHz PCM WAV using the installed weights. All relative Markdown file links resolved. The Docker test command was attempted and denied at the Docker daemon socket. Live app startup, Docker resource usage, live text/image generation and real Anki were not re-exercised in this audit. Prior integration evidence remains above.

### Real-profile safety · 23 December 2026

- **Two synthetic profiles** behind a fake AnkiConnect that ends a session on each switch, like the reviewed source of the pinned add-on (commit `bf0684b`). `tests/test_profiles.py` covers switching, deck refresh, an unknown profile, separate duplicates, new and taken deck names, existing-deck confirmation, limited scope, a closed Anki, an interrupted export and a retry without duplicates.
- **Switching at the moment of writing.** The profile changed while the app was asking for deck creation, note validation, note creation or media. No note was added to either profile and all existing records stayed identical.
- **Tests that notice.** Five safeguards were removed one at a time in scratch copies: profile-separated evidence, the fingerprint, the check for cards in a "new" deck, clearing of old targets and the taken-name check. Tests failed each time.
- **Headless Chrome** against the fake Anki: following a profile, the confirmation page, its button states, a switch before confirming, and the result.
- **408 passed** and 1 skipped (needs numpy) on macOS and in Docker, plus 8 JavaScript checks.
- **Still open.** Nothing in this round ran against real Anki. The [two-profile walkthrough](verification.md#two-profile-walkthrough) is for the learner. Speed was measured in the [next round](#faster-export-and-automatic-batches--23-december-2026).

### Faster export and automatic batches · 23 December 2026

Real Anki 26.11 with the disposable profile and its marker note. Each card had three recordings and one 512-pixel picture, about 0.46 MB. The cards were synthetic.

| Cards | Before | After | Requests before | Requests after |
|---|---|---|---|---|
| 10 | 72.0 s | 5.0 s | 1,438 | 94 |
| 50 | not run | 9.9 s | | 164 |
| 100 | not run | 15.9 s | | 247 |

- **Large collection, simulated.** 5,000 notes behind a fake Anki that takes 50 ms per call: 67.7 s per card before (3 cards), 0.5 s per card after (50 cards). Real notes are larger, so a real collection will differ.
- **Whole workflow in headless Chrome** against the same profile, with quick stand-ins for the AI models. 121 lines were pasted and confirmed once. The app was killed during generation and Anki was made unreachable during the export. All 119 finished cards arrived once with all 358 media files intact, and the one unknown word stayed with its reason. A second run with 40 cards gave the same result.
- **Found by that run.** The page stopped updating while it waited for Anki. Fixed and repeated.
- **Tests.** `tests/test_automatic.py` covers each reason to stop, waiting, restart, turning it off, partial failures, a lost reply and more than 100 cards. Thirteen safeguards were removed one at a time in scratch copies. Three were not noticed at first and got their own tests. The check for a taken deck name is not noticed because `Sender` checks it too.
- **437 passed** and 1 skipped (needs numpy) in Docker, plus 8 JavaScript checks.
- **`./vocab awake`** held one `PreventUserIdleSystemSleep` assertion while a stand-in server reported work, and released it afterwards.
- **Still open.** A full night with the real models, `./vocab awake` with the real app, Anki in the background with the screen off, and a large real collection.

### Larger text model and objects drawn alone · 23 December 2026

M2 with 16 GB, other apps open. FLUX.2 klein 4B Q4 with unchanged settings, one seed, nothing picked by hand. Text ran through the app's own code in a container without the registry volume.

| Text model | Size | Median per word | First word |
|---|---|---|---|
| Qwen3 4B, old rules | 2.4 GB | 4.3 s | 4.3 s, already loaded |
| Qwen3 4B, new rules | 2.4 GB | 6.0 s | 22 s |
| Qwen3.5 4B, new rules | 2.9 GB | 7.7 s | 21 s |
| Qwen3.5 9B, new rules | 6.0 GB | 15 to 17 s | 38 s |

- **Better than before:** stethoscope, compass (was an alarm clock), sextant, fragile, reluctant, Buddha, whisper, spill the beans. Corkscrew, microscope and stubborn were new words and clear at once.
- **Same:** accordion, hourglass, lighthouse, Jesus, bank.
- **Still wrong:** harmonica, trombone, Napoleon. Trombone and Napoleon also failed with prompts written by hand. **Worse:** anvil, drawn with bull horns.
- **Harmonica varies.** One of five 9B pictures came close. A correct prompt written by hand gave a real harmonica, so the text decides here.
- **Text.** 28 of 28 words needed one request. *bank* first came out as a river bank and is fixed by one rule.
- **Memory.** Text and pictures in turn, without unloading: 41 to 43 s per picture instead of about 33, 16 to 18% of memory free, about 6 GB of swap. Four text requests at once failed with HTTP 500. The app sends one at a time.
- **Still open.** Cards made inside the running app, a long batch, and translations with the new model. One seed per word is a small sample. Compare in `.local-validation/text-model-review/index.html`.

### Picture prompts for the 9B model · 23 December 2026

M2 MacBook Air with 16 GB and no fan, other apps open. Qwen3.5 9B UD-Q4_K_XL in Docker Model Runner (llama.cpp), FLUX.2 klein 4B Q4 with unchanged settings. The text step ran through the app's own code in a container without the registry volume.

| | Before | After |
|---|---|---|
| Median text time, 38 answers each | 14.6 s | 17.7 s |
| Median answer length | 111 tokens | 126 tokens |
| Mean drawing time, 37 pictures each | 34.5 s | 33.9 s |

- **Round 1**, 26 words with the app's seed. *Photosynthesis* rightly got no picture. Of 25 pairs, 7 were better: accordion, stethoscope, anvil, chandelier, theodolite, thimble, lighthouse. Trombone was worse, and wrong in both. The rest were equal or wrong in both.
- **Round 2**, 12 of these words with fresh text and another seed. 4 were better: stethoscope, anvil, thimble, windmill. None was worse. Accordion, chandelier and theodolite were equal, because the old text was good this time.
- **Filter alone.** The old chandelier and theodolite text of round 1, drawn with only the filter fixed, regained its crystals and its telescope on a tripod.
- **Speed.** 13 tokens a second when cool, 7 to 8 in long runs. The instructions take 16 to 26 s once and then come from the cache, so their length hardly matters. Answer length does.
- **Weak points of this test.** One reviewer judged by eye and knew which version was which. Harmonica, accordion, trombone, sextant and anvil were also used while writing the rules. Of the six words kept aside, bagpipes, hourglass, metronome, windmill, wrench and stubborn, only windmill improved, in round 2.
- **Tests.** 438 passed, 1 skipped (needs numpy) in Docker, plus the JavaScript checks.
- **Still open.** Cards made inside the running app and translations with the new prompt. Compare in `.local-validation/prompt-review/index.html`.

### Descriptions from ChatGPT or Claude · 24 December 2026

M2 MacBook Air with 16 GB, FLUX.2 klein 4B Q4 with unchanged settings and style. Claude wrote the external descriptions with the master prompt. The local ones are from D21, plus three new words. One reviewer judged by eye and knew which was which.

- **Round 1**, 19 words, 49 to 78 words each. External was better for 11: sextant, trombone, metronome, bagpipes, theodolite, Napoleon, both meanings of *bank*, reluctant, generous, whisper. 7 were equal: accordion, stethoscope, Jesus, pangolin, fragile, put off, break the ice. Harmonica was wrong in both.
- **Round 2**, 10 words, 72 to 91 words each, prompt with literal shape words. External was better for 8: harmonica, sextant, trombone, metronome, chandelier, thimble, theodolite, loom. Windmill and wrench were equal. None was worse in either round.
- **Full detail**, 3 words, 218 to 238 words each, one seed. Harmonica and metronome gained correct parts, also ones named late in the text. The trombone looked more like a trumpet.
- **Still wrong in details:** trombone, sextant, theodolite and Napoleon's hat.
- **Style sentence.** Four descriptions drawn without it had the same shapes, so it stays.
- **Speed.** Three complete cards took 141 s in the app, about 47 s each. The local text step would add about 18 s per card.
- **Real app in headless Chrome**, separate trial copy without Anki: request copied, answer with a code fence imported, one missing word and two meanings of *bank* shown, five cards finished. Two cards made by the local AI were then updated through their card numbers. An own description was redrawn and stayed protected when the answer was pasted again.
- **Automatic export** of an answer with both meanings of *bank* passes against the fake Anki.
- **Tests.** 469 passed, 1 skipped (needs numpy) in Docker, plus 8 JavaScript checks. One of them imports 100 words.
- **Still open.** Answers from ChatGPT, a real answer for 100 words, and an export of such cards to a real Anki. Compare in `.local-validation/external-prompts/index.html`.

### Master prompt for the weaknesses of FLUX.2 klein · 24 December 2026

Same engine, settings and style as above. Claude wrote each description once with the new prompt ([D23](decisions.md)). 17 pictures, one reviewer by eye, no blind comparison.

- **Right in both attempts:** trombone, sextant, compass, theodolite. The first, second and fourth had wrong details before.
- **Right, one attempt:** pendulum clock, *jealous*.
- **Failed first:** harmonica (three loose plates) and platypus (looked like a seal). Two general rules were added, and both were drawn again twice. Platypus was then right twice. Harmonica was right once and had a short double row of holes the other time.
- **Weak points.** Few words, and the two new rules were tested only on the words that led to them. ChatGPT is untested.

### Exchange with Claude Code · 24 December 2026

Separate copy of the app with its own volume and port, Anki off, real Claude Code 2.1.357, FLUX.2 klein and Kokoro. Synthetic words.

- **One submission, no further click.** *bank (side of a river)*, *harmonica* and *put off* became three finished cards in about two minutes. Claude needed 12 seconds for two words in an earlier single request.
- **Restart.** The app container was restarted while Claude was writing. The answer was accepted afterwards.
- **Failure.** A stand-in for `claude` that reported a usage limit led to **Needs attention**. **Try again now** with the real one finished the card.
- **Tests.** 486 passed, 1 skipped (needs numpy) in Docker, plus 8 JavaScript checks. They cover late, repeated, broken and foreign answers, two pastes at once, restarts at three points, hints, and automatic export with a fake Anki.
- **Still open.** A long list, a real usage limit, and export of such cards to a real Anki.

### Codex CLI in the same exchange · 24 December 2026

Same separate copy, real Codex CLI 0.180.0 with its default model and a ChatGPT login.

- **Take-over.** A stand-in for `claude` reported a usage limit. After **Use Codex instead**, Codex answered within 20 seconds and *sextant* and *bank (money)* were finished cards after 97 seconds. Real Claude Code then finished *lantern* through the changed loop.
- **No tools.** Asked to read a file in its folder and to create one, Codex could do neither.
- **Errors.** An unknown model and a missing login both end with one clear line, which the page shows.
- **Tests.** 490 passed, 1 skipped (needs numpy) in Docker, plus 8 JavaScript checks.
- **Still open.** Picture quality of Codex descriptions compared with Claude, a long list and a real usage limit.

### Library, deleted words and sentence pace · 24 December 2026

Synthetic data and a fake Anki in containers without network, and the rendered pages in Chrome on another port. The registry of the learner was not used.

- **Speed with 10,000 words.** Library pages take 85 to 175 ms on the server, searches 121 to 142 ms, and about 0.17 seconds in the browser from request to list. The first page with 100 open cards went from 281 to 209 ms.
- **In the browser.** Live search, filters, card view, preview across pages, playback, editing, new example with undo, batch Add it again, and the way back from the editor with the same filters.
- **Deleted in Anki.** One deleted card of a note changes nothing. A deleted note is recognized. The word was added again and exported twice in a row, with one note and three receipts at the end. A note that returns first blocks the new card.
- **Pace.** Six sentences at 0.80 instead of 0.78 are 0 to 6.6% shorter, 4.0% on average including the unchanged pauses. Speech alone was 5.2% quicker over 13 sentences. Pauses differ by at most 0.02 seconds.
- **Tests.** 503 passed, 1 skipped (needs numpy) in Docker, plus 8 JavaScript checks.
- **Still open.** Listening to the new pace, a real Anki, and a narrow window.

### Setup without a local text model · 24 December 2026

- **Launcher.** `tests/test_launcher.py` runs `./vocab` with stand-ins for Docker, downloads and the assistants: only Claude, only Codex, both, neither, a missing login, Qwen added later, and an older installation with Qwen. Qwen is downloaded only on request and never removed. These tests need the launcher, so they run on the Mac and are skipped in Docker.
- **Real run.** A separate copy with its own port, temporary storage, Anki off and no local text model. *lantern* through `./vocab try` with real Claude Code was a finished card after 63 seconds, and *whistle* with real Codex after 45.
- **Tests.** 515 passed, 1 skipped (needs numpy) on macOS, 508 passed and 8 skipped in Docker, plus 8 JavaScript checks.
- **Still open.** The real 5 GB and 12 GB downloads on a new Mac, and setup with Docker Model Runner turned off.

### Long lists in parallel groups · 24 December 2026

- **Group size.** 50 mixed words with the master prompt, in groups of 10, 25 and 50 with real Claude Code, 10 and 25 with real Codex. All 13 answers were valid JSON with every word once and in order. Numbers in [D27](decisions.md).
- **Real run.** 62 words through a separate copy with real Claude Code, no local text model and Anki off. All descriptions arrived after about two minutes in seven groups. The joined file had 62 objects with 62 different ids and exactly the expected words. *bank* and *crane* each had two cards with the right senses. No picture started before the file was complete.
- **Failures.** Tests cover a cut-off answer, a restart in the middle, a usage limit for parallel requests, a silent writer and an interrupted import.
- **Tests.** 520 passed, 1 skipped on macOS, 512 passed and 9 skipped in Docker, plus 8 JavaScript checks.
- **Still open.** A real list of 300 words, and a real usage limit in the middle of a list.

### Continuous integration · 24 December 2026

- **Commands.** Every command of `.github/workflows/ci.yml` ran on an M2 from a copy with only the files in Git, with its own project, port and volume. Python tests in Docker: 513 passed, 9 skipped in 47 s. Launcher: 8 passed in 13 s. App start and saved word after a restart: 32 s. The other steps took under 5 s together, with base images already present. actionlint found no problem.
- **They can fail.** A missing import in the app image stopped the start check in 3 s with the reason in the log. Giving two writers the same words failed three tests.
- **Slow machine.** The suite before this change passed on one CPU in 47 s.
- **Still open.** The first run on GitHub.

### ARM64 and x86-64 images · 24 December 2026

- **GitHub.** The first run passed for commit `dc23066`: the app job on a native ARM64 Linux runner and the launcher job on macOS.
- **Docker tests without the fixed platform.** 513 passed and 9 skipped on ARM64, and the same on x86-64, emulated on an M2. The app started on both and kept a saved word after a restart.
- **Tight limit.** With all checks running at once, one emulated test failed: its stand-in speech process gets 0.2 s to start and stop. It passed alone, ten times in a row.
- **Speech.** Kokoro made a valid WAV of one word in the emulated x86-64 image. Nobody listened to it.
- **GitHub, both architectures.** All three jobs passed for commit `c0c4cd7`. The Docker tests gave 513 passed and 9 skipped on native ARM64 and native x86-64 Linux, and the app kept a saved word after a restart on both.
- **Still open.** On a real Linux machine: Anki, pictures and `./vocab`.

### Wrong pictures and checking them · 26 December 2026

Synthetic words only. Pictures from the installed FLUX.2 klein with the app's own settings and seed 7, descriptions from real Claude Code (Opus 5.6). The registry of the learner was not used in this part. The master prompt changed again afterwards, see the next entry. One picture per description, so these are examples and not rates.

| Word | Vague description | Earlier master prompt | New master prompt |
|---|---|---|---|
| upside down | wrong, a standing chair | wrong, a table with two tops | right, a handstand |
| inside out | wrong | partly | wrong, a normal umbrella |
| lopsided | not drawn | wrong, a level cake | right, a crooked barn |
| overtake | not drawn | partly, the car is behind | better, side by side |
| ajar | partly, too open | wrong, a light strip on a closed door | not drawn |

*face down*, *lean against*, *overflow* and *bite off more than you can chew* were right with the earlier prompt, *unplug* could also mean plugging in. With the new prompt *whisper* and *kettle* were right, and *harmonica* is still wrong. An earlier wording of the new section without the advice on the subject still gave a standing table.

**Checking.** 20 of these pictures in one request, with word and meaning, without the description. No API key.

| Model | Result | Tokens per picture (in, out) | Time for 20 |
|---|---|---|---|
| Opus 5.6 | called no wrong picture correct | 440, 63 | 13 s |
| Sonnet 5.6 | called no wrong picture correct | 440, 109 | 17 s |
| Haiku 5.5 (15 pictures) | called the standing chair, the forward cap and the closed door correct | 500, 60 | 5 s for 9 |
| Codex, default model (6 pictures) | caught all four wrong ones | not separable | 12 s for 6 |

At 256 instead of 512 pixels no wrong picture became correct for Opus or Sonnet, with 180 input tokens per picture. "Right" and "wrong" are the judgment of one person looking at the pictures. False alarms on good pictures were not measured.

- **In the browser.** Headless Chrome with a copy of the app on another port and fake cards: new picture, own description, asking and cancelling, using and keeping, in Review and in the Library, also for an exported card. No script errors.
- **Better descriptions.** The app's request with the rejected description and one sentence about the mistake, answered by real Claude Code and drawn once. *upside down* became a right handstand, and *inside out* became trouser pockets pulled out, also right.
- **Tests.** 524 passed, 9 skipped in Docker, plus 8 JavaScript checks.
- **Still open.** The same request through the running `./vocab` loop.

### Familiar situations and believable damage · 26 December 2026

With the learner's request, two existing cards were read in read-only mode: text, description, recipe and picture. Nothing on them changed. New pictures used the same model, settings and seed.

| Word | Earlier master prompt | Final master prompt |
|---|---|---|
| dented | wrong, a can with a round hole | right, a car door pushed in |
| upside down | wrong, a standing chair (the existing card) | right, a girl hanging from a bar |
| chipped | right, but a very large piece is missing | right, a small chip on the rim |
| swollen | unclear, a red blob for a foot | wrong, a pink lump stuck on the ankle |
| warped | unclear | unclear, the bend is small |
| inside out | partly | unclear, seams look like decoration |
| wrinkled, lantern | not drawn | right |

*cracked*, *torn*, *leak* and *squeeze* were right with the version before the final one. *bent* was right for one checker and uncertain for the other.

- **What fixed the dent.** The same model, with "crumpled" or "bent inward" and a cause on a car door or a squeezed can, drew a believable dent four times out of five. The fifth, a car backed into a post, put the dent on the post. Three of these descriptions were written by hand, one came from the final prompt and one from the request for a better description with the real card. Three descriptions of the hollow as a shape gave a hole or a pressed panel, also on a car door.
- **Independent check.** Sonnet and Opus judged 23 pictures in random order. Both called both existing cards incorrect, and the new *dented* and *upside down* correct. Sonnet was uncertain about the second dented car.
- **Tests.** 524 passed, 9 skipped in Docker, plus 8 JavaScript checks.
- **Still open.** One picture per description, so no error rate. Codex did not write descriptions with the new prompt.

### No preferred AI provider · 26 December 2026

- **Both connected, nothing chosen.** Two fake cards in headless Chrome with a copy of the app on another port. No provider was selected, both cards waited, and nothing was sent. **Use Codex** started them at once and was remembered. A test does the same with each provider.
- **Tests.** 526 passed, 9 skipped in Docker, 8 launcher tests on macOS, plus 8 JavaScript checks.
- **Still open.** The question with both real command line tools.

### Finished decks for another profile · 26 December 2026

Two separate fake Anki profiles with their own notes, media and sessions. No real Anki and no data of the learner.

- **Same cards.** Fields and media went to the second profile, no text, audio or picture was made, and the first profile and the old cards were unchanged.
- **Duplicates.** Words of the second profile, open cards and a second export are left out. Both meanings of a word arrive once.
- **Trouble.** Anki closing or changing the profile at the last moment, a changed profile after the page was shown, an unknown profile and a restart: no card in the wrong profile, no copies left, and the deck is offered again.
- **In the browser.** Headless Chrome on another port. The open Decks page followed a profile switch in 3.6 s. Four of five cards were added to a new deck with the old name, and one duplicate was left out. No script errors.
- **Speed.** The page takes 0.09 s with 5,000 exported cards in 20 decks.
- **Tests.** 539 passed, 9 skipped in Docker, 8 launcher tests on macOS, plus 8 JavaScript checks.
- **Still open.** The same with two disposable profiles in real Anki, see the [walkthrough](verification.md#two-profile-walkthrough).

### New version of a card · 26 December 2026

A fake Anki, voice, picture engine and provider. No real Anki, no real provider and no data of the learner.

- **Fitting content.** Another scene brought a new example and one new recording. The other recordings kept their digests. The same picture idea asked nobody and recorded nothing. Text of the learner was never replaced, and refusing left the card byte for byte as it was.
- **The note.** Only the changed fields were sent. Note, cards, schedule, tags, other notes and existing files were unchanged, and no note was added.
- **Trouble.** An answer lost before and after the change, Anki closing right after it, an open editor, an edit in Anki before the confirmation and during the upload, a deleted, retagged or renamed note, another profile, a missing recording and a foreign file with the same name. The note was never written twice or without the confirmation, and the card here changed only after the note was read back.
- **In the browser.** Headless Chrome with a copy of the app on another port: new version, own text, hearing and accepting in Review, keeping the old card, then the same for an exported card in the Library with the confirmation page. No script errors.
- **Tests.** 570 passed, 9 skipped in Docker, 8 launcher tests on macOS, plus 8 JavaScript checks.
- **Still open.** The [walkthrough](verification.md#note-update-walkthrough) in real Anki. How well a real provider or the local AI fits examples to pictures.

### Subjects the picture model can draw · 26 December 2026

M2 with 16 GB, FLUX.2 klein 4B Q4 with unchanged settings and style, about 25 to 36 s per picture. Seed 7 unless noted. Three existing cards were read in read-only mode: text, description, recipe and picture. Nothing on them changed. All other words are synthetic. Descriptions came from real Claude Code and Codex, ten or fewer words per request, 40 to 66 s. The prompt was refined during the test, so not every picture belongs to its last wording.

- **Existing cards.** The chair and both mugs had correct descriptions, and the picture model ignored them. The first can asked for a "deep hollow" with a "dark center" and got a hole. The recipe held the full description each time. Of 1,013 saved descriptions none had brackets or more than 887 characters.

| Word | Prompt of D30 | New prompt |
|---|---|---|
| upside down | Claude right, Codex wrong, a standing glass | right position with both, wrong hands in both |
| dent | car doors, Codex not drawn | old pot right with two seeds (one checker found it too regular once), bucket right once and slit once |
| inside out | wrong | wrong with both, also as an umbrella |
| harmonica | wrong, two rows of holes | better, one row, still judged wrong |
| scratched | right | unclear, the lines look like straw |
| swollen | right for both checkers | unclear for one, a whole red foot |

- **Words not used to write the rules**, 19 pictures: crooked, face down, cracked, leaking, thimble, ajar, between, envious, slippery, squeeze, stained, chipped, worn out and lid. Both checkers called 12 right. They disagreed on 4, *between*, *leaking*, *squeeze* and one *ajar*. Neither called both *thimble* pictures or the tilted frame for *crooked* right.
- **Rejected pictures.** The new request with the mug and a car door, answered by both providers. Both took a handstand or a hanging child and an old pot, wrote a fitting example and kept the meaning. Three of the four pictures were right. In the fourth, 'wavy metal' became a neat wave, so the word left the prompt. Drawn again with two seeds, a bucket had many real dents and no hole, but rounder and more even than in life.
- **Blind check.** Claude Code and Codex judged 41 pictures in random order with word and meaning only. Claude was stricter. Neither knew which prompt a picture came from, but they checked pictures that their own descriptions had led to.
- **Example and picture.** After the rule that the example follows the picture, all 20 examples of ten words fit. Before, one of 20 did not.
- **Tests.** 570 passed, 9 skipped in Docker, plus 8 JavaScript checks.
- **Still open.** One or two seeds per description, so no error rate. The local AI has its own instructions and was not changed or tested.

### Natural bodies and connections · 26 December 2026

Same model, settings, style and seed 7 as before. The rules come from the pictures saved in the tests above, looked at again for impossible bodies and connections. Then one request with eight synthetic words to Claude Code (48 s) and Codex (52 s), and 11 of the 16 descriptions drawn once. Only *upside down* was used to write the rules.

| Word | Result |
|---|---|
| upside down, both providers | natural, a handstand with both palms on the grass |
| hug, both providers | natural, every hand belongs to an arm |
| balance, carry, climb, kneel | natural |
| hinge, both providers | connected correctly |
| wheelbarrow | recognizable, but the far handle goes through the basin |

- **Tests.** 570 passed, 9 skipped in Docker, plus 8 JavaScript checks.
- **Still open.** One seed per description and one person looking, so no error rate. Things with several joined parts remain the weaker group. Animals and vehicles were not drawn. The local AI was not changed.

### A picture only if it helps · 26 December 2026

Text only, one request each to Claude Code and Codex, no pictures drawn. Before the rule 14 words (43 and 54 s), after it 18 words (62 and 74 s).

| Words | Before | After |
|---|---|---|
| on behalf of, approximately, once in a blue moon | one provider described a misleading scene, the other skipped | both skipped |
| on average, rarely, instead of, at least, so to speak | not asked | both skipped |
| freedom, integrity | both described a scene | both described a scene |
| generous, lonely, patience, exhausted, betray, in charge of, spill the beans | not asked | both described a scene |
| temporary | not asked | Claude Code skipped, Codex described a taped window |

- **Before only.** Both skipped *although*, *nevertheless*, *actually*, *by the way*, *assume* and *hypothesis*, and both described *coincidence*, *kick the bucket* and *lantern*.
- **Tests.** 570 passed, 9 skipped in Docker.
- **Still open.** One run per provider, so no error rate. The first three words showed the problem, so they are no independent test. The new descriptions were not drawn.

### Deck name on cards · 27 December 2026

Anki's own engine 26.11 in Docker without network, on new collections with synthetic notes.

- **Template edit.** With `{{Deck}}` both sides showed each card's own deck, also after a rename. Notes, scheduling and reviews were unchanged, and no full sync was needed.
- **Copied note type.** An imported deck brought a second type, "4000 EEW+". Editing only "4000 EEW" did not change its cards, editing "4000 EEW+" did. A later import with the old template did not bring the title back.
- **Real use.** The learner made the edit in Anki and reports that the titles are right.
- **Tests.** 571 passed, 9 skipped in Docker, plus 8 JavaScript checks. The new preview test fails with the old code. The launcher tests were not run.
