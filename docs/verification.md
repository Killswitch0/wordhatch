# Test plan, recovery and acceptance

Focus on silent loss, false suppression, unintended writes and misleading success. Use pytest in the isolated Docker test service. Do not require arbitrary coverage percentages. Test the core with providers missing and no network. See [experiments](validation.md) for real integrations.

## Test layers

- Table-driven pure tests for Unicode, HTML boundaries, CSV quoting, expression parsing, hint ambiguity, evidence precedence, overrides and serialization. Assert the reason and matched ID alongside the category.
- Real temporary SQLite files, not just in-memory databases. Open competing connections, test conflicts, old schema migration, transaction rollback, close/reopen, orphan records, redirects, CHECKs and partial indexes. Recreate the container with a separate scratch volume. Restore to a different scratch volume.
- Flask client and keyboard walkthrough cover save acknowledgment, escaped previews, CSRF, unexpected Host/Origin, stale revisions and filters. Simulate missing bytes, invalid uploads, unsupported languages, provider timeouts, cancellation and out-of-order completions.
- A small stateful fake Anki stores notes independently of the application. It can commit before dropping the reply, return stale/missing records, corrupt the response or reject a field. Replay synthetic protocol fixtures through actual HTTP parsing in isolation. Exercise failures before and after each durable transition. Do not treat a fake as live compatibility evidence.

### Fixture pack

Generate deterministic 4,000-note and 10,000-encounter sets with known expected distinct terms and collision counts. Include a compact readable fixture like this adapter projection

```json
{
  "noteId": "101",
  "type": "Reading pair",
  "fields": {"Expression": "<b>take</b>&nbsp;off [sound:a.mp3]", "Gloss": "leave the ground"},
  "tags": ["reader"],
  "cards": [{"id":"201","deck":"Books::A"},{"id":"202","deck":"Review"}]
}
```

Add note 102 with the same expression in another type, a note with a blank visible field, a changed template, a deleted note, a simple cloze and a nested cloze. Include source text with malicious-looking HTML, formulas, right-to-left text, NFD accents, ZWJ sequences, BOM, embedded newlines and broken quoting. No captured personal payloads.

### Live test guard

Default tests make **no real Anki requests**. Enable a separate integration target only with explicit authorization for an isolated synthetic environment, a known disposable profile, an exact expected test profile guard and a unique fixture sentinel. Establish the sentinel during authorized manual fixture setup. Recheck identity before each mutation and abort on mismatch. Never switch profiles, inspect unrelated collections, credentials or host storage, or auto-clean Anki. If this cannot be done within policy, leave V2/V4 unverified. Tests should never require a real learner deck. Real onboarding is a user-operated product workflow, not a test credential or data source.

## Read-only V2 fixture walkthrough

This is a user-operated test for the authorized disposable profile, with no writes or media.

