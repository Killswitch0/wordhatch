# Product requirements and interaction

One learner, one local registry, one explicitly selected Anki collection at a time. Optimize time to **saved**, then accuracy of decisions, then time to export. The daily workflow includes capture, preparation and export, plus local enrichment. The [tests](verification.md) define observable results.

## Required behavior

| ID | Commitment |
|---|---|
| R1 | Accept single terms, phrases, lists, UTF-8 text, CSV, TSV and mapped Anki vocabulary. Preserve submitted data and optional source context before processing. Never require enrichment or Anki to capture. |
| R2 | Explain exact, normalized, historical, pending, ignored, variant and inflection matches. Keep each encounter. Allow deliberate new purposes and corrections without weakening unrelated protections. |
| R3 | Show Anki presence with scope, profile and observation time. Separate unknown from absence. Preserve old spellings, deck evidence and confirmed receipts. |
| R4 | Let the learner edit, reject, approve and batch-select notes. Show destination, mapped fields, tags and actual selection before export. Require explicit approval of the current revision. |
| R5 | Add to existing or explicitly created normal decks, check again at delivery, report each outcome and recover from interruptions. Leave existing learning data alone. |
| R6 | Work locally in Docker, survive restarts, support portable backup and restore. No required cloud, model, telemetry or recurring cost. |
| R7 | After MVP, offer independent field suggestions and optional reusable previewable audio and images. Missing providers must never prevent manual work. |

## One work surface

```text
Wordhatch                                     Add words   Library   Settings
What did you learn today?
[ Paste words or phrases, one per line                                     ]
[Add words]  ⌘ or Ctrl + Enter                       ▸ Import a file or a table
▸ Last paste: 12 words, 8 new, 3 you already have
Your call   ran looks like a form of “run”, in Anki.   [Keep as a card] [Skip]
Your cards                                                       7 of 8 ready
[x] take off                                                    ▶  More   ✕
    leave the ground
You choose the deck in the next step.                [Add 7 cards to Anki]
```

This replaced the separate inbox, preparation and export screens on 23 December 2026 ([D12](decisions.md)). Those screens remain under **Settings → Advanced tools** and keep the behavior described below for encounters, preparation, export and registry.

**Automatic.** After a paste the app checks Anki if the last check is older than ten minutes, fills blank meanings from a unique glossary match, Claude Code, Codex or the optional local model, generates an example and IPA, records word/meaning/example audio and makes a picture when appropriate. It works on the newest 500 open cards and shows the newest 100. It never replaces typed text and repeats a failed step only on request or for an automatic export. With **Get meanings and picture descriptions from** ticked, new cards wait for Claude Code or Codex first ([D24](decisions.md)). It never sends anything to Anki without a confirmation. Settings can turn audio, AI and pictures off.

**New version of a card.** **New picture** keeps the idea, text and audio. **New picture and example**, or a changed description, also brings an example that fits. The meaning changes only if it must. Picture, description, text and audio are checked together beside the old card, can be edited, and are saved with one **Accept & Save**, in Review and in the Library. For a card in Anki a second page shows the changes on the note and asks ([D33](decisions.md)).

**Decks.** Lists every deck that got cards from here, with the number of cards the open profile does not have yet. One button leads to the usual confirmation page with the profile, the old deck name and the duplicates left out ([D32](decisions.md)).

**Questions.** Ask only when a word may be a duplicate, cannot be read, or is already in Anki. One answer settles both words of a pair.

**Sending.** One button names the count. With nothing unticked it is **Export all N ready cards** and includes finished cards beyond the page. It approves the card versions on the confirmation page, reads Anki again, repeats all checks and sends small groups. A card that changed after display is not sent. Unknown outcomes are never sent again and link to recovery.

**Automatic export.** A box under the paste field, off each time, leads to the same confirmation page before the cards exist. The permission belongs to that paste ([D19](decisions.md)). The page shows progress, a way to turn it off, and one summary at the end.

**First use.** Focus the empty box. Adding words works without Anki. **Connect Anki** suggests the open profile, note type and fields. The learner confirms them. No empty dashboard.

**Capture.** Enter in single-line mode saves. Pasting line breaks expands to a textarea, where Enter inserts a line and Cmd+Enter saves. Always allow explicit list mode. Focus returns to capture on save. Give immediate Saved plus batch ID after commit, then processing counts. Keep the text and options on failure, including expired restart tokens and ambiguous responses, and retry the same submission ID. An expired token requires a new explicit submission and any file must be selected again. Files stay recoverable from the saved batch on parse error. Context expands inline for sentence, title, URL, date, notes. Browser paste is explicit. No clipboard polling.

For large batches, the inbox provides decision and batch filters and pages of 100 encounters. The separate capture-history list exposes all saved batches, including failed parses and original inputs. The explicit Anki exported text format reads leading headers, previews the selected vocabulary column and optional HTML extraction, and requires confirmation before recording historical evidence. Previously saved choices remain selected when reviewing a binding. The default study language can be changed through the Registry.

The preparation workspace can open directly from an individual capture batch. It shows drafts explicitly created, attached or linked by encounters in that batch, while separately created learning purposes remain available from the general preparation list. The all-matching action displays the current count and checks identifiers and revisions when submitted. Approve and next follows the selected batch, and auxiliary editor actions retain its navigation context.

