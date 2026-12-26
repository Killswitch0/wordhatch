# Anki adapter, synchronization and delivery

**Safety boundary.** Only the selected running Anki Desktop collection may be queried through a verified AnkiConnect installation. No database access, profile switching, template edits, scheduling calls, remote sync commands or media deletion. An existing note changes in one case only: [a confirmed new version](#new-version-of-a-card-in-anki) of a card that this app made. The app refreshes its view of Desktop. It never starts AnkiWeb synchronization. First verify [routing](architecture.md), [version evidence](decisions.md) and [V2/V4](validation.md). API v1 is selected based on the public upstream schema and synthetic tests. A live disposable-profile walkthrough has passed, with the interrupted-send and playback checks still open.

## Wire contract

Use JSON-RPC 2.0 over POST /api/v1. The [upstream schema pinned at bf0684b](https://github.com/FooSoft/anki-connect/blob/bf0684b15c02406849f505a9b258f2c040c28dd4/api-v1.schema.json) is the reference for the read probe in src/vocab/anki.py. Example with synthetic values

```json
{"jsonrpc":"2.0","id":1,"method":"decks.list","params":{"session":"synthetic-session"}}
```

```json
{"jsonrpc":"2.0","id":1,"result":[{"id":"1234","name":"Reading::English","kind":"normal","presetId":"1"}]}
```

Use an explicit allowlist, bounded responses, connect/read timeouts and direct HTTP. Require HTTP 200, the matching request ID and a single success or error value. Entity IDs remain decimal strings. Match errors by RPC code. A failed read can restart a scan after a transient error. Successful continuations consume their cursors, so an interrupted continuation requires a new search. A write timeout means an unknown outcome. Log method, duration and failure category only.

| Intent | API v1 methods | Required proof |
|---|---|---|
| Probe and scope | api.describe, profiles.getActive, collection.get | Available methods, selected profile and session. Include the session in every subsequent collection request. |
| Catalog and mapping | decks.list, noteTypes.list, noteTypes.get | Stable IDs, ordered fields/templates, note and deck kinds, template deck override. |
| Enumerate | notes.search with empty query, notes.getMany, cards.getMany | Exhaust nextCursor, check every indexed bulk item and ID, retain current and home deck IDs. |
| Preflight | notes.search by generated marker, notes.validateMany | Verify exact tag in returned notes. Successful validation reserves nothing. |
| Mutations, opt-in | decks.create, notes.createMany with atomic false, notes.update with fields only, media.store | One explicit deck. Up to 20 notes per request, each with its own result. Poll operation handles when applicable. |
| Verify | notes.getMany, cards.getMany, media.get, operations.get | Confirm note payload, cards, media bytes and terminal outcomes. |

Every HTTP call to the add-on takes about 50 ms, whatever is inside. Calls that belong together therefore travel in one JSON-RPC array of at most 10 reads or 50 media files (about 6 MB). Each item keeps its own session check, validation and result. If a reply is too large, the read asks for less at once. Parallel connections gain little, because Anki handles them one by one.

The read client and opt-in delivery client implement these bounded methods. Upstream caps batch items at 100 and search pages at 1000. Clamp requested sizes to the advertised limits. Use the same query, limit and session across pages. Indexed bulk errors, missing IDs, repeated cursors and stale sessions fail the scan. Session scope guards collection changes, while the local source UUID owns long-term history. The reader stages a snapshot, rechecks records and catalogs, and publishes mapped observations and coverage transactionally. Synthetic fixtures, loopback tests and the disposable-profile walkthrough exercise this contract. Follow the [fixture guard procedure](verification.md#read-only-v2-fixture-walkthrough) for live verification.

## Connection modes

The base Compose startup defaults to `VOCAB_ANKI_MODE=disabled`. For a manual validated connection, set `VOCAB_ANKI_MODE=read` or `VOCAB_ANKI_MODE=write` before `docker compose up -d`. Write mode still requires the explicit send action. Set `VOCAB_ANKI_MEDIA=enabled` to permit verified media transfer. The daily launcher sets write mode and enables media, while its trial disables both.

The normal local bridge address is `host.docker.internal:8765`. For an explicitly enabled and verified host network, use [the host override](architecture.md#host-connection-gate). Authentication-required endpoints are unsupported. Test any live behavior on the [disposable fixture](verification.md#read-only-v2-fixture-walkthrough) with an isolated volume, expected profile and sentinel.

## Bind and map

1. Show active profile, deck hierarchy, type names, field names and counts. User binds one source UUID to the expected profile and confirms scope. A name is a guard, not a durable collection ID. Each confirmed profile keeps its own source, mapping, scope and note type in the `anki_profiles` setting. When the learner opens a known profile in Anki, the app activates its saved setup and rescans before anything can be sent. An unknown profile gets only `profiles.getActive` until the learner sets it up. If the collection is replaced under the same name, or IDs unexpectedly reset, stop and require an explicit rebind, without interpreting the old source as deleted. Never switch profiles in code. Avoid switching, syncing or editing while sending.
2. For each relevant type choose study language, vocabulary field and extraction mode. Show inert before/after samples, counts and unresolved or excluded items. Confirm the mapping explicitly and exclude unrelated types. When previewing the same profile, retain the saved selections and warn about a missing previously mapped field. Verify the current note types and field names before saving changes to the binding. Deck-specific field overrides remain deferred until actual structures demonstrate a need. Deck scope is configurable by stable ID with selected descendants.

The proposed mapping preview projects up to three vocabulary examples per note type and reports coverage before changing the binding. When a mapped field remains unresolved in a known deck scope, the review panel can record a manually chosen term or an explicit exclusion with a reason. Bulk exclusion is limited to the selected unresolved notes on the review page. A resolution fingerprint covers the mapped raw field, type, mapping, extraction problem and card membership. A valid field is automatically mapped using the normal rules and a changed unresolved field requires review. Missing field mappings and unknown scope must be resolved separately. Each scan retains applied resolution evidence, and the raw field of a manually mapped observation is retained. Updating the local resolution advances the binding revision, invalidates ordinary pending approvals and triggers a fresh read when connected. During an uncertain delivery, note-specific review may resolve coverage while retaining the frozen approval revision needed for reconciliation. Source, profile, field mapping, deck scope and policy changes remain locked. Note reviews are refused while a delivery is sending. Historical evidence of the earlier observation remains intact.
3. A note supplies fields. A card supplies deck membership. One note may produce multiple cards in different decks. Resolve full paths including nested names by ID, retain all memberships. Existing duplicate notes remain separate observations. Never deduplicate on rendered fronts. [Anki’s model](https://docs.ankiweb.net/manual/getting-started) and [temporary filtered decks](https://docs.ankiweb.net/manual/filtered-decks) matter. If original deck is unavailable, show current deck as temporary or uncertain, do not invent home placement or infer removal from a filtered view.
4. Parse mapped HTML with a bounded inert parser. Decode entities once, insert boundaries for br/block tags, ignore script/style, embedded objects, image markup and sound references. Keep the original mapped field and derived text separately. No media fetch, execution, template rendering or retention of unrelated fields. Multi-line content is review unless an explicit split is previewed. Prefer a dedicated headword on cloze types. Otherwise preview simple cloze spans without hints. Nested, empty or ambiguous spans go to review. Never treat a cloze paragraph as one term.
5. Require explicit export mapping separately. Use an existing regular type with distinct term and answer fields, one of which is the first field. The term field must equal the vocabulary mapping used by the full registry scan. A non-first term field remains protected by that scan, while a duplicate in Anki's first field can independently block delivery. Map the example separately or compose escaped lines in the answer. Configure actual field names exactly. Show field order and template warnings. Exclude cloze writing and unverified custom deck overrides or filtered targets. Require a verified normal deck kind and tested template behavior before enabling writes. Revalidate after any schema change. Never auto-create note types.

Target selection uses the same binding validation for manual preparation, saved defaults and export preflight. A saved default holds a note type and fields for one mapped study language, never a deck. The deck is chosen at each export. Decks outside the checked scope and incompatible note types are rejected during preparation.

## Refresh algorithm

Run on initial setup, explicit Refresh and before delivery. Check local history immediately and disclose dated coverage. Use complete enumeration at this scale. After capture, automatic preparation refreshes stale Anki coverage when connected. An offline exported list can be imported with the explicit historical Anki option, preserving input and recording past evidence with unknown current presence. It cannot establish deletion or satisfy live export preflight.

The dedicated Anki text import mode uses the documented [file headers](https://docs.ankiweb.net/manual/importing/text-files#file-headers) to determine delimiter and HTML mode, identify declared columns and refuse a selected metadata column. Leading comments and headers remain in the saved raw bytes. The user chooses the vocabulary column and confirms the preview. Multi-type exports still require a consistently positioned word field or separate imports. Header deck names and GUIDs are not live observation IDs.

1. Freeze source, mapping revision and scope. Start scan. Read catalog and all note IDs, then notes and associated cards in bounded chunks of at most the advertised batch limit (100 in the pinned schema). Match responses by IDs. Missing records, unexpected IDs, a partial page, failed chunk, stale configuration or a changed profile invalidates the scan. A note with zero cards is an anomaly to inspect.
2. Stage observations and issues. Compare end catalog, note ID set and available modification stamps. If materially changed, discard and retry once. These checks reduce races but cannot give an atomic cross-call snapshot. A suspicious mass drop or unexpected empty result requires user inspection before publication.
3. Publish in one local transaction. Unchanged intervals advance last_scan. Close changed intervals with reasons, then open replacements. Only authoritative disappearance of an ID in a complete comparable scan supports a removed-note claim. Unmapped, excluded, conflicted or unparsable slots retain historical evidence and show unknown coverage. Block export for unresolved relevant coverage. Show exact exclusions. Renaming a deck updates its path and preserves IDs. Editing a headword retains the old word as formerly observed.
4. Recompute pending decisions. Preserve edits. Never overwrite local fields from a scan. A failed scan leaves the last successful one visible with age and reason. If full refresh becomes slow, first measure payload, chunk size and projected fields. Only consider incremental reads with a periodic full deletion check.

## Export protocol

The goal is **no blind replay**. Anki and SQLite cannot commit atomically. There is no assumed server-side idempotency key. One local writer and a random per-intent tag allow investigation of lost replies. Use e.g. `vocabop` followed by 32 lowercase UUID hex characters, included in the initial note creation alongside user tags. Reserve the prefix and show this persistent tag in preview. Do not add it in a second call.

```mermaid
stateDiagram-v2
  [*] --> ready: commit frozen approval and operation ID
  ready --> cancelled: user cancels before dispatch
  ready --> sending: commit before calling notes.createMany
  sending --> confirmed: verified readback
  sending --> rejected: proven no creation
  sending --> uncertain: timeout or interruption
  uncertain --> confirmed: unique verified match
  uncertain --> uncertain: no reliable proof
  uncertain --> rejected: verified noncreation after investigation
```

1. On the home page, `confirmation.build` reads the profile, decks and note types live, and fingerprints them with the selected card revisions. Sending rebuilds it and refuses any difference. The new-deck path refuses taken names, ignoring case, checks the cards before creating the deck, and rejects a "created" deck that already holds cards, because `decks.create` returns an existing deck for a taken name. Every frozen intent must match the confirmed source, deck ID and deck name. Included decks give read scope only. The advanced delivery log requires its own confirmation tick. Resolve chosen deck ID to the current full name. For a requested new path, check for existing exact path and parents, explicitly create once and rediscover. On timeout list again and ask to resolve uncertain creation. Never recreate a renamed/missing target by its old name. Verify fields and destination against the approved revision. Reconfirm changed names or mappings.
2. Freeze approved selection and create durable ready rows under uniqueness constraints. Store payload, source, tags, policy and evidence. Repeated clicks return existing outcomes. Check unresolved prior operations for the same canonical term, including merged keys. Block a related new delivery while resolution is pending.
3. Refresh fully before sending. Re-evaluate scope, pending work, historical policy, exceptions and conflicts within the selection. Cards are sent in groups of up to 20. Two cards for the same word never share a group. Perform one full read for each group. Immediately before **each group** is added, check active profile, catalog/target, latest local evidence including earlier receipts, operation marker and Anki eligibility. A future optimization could compare collection membership, note modification times and catalog fingerprints, with a full refresh on any drift. It must cover transformed fields, external edits, deletion and collection-session changes before adoption. Never rely solely on Anki first-field checks.
4. Transfer any verified media first per [media contract](enrichment.md). Freeze actual returned names before sending. Normalize text to Unicode NFC, escape HTML text with literal quotes and apostrophes, convert line breaks explicitly, and neutralize sound, LaTeX and Anki directives in text. Frozen intents with changed serialization need renewed review. Only the application emits trusted media syntax. Reject unknown fields and empty questions. Default duplicates.allow false and duplicates.scope collection, with rejectEmptyQuestions true. A learner-confirmed separate purpose may use duplicates.allow true **only for that item**, after confirming all known collisions, unchanged evidence and no uncertain intent. Never bypass other validation errors. A deck exclusion alone is insufficient.
5. Atomically claim ready → sending with current approval revision. Request each note exactly once, using deck and note type ID references and the current collection session. Record the returned note ID and card IDs provisionally. Require a valid returned ID and readback, or successful reconciliation. Verify exact marker uniqueness, expected type and mapped field projection, intended card membership and required media. Compare fields exactly after NFC, compare ordinary tags after NFC and case folding, and require the exact operation marker. A successful grouped create uses targeted tag, note and card readback with complete-read fallback on unexpected evidence. Refresh the collection after the group finishes or stops. Refresh capabilities on full reads and reuse them for additional requests in the same collection session. Any discrepancy is an inspection case. Commit confirmed receipt and exported draft together. Count notes separately from cards.
6. A definitively invalid unsent payload stays editable. RPC errors 1001–1005 and -32602 require a complete fresh read. If the operation marker exists, reconcile normally. If neither the marker nor a newly matching vocabulary note exists, record the code and refusal and return the draft for review. Failed or incomplete readback and other RPC codes leave uncertain outcomes. A timeout, invalid reply, process exit, failed readback or local commit failure leaves sending/uncertain. Pause on systemic errors. Keep verified successes, show blocked and unsent rows separately. Never roll back by deleting notes.

### Automatic export of one batch

`automatic.py` stores the permission under `auto_export:<batch id>` in the settings table: profile, source, deck, note type with fields and templates, and field mapping. It covers only new cards of that batch. After each round of preparation `AutoExport.advance` waits until every card is finished or has failed three times, reads Anki completely, compares the permission and hands the cards to the same `Sender` as a manual export.

| Situation | Result |
|---|---|
| Other profile, deck missing or renamed, new name taken, note type or mapping changed, backup restored | Stopped. A new confirmation is needed. |
| Anki closed or not answering | Waiting, checked every 30 seconds without a limit. |
| Anki answers but nothing new gets through three times | Stopped with the reason. |
| App restarted | Continues from saved cards and deliveries. |
| Turned off or stopped by the learner | The current group ends, then nothing more is sent. |

### Reconciliation after restart or Retry

Treat every sending row as uncertain. Reconnect to the bound source, recheck profile and query by exact generated tag. [Tag search can include subtags](https://docs.ankiweb.net/manual/searching), so inspect returned tags. Cross-check provisional ID when present. Compare payload against candidates and inspect a complete refresh for matching untagged notes.

| Evidence | Action |
|---|---|
| One exact marker, matching payload, profile and expected cards, compatible ID | Commit the original receipt once. No new add. |
| Multiple matches, changed fields, moved cards, mismatched ID or missing tag with similar note | Hold. Show side-by-side evidence and open inspection instructions. Do not automatically associate or resend. |
| Zero matches in a complete read, and the request belonged to an Anki session that has ended | Record noncreation and free the card. The add-on refuses a request from an ended session, so it cannot arrive later. A matching note without the marker still holds the card. |
| Zero matches in the same session, unavailable service or incomplete scan | Keep uncertain. An in-flight call can finish later, or the note may have lost its tag or been deleted. Recheck after the operation settles. No timed automatic retry. |
| Definite noncreation proven by validated terminal status or pre-dispatch evidence | Record reason. Allow explicit reapproval and new revision after fresh checks. |
| Confirmed earlier, later absent | Keep receipt. Show former status. Only a deliberate re-add can create new work. |

The user may dismiss an unresolved operation or explicitly confirm noncreation after investigation with a recorded reason. Require no active export, unchanged collection binding, a complete fresh read, at least ten minutes since possible dispatch (including restore), and absence of the marker and any new note matching a canonical vocabulary key or merged alias. Reject the intent and reopen the draft at a new unapproved revision in one transaction. A later manual export still undergoes complete preflight. Distinguish manually linked evidence from automatic confirmation. An independent writer can still race the final check, especially with different note types or explicit exceptions. Show conflicts after refresh and never auto-delete. Preserve this limitation in the UI and tests.

The recovery filter excludes dismissed uncertain intents while All history retains them and their duplicate protections. Reconciliation can reopen the recovery entry. Changed frozen delivery evidence cancels an unsent intent and returns the draft to review, with a dated reason. An uncertain deck creation can be cancelled with the same wait and reason when a complete read finds the exact path absent and its existing parent identities intact. Deck creation retains the returned deck ID when available, checks it and existing parent IDs before confirmation, and holds changed identities as uncertain. Same-source mapping changes can continue while a deck result is unresolved. Source replacement requires resolution so the original collection remains available for checking.

The app does this check by itself after every complete read, and never sends anything as part of it.

An uncertain delivery with incomplete mapped coverage reports the note IDs needing review. The original marker is checked directly across the full snapshot, including locally excluded notes. An uncertain delivery does not block switching to another profile. It stays protected and can be checked after its own profile is open again under the same name.

## New version of a card in Anki

`GET /cards/<id>/note` compares and `POST` writes, both under the lock that checks and exports use.

- **Which note.** The confirmed receipt names it. The open profile, note type, operation tag and word must still match. A deleted note is not made again here, that is **Add it again** in the Library.
- **What is shown.** Only fields that differ between the old and the new card, each with its value in Anki now and its new value. A field that the learner changed in Anki is marked. The confirmation carries a fingerprint of all this. If anything differs on `POST`, nothing is written and the page shows the new state.
- **Order.** Upload missing files under free names and read them back, read the note again, record the attempt, call `notes.update` with the changed fields, read the note back, then save the new version here. The receipt stays confirmed.
- **Lost answer.** The same fields can be written twice without harm, so there is no unsure state. If the note cannot be read back, the old card and the new version both stay, and opening the page again shows what the note says.
- **Limits.** The add-on has no "only if unchanged" option, so an edit in Anki in the moment between the last read and the write can be lost. Old files stay in the media folder. A word that was sent to several profiles is updated only in the profile of its newest card.