1. If AnkiConnect is absent, install add-on `2055492159` using Anki's **Tools → Add-ons → Get Add-ons**, then restart Anki. [Official add-on page](https://ankiweb.net/shared/info/2055492159).
2. In Anki, choose **File → Switch Profile → Add**, create a fresh profile named `Vocabulary Inbox V2 Fixture`, and open it. Leave AnkiWeb sync disabled for this profile. Create one Basic note with Front `fixture alpha`, Back `synthetic answer`, and the tag `vocabtest_fc9162ad7b5a4aa68f32a372ea1ceacd`. Create a second Basic synthetic note without this tag. [Anki profile documentation](https://docs.ankiweb.net/manual/profiles).
3. Stop the ordinary vocabulary application to free port 8787, then start a separate read-only fixture instance from the project directory.

```sh
VOCAB_ANKI_MODE=read VOCAB_ANKI_MEDIA=disabled \
  VOCAB_ANKI_TEST_PROFILE='Vocabulary Inbox V2 Fixture' \
  VOCAB_ANKI_TEST_SENTINEL=vocabtest_fc9162ad7b5a4aa68f32a372ea1ceacd \
  VOCAB_VOLUME_NAME=vocab_registry_v2_fc9162ad \
  docker compose --env-file /dev/null -p vocab-v2-fixture-fc9162ad up --build -d
```

4. Open the app, choose **Connect Anki** and **Use this profile**. Under **Fields and duplicate checks**, confirm that Basic finds two notes and uses Front for the word. Press **Save and check Anki**. Paste one existing term and one new synthetic term and verify the eligibility decisions. Stop if the expected profile or sentinel check fails. Report the observed counts and any error before proceeding with the remaining V2 catalog checks or V4 writes.

### Two-profile walkthrough

User-operated, with two disposable profiles and sync off. Not run yet. Use a separate volume as above, but with writes enabled.

1. Create profiles `Vocab Test A` and `Vocab Test B`. Add the note `alpha` to a deck in A and `beta` to a deck in B. Set up A in the app, switch to B in Anki and set up B.
2. Switch back to A. The home page must name A within about 10 seconds and offer only A's decks. Paste `alpha` and `beta`. Only `beta` is new.
3. Add `beta` to the suggested new deck. Check the deck in Anki, and that the other decks kept their counts.
4. Paste another word, open the confirmation, switch to B in Anki, then confirm. Nothing may be added to either profile.
5. Use the name of an existing deck. It must be refused.
6. Add at least 45 cards, so there are three groups, and close Anki halfway. The page must list added, not added and unsure words. Reopen A. Within about ten minutes, or after **Try again**, the unsure words are settled. Add the rest and confirm that no word is there twice.
7. Paste three words with automatic export on, switch to B before they are finished and wait. Nothing may be added to either profile, and the page must say why.
8. With a deck exported to A, open **Decks** and switch to B. The page must name B within about 10 seconds. Export the deck. Its cards in B have the same text, audio and picture, and A is unchanged. The deck then has nothing left to add.

### Note update walkthrough

User-operated, with a disposable profile and sync off. Not run yet.

1. Export one card with picture and audio. Answer it once in Anki, and note its interval and the number of reviews in **Card Info**.
2. In the Library choose **New picture and example**, then **Accept & Save…**. The page lists only picture, example and example audio. Confirm.
3. In Anki the same note has the new content. **Card Info**, deck, tags and the number of notes are as before. Play the audio.
4. Make another version, change the example in Anki, then open the page. It must warn about that field.
5. Make another version, keep the note open in Anki's browser and confirm. Either the note is updated, or the page asks to close the editor and nothing changed.

## Acceptance scenarios

| ID | Given and action | Required observation |
|---|---|---|
| A | Sync 4,000 synthetic notes including siblings and duplicates. Paste 10 known and 5 novel, unambiguous terms. | Counts reflect terms, notes and cards separately. Only five new drafts. An excluded type is visibly outside coverage. |
| B | Paste bank, BANK, padded bank and repeated expressions. Double-submit and then intentionally repaste. | One default pending draft per key. All intentional positions kept. HTTP retries add no encounters. Concurrent tabs cannot defeat uniqueness. |
| C | Confirm a note then remove it externally in a disposable fixture. Refresh completely. | Receipt and earlier decks remain. Default historical suppression explains why. Current-only permits reviewed re-add. A failed scan cannot do this. |
| D | Collect ran, went, children, took off, looked up and analyse against known related terms. | Explain the relation and request review. No automatic merges. Ambiguous better and running show uncertainty. |
| E | Add river bank beside financial bank. Repeat same exception. | One labeled exception after acknowledgment, no global duplicate bypass, no second copy of that purpose. |
| F | Interrupt a three-note send after one receipt and another remote commit without reply. Retry twice. | First unchanged, second confirmed by unique marker exactly once, third explicitly resumable. Missing, altered or double marker remains uncertain. Verify remote note counts. |
| G | Remove all provider dependencies and disconnect Anki. Capture, edit and approve. Reconnect. | Local work persists. Export waits for verified coverage. Manual text export succeeds without any model. |
| H | Generate audio for repeated prompts, listen, export, replay in Anki. Change voice. | Cache hits, correct per-note bytes, no overwrite on name conflict. Changed recipe misses. Missing asset blocks media send until resolved. |
| I | Kill app after raw commit, halfway through parsing, after editing and after approval. Restart. | Rows resume once, accepted edits and approvals survive. No automatic write. |
| J | Rename deck, move a sibling card, edit headword and temporarily filter cards. | Updated memberships, stable history, historical old word. Unknown home deck is explicit. No false deleted-note claim. |
| K | Import quoted CSV, TSV, malformed bytes, phrase with comma and hostile content. | Raw accepted input preserved, row-level errors recoverable, preview inert, no outbound calls. |
| L | Interrupt a scan, switch test profile, rename a field, change an approved draft from another tab or race an external add. | Old snapshot retained or conflict exposed. No unsafe writes or stale approval. Detect any concurrent duplicate on refresh. |
| M | Fail a migration, restore a backup taken before an export, then reconnect. | Valid prior database remains usable. Restored copy requires review and rescan. No automatic resend. |
| N | Cancel generation halfway, simulate OOM and deliver a late suggestion after manual editing. | Completed files reused, manual text intact, no silent overwrite, manual workflow still usable. |
| O | Preview a proposed mapping with a blank note and ambiguous field, review or exclude the affected note, then change its original field. | Proposed preview performs no binding write. A stale resolution stops applying when the relevant field or membership changes; a newly valid mapped duplicate blocks delivery. |
| P | Capture two batches with an attached repeat. Select all approved work for one batch, then edit a selected revision in another tab. | Batch membership includes explicitly linked drafts once. Stale matching selections are rejected. The export preview contains the selected batch's approved drafts. |
| Q | Import a glossary with exact single matches and ambiguous meanings, preview a batch fill, edit one field or add a conflicting entry before applying. | Unique blank answers fill with provenance and require approval. Existing context and manual locks are retained. Changed revisions and ambiguous matches are skipped. |

A–G and I–M gate the daily MVP as applicable to enabled features. H gates audio. N gates generation. A live-gated scenario must be labeled fixture-only until demonstrated.

## Operator recovery

| Detection | User sees and retained state | Safe next step |
|---|---|---|
| Refused connection, auth required or unsupported API | Offline/incompatible plus last verified time. Local work intact. | Start or configure Desktop independently, then retry reads. Never queue an automatic send. |
| Missing page, invalid note, changed profile or suspicious count drop | Coverage warning with previous snapshot and issues. | Check binding, mappings and exclusions. Publish only after a complete comparable scan. |
| Renamed target, field change or template override | Affected rows blocked with preview and drafts intact. | Rediscover by ID, remap, review and reapprove. Do not recreate stale paths. |
| Parse failure or disk full | Raw batch and accepted rows if committed. Otherwise explicit unsaved notice with original text still visible. | Correct failed rows or free space, retry same ID. Never clear on failed commit. |
| Bad suggestion or unavailable model | Field-level error, existing edits and prior assets remain. | Discard, edit or retry selected field only. |
| Missing audio, failed upload, image OOM or cancellation | Mark affected slot unavailable, preserve completed results. | Verify remote media first, retry missing recipe, lower load or remove and reapprove. |
| Rejected add, timeout, crash, lost acknowledgment or failed receipt write | Show confirmed, unsent and uncertain separately. Keep intent and marker. | Follow [reconciliation](anki.md). Retry only proven unsent work. Never infer failure from silence. |
| External deletion or changed note after success | Former/changed evidence beside immutable receipt. | User chooses historical suppression or deliberate re-add after review. |
| Integrity failure or missing volume | Stop writes and offer recovery. No silent empty replacement. | Restore separately and validate per [data](data.md). |

## Five-minute manual walkthrough after fixture setup

Open Inbox with Anki offline. Paste a known word, a whitespace repeat, an inflected form, a phrase and a novel word. Close after Saved. Restart, reconnect to the disposable target and refresh. Inspect one reason, resolve one warning and type one answer. Approve two eligible notes, choose a nested deck and export. Inspect actual notes and cards in Desktop. Paste again and check zero unintended drafts. Rename the test deck and refresh. Check that the old path and new membership are understandable. Repeat with optional audio only after H is enabled.