**Parsing.** Default one phrase per nonblank line. Offer quoted comma or semicolon list, tab list, and table with delimiter, header and column preview. Suggest a mode when ambiguous, show the first rows and candidate count before committing a split. Never split on spaces or infer that a comma in prose starts a new word. Use CSV quoting rules including multiline cells by default. The literal-quotes option treats quotes as ordinary text in lists and tables. A stopped parser reports the physical line, reason and unread suffix. A fully read replacement closes orphaned drafts even if individual rows have issues. Preserve blank lines in the original. Save rejected row numbers and reasons, permit reparse without duplicating accepted work. Paragraph extraction later requires an explicit preview and selection.

**Review.** Tab to a primary inbox or preparation row link. Up and Down focus adjacent rows on the visible page, and Return opens the encounter or card editor. Space toggles the focused preparation row’s existing selection checkbox. Esc from a non-editable control on a detail page returns to the corresponding list, retaining its batch and focusing the original row when visible. Cmd+Enter in the editor saves and approves if eligible. Text entry and native controls retain their usual keyboard behavior. Show visible focus, text status in addition to color, labeled controls and announced save/errors. Stack the editor below the list on narrow screens. Persist edits on blur and before navigation or approval. Show pending save, saved revision or conflict. Keep both edits visible on a conflict. Do not replace a focused editor during refresh.

The editor also offers Approve and next to save and approve the current revision and navigate to the next pending draft. A failed approval stays on the current draft. Before submitting another media or suggestion form, the browser saves pending editor changes and refreshes the submitted revision. Chrome walkthroughs and JavaScript regression tests are recorded in [validation](validation.md). Safari and Firefox remain open.

**Reasons.** Open a row to see raw form, key, rule, matching items, pending draft, deck paths and dated history. Offer Add context, Open existing, Keep separate with a reason, Ignore or Correct. Ignore suppresses future work until undone. Reject closes only this draft. A reversible skip affects this encounter. Link, Keep and Skip record the selected action and prior evidence, and accept an optional typed reason. A correction still requires a reason. Use [identity rules](identity.md). A new meaning prompts for a short distinguishing label. Explain any Anki duplicate exception before applying it.

Encounter source context can be edited later through the encounter page. Dated previous values and the raw batch are retained. Stale edits display saved and submitted values so the learner can resolve the change. The card editor controls prepared example text and approval revisions.

**Prepare.** A draft needs a term and one useful answer. Show front and back with the selected Anki template, and optional audio/image controls. The final appearance and playback should be reviewed in Anki. Tags are editable chips. Regenerate one field into a comparison, then accept or discard. Manual changes survive. In the bulk tools, keep Prepare and Approve separate. A batch action names the selected rows and skips unresolved, invalid or changed rows with reasons. Select page and Select all matching are distinct. Freeze the selected IDs and revisions when starting.

**Export.** The home page leads to one confirmation page with the open profile, exact deck, new or existing, card count, duplicates left out of the same pastes, note type and template. A new deck with an unused name is preselected. An existing deck needs a choice and a tick. Any change since the page was shown asks again. Show exact count of approved notes, destination path, note type, example mapping, warnings, any exceptions and optional media. One explicit final action, which on the home page also approves the shown versions. A deck creation is a separate named action with path preview, including any parents. Show queued, checking, confirmed, blocked and uncertain counts, with Stop after current, Inspect and Retry safe items. A refreshed mismatch returns the affected row to review. No automatic export on approval or reconnect.

**Library.** Search by word, merged spelling, meaning, example or source. Capitals, accents and word order do not matter, and matches in the word itself come first. All, In Anki, Your cards, Needs attention and Deleted in Anki are always visible with their counts. Date, missing part, deck and rarer states wait under More filters. A preview shows the card and edits open ones. The address keeps search, filters and page, and a cookie keeps sort, page size and view. Batch actions reuse the export confirmation ([D25](decisions.md)). Show facts together on the word page, including earliest and latest encounter, notes grouped with their decks, matched forms, decisions and receipts. A Recent activity filter opens saved batches, row errors and attempts. Reopen interrupted work here.

**Settings.** Group study language, optional translation language, matching policy, scope, Anki status and mapping preview. Show counts per mapped, excluded and unresolved type. Advanced settings reveal provider controls only when available. Show the open profile and follow a known one without a restart. Clear stale coverage on profile changes. Never imply a disconnected snapshot is current. All loading states permit capture.

Review unresolved mapped fields individually in the Anki mapping panel. A manual term or a reasoned exclusion is bound to the reviewed evidence. The registry displays the applied review and the original field. Compatible target fields and decks are offered during preparation. The inbox provides explicit Anki refresh and guards against navigation with unsaved capture input.

## Convenience backlog

First try a bookmarked local page and keyboard focus. If repeated context switching hurts, try a system shortcut forwarding selected text through an explicit local capture flow with a preview. A Compose CLI reading stdin helps file-heavy sessions. A global hotkey or floating window requires host installation. Defer each until measured demand. Prefer existing reader CSV exports and [Yomitan](https://yomitan.wiki/) for browser lookups. No automatic browser history, clipboard or reading-library access.

The New inbox filter shows encounters with open linked drafts. The original duplicate decision and the current draft state appear together. After a failed refresh, target choices use the most recent complete catalog for the current mapping revision, with its date. Autosave retains text and tags if a new target is incomplete, retains the previous target, and warns before leaving unsaved edits or target selections. Explicit save and approval validate the target. Field suggestions follow the chosen note type.
