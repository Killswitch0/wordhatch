# Implementation roadmap and status

**23 December 2026.** The daily workflow is implemented. Profile following, new-deck export and the confirmation page are implemented and tested with a fake Anki only ([evidence](validation.md#real-profile-safety--23-december-2026)). Faster group export and automatic batch export ran against the disposable profile in real Anki ([evidence](validation.md#faster-export-and-automatic-batches--23-december-2026)). The learner has completed a walkthrough in a disposable Anki profile. The earlier Docker/macOS suite reported 370 passed and one skipped. The cleanup audit then verified 369 host tests, eight JavaScript regressions and real Kokoro synthesis; Docker and two socket tests were blocked by sandbox permissions. See [audit evidence](validation.md#cleanup-audit--23-december-2026). Current commands are in the [README](../README.md).

The roadmap is the implementation tracker. Keep historical measurements and verification outcomes in [validation](validation.md), and material decisions in [decisions](decisions.md). Preserve each outstanding live gate.

## Implemented slices

| Slice | Current behavior | Contract and acceptance |
|---|---|---|
| 0a · Docker skeleton | ARM64 and x86-64 app, locked dependencies, isolated tests. Idle shutdown and scratch-volume recreation verified earlier. Named-volume rehearsal pending. | [Architecture](architecture.md), V1 |
| 0b · Anki contract | API v1 discovery, read and write client with scope/session checks. Synthetic and disposable-profile walkthrough evidence. | [Anki](anki.md), V2/V4 |
| 0c · Language trial | Conservative English normalization and reviewed irregular/regular form rules. Dictionary experiment deferred. | [Identity](identity.md), D/V3 |
| 1a · Durable capture | Save raw input before processing, resume interrupted batches and retry submission IDs safely. | [Data](data.md), B/I/K |
| 1b · Registry and matching | Explainable duplicates, encounter history, explicit correction/merge and separate purposes. | [Identity](identity.md), B–E/J |
| 1c · Observe Anki | Full mapped coverage, historical evidence, deck membership and fingerprint-bound note resolutions. | [Anki](anki.md), A/J/L/O |
| 2a · Batch imports | Files, CSV/TSV, Anki exports, column preview, context and row-error recovery. | [Product](product.md), B/I/K |
| 2b · History review | Library with search by meaning, preview, batch actions and Add it again. Dated evidence, corrections and matching policy. | [Identity](identity.md), C/E/J |
| 2c · Approval | Home card editor, advanced editor and scoped bulk preparation with revision checks. | [Product](product.md), G/I/L/P |
| 2d · Recovery | Backup/restore, portable JSONL/TSV and explicit media cleanup. Synthetic archive tests pass. | [Data](data.md), M |
| 3a · Preflight | Exact fields, template/deck checks, fresh duplicate decisions and frozen revisions. | [Anki](anki.md), A/B/E/L |
| 3b · Recover one send | Durable operation markers, readback and conservative reconciliation. Uncertain sends require review. | [Anki](anki.md), F/V4 |
| 3c · Selected delivery | Explicit send, deck creation, progress, stop and resume. | [Anki](anki.md), A–G/I–M |
| 4a · Glossary | TSV import, revision-bound field suggestions and unique-match blank-field batch fill. | [Enrichment](enrichment.md), G/N/Q |
| 4b · Speech | Three audio slots on a complete card, Kokoro Heart default, optional Piper and eSpeak, cache reuse and byte-verified media delivery. | [Enrichment](enrichment.md), H/V5 |
| 4c · Local text | Installed Model Runner model fills blank definitions/examples and provides picture descriptions. IPA from local pronunciation processing. | [Enrichment](enrichment.md), G/N/V7 |
| 5a · Manual pictures | Validated PNG attachments, preview, replacement and safe media delivery. | [Enrichment](enrichment.md), H/N |
| 5b · Local image generation | stable-diffusion.cpp daily engine; FLUX.2 klein is the default setup model, Bonsai fallback retained. Experimental Draw Things adapter remains opt-in. | [Enrichment](enrichment.md), V6/N |
| 6 · Convenience | One-page paste/review/send, keyboard navigation, stdin capture and `./vocab` setup/start/trial/stop. Earlier workflows remain in Advanced tools. | [Product](product.md), B/I/K |
| 7 · Large batches | Export of all ready cards with one confirmation, automatic export of one batch, `./vocab awake`. | [Anki](anki.md#automatic-export-of-one-batch), A/F/I/L |
| 8 · Help from an AI chat | Copied request, JSON answer by paste or file, matching with a check page, own picture descriptions. | [Enrichment](enrichment.md#cards-from-an-ai-chat-or-provider), B/C/G/I/N |
| 9 · AI provider without copying | `./vocab` connects an installed Claude Code or Codex CLI. Marked cards wait for its answer, then continue by themselves. The optional local AI is used only if chosen, or if no assistant was ever connected. | [Enrichment](enrichment.md#exchange-with-the-ai-provider), B/C/G/I/N |
| 10 · Choose between two pictures | A new picture waits beside the old one. Own description, or a better one from the chosen AI provider. Cards in Anki get a file to save. | [Enrichment](enrichment.md#another-picture-for-a-card), G/N |
| 11 · Finished decks for other profiles | The Decks page sends exported cards again to the open profile, without generating anything. Tested with two fake profiles only. | [D32](decisions.md), [Anki](anki.md) |
| 12 · New version of a card | Another scene brings a matching example and its recording. One review, one **Accept & Save**, and a confirmed update of the existing note. Tested with a fake Anki only. | [D33](decisions.md), [Enrichment](enrichment.md#another-picture-for-a-card), [Anki](anki.md#new-version-of-a-card-in-anki) |
| 13 · Pictures that are true | The master prompt starts from the visible proof of a word and chooses subjects that the picture model can draw. It also chooses poses and connections that the model draws naturally. Positions are better, things with many joined parts, single damaged places, clothes inside out and rare small objects remain weak. | [D34 and D35](decisions.md), [evidence](validation.md#natural-bodies-and-connections--26-december-2026) |

The [acceptance scenarios](verification.md) define the referenced lettered IDs. The [validation experiments](validation.md) define V1–V7.

## Remaining verification

- **V1 / recovery** — recreate the named registry volume with synthetic data, rehearse backup and restore through Docker, and verify starting Docker Desktop from closed.
- **V2/V4 / Anki** — user reports the disposable-profile walkthrough passed. Run the [two-profile walkthrough](verification.md#two-profile-walkthrough) before using a real collection. It includes the interrupted-create/uncertain-send drill. Also check playback and appearance inside the Anki client. No personal-profile tests.
- **Changing a note** — run the [note update walkthrough](verification.md#note-update-walkthrough) in a disposable profile before using it on a real collection.
- **Overnight** — run one real batch with the real models and `./vocab awake`, with the screen off.
- **V5 / audio** — listen to the revised recordings, verify Piper synthesis in Docker if opting into Piper, and verify real Anki playback.
- **V6 / images** — review the latest FLUX.2 klein prompts in the running app and actual Anki preview. The comparison recorded 39 seconds/picture median for klein and 36 for Bonsai. Confirm resource usage under the intended workload. Live Draw Things remains unverified.
- **V6/V7 / Qwen3.5 9B** — make cards with it inside the running app and watch memory during a long batch. See [evidence](validation.md#picture-prompts-for-the-9b-model--23-december-2026) and [D21](decisions.md).
- **ChatGPT and Claude answers** — paste a real answer from each, one of them for a long list, and export the cards to the disposable profile. See [evidence](validation.md#descriptions-from-chatgpt-or-claude--24-december-2026).
- **Claude Code and Codex exchange** — run a long list, meet a real usage limit, and export the cards to the disposable profile. See [evidence](validation.md#exchange-with-claude-code--24-december-2026).
- **V7 / text** — continue judging English quality and translation accuracy. The local model was exercised with real generation, with translation errors reported.
- **Other systems** — on a real Linux machine, try audio, pictures, Anki and `./vocab`. Windows is untested. See [D29](decisions.md).
- **Browser** — Chrome walkthrough passed in earlier real-browser checks. Safari and Firefox remain untested.

The latest image and speech review pages are local evaluation artifacts. Their measurements and known limitations are recorded in [validation](validation.md#pictures-that-show-the-right-meaning--23-december-2026) and [D15–D17](decisions.md).

## Working on the project

Read [engineering rules](../AGENTS.md), [product](product.md), the relevant contract and [verification](verification.md) before editing. Complete a selected slice with its applicable acceptance tests, record both passed and blocked checks, and preserve data and existing behavior. New capabilities require evidence of actual need.
