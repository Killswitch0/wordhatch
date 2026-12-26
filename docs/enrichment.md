# Local text, audio and images

The daily launcher (`./vocab`) connects Claude Code or Codex for text and enables Kokoro Heart pronunciation and the host picture engine. A local text model is optional. Manual editing and attachments also work in the base Docker image. Each generated result records its source and recipe, and edits invalidate dependent media. A shared generation lock bounds concurrent inference.

## Text and glossary

- Import licensed, UTF-8 TSV glossary entries with `term`, `answer` and optional `example` columns. Unique matches fill blank unlocked answers. Review competing senses individually.
- Claude Code or Codex supplies meanings, examples and picture descriptions ([below](#exchange-with-the-ai-provider)). The optional alternative is a local model in Docker Model Runner. `./vocab setup offline` installs Qwen3.5 9B (`hf.co/unsloth/Qwen3.5-9B-GGUF:UD-Q4_K_XL`, about 7 GB). Among local models the app prefers it and otherwise uses any installed text model. English definitions have been useful in tests. Translations can be inaccurate.
- To select a specific installed model in a manual Compose run, set `VOCAB_DMR_MODEL` and `VOCAB_DMR_REVISION`. Requests use the local Model Runner HTTP endpoint and pass only the requested field, term, purpose, language and selected context. Validate JSON and retain provenance.

## Cards from an AI chat or provider

The learner copies a request and pastes the answer, or Claude Code or Codex does both ([below](#exchange-with-the-ai-provider)). [ai-prompt.md](../src/vocab/ai-prompt.md) is the only copy of the master prompt, and the app adds the words to it. The answer is a paste in mode `ai`: a JSON array of objects.

| Field | Rule |
|---|---|
| `word` | Required. |
| `meaning` | Required, because it shows which sense the picture belongs to. |
| `image_prompt` | Up to 1,800 characters. An empty string means no picture. If it is absent, the local model writes one for a new card. |
| `example` | Optional. With it, the local text model is not needed at all. |
| `id` | The card number from the request. It counts only if the word matches that card too. |

- **Reading.** Each object is read on its own. Text around the JSON, code fences, several arrays or a cut-off end do not affect the other cards.
- **Matching.** By card number, else by the normal word key. The meaning must be the same. If it differs, blank text or untouched local AI text is replaced together with the description, so that both show one sense. For any other text the learner decides. Two senses in one answer make two cards.
- **Protected.** Typed text, own descriptions, own or removed pictures and approved cards change only after a choice on the check page. New words pass the usual duplicate check.
- **Check page.** The import is run and rolled back, so the page shows exactly what will happen. It is skipped when there is nothing to decide.
- **Description order.** Manual, imported, local. The local model never changes the first two, and a changed meaning does not redraw them.

### Another picture for a card

A card with a picture keeps everything until the learner accepts a new version. It waits in `field_meta.image.trial`: description, seed, picture, changed text and new recordings.

| Request | Rule |
|---|---|
| `POST /cards/<id>/picture/new` | Same description, new seed. Text and audio stay. |
| `POST /cards/<id>/picture` | A changed description. It is drawn at once, and the writer of new cards then fits the text to it. If nobody is there, the page asks the learner to check the example. Without a current picture the description is saved on the card and drawn directly, as before. |
| `POST /cards/<id>/picture/improve` | Marks the card with `describe.redo`. The request carries `rejected_image_prompt` and `problem`. The answer brings another scene, an example for it, and the meaning, changed only if it must be. |
| `POST /cards/<id>/picture/text` | The learner's own meaning or example for the new version. It is never replaced by an answer. |
| `POST /cards/<id>/picture/use` | Saves the version that was on the page, all at once. Refused if it changed since. The card then needs approval again. A card in Anki goes through [its own page](anki.md#new-version-of-a-card-in-anki). |
| `POST /cards/<id>/picture/drop` | Removes the new version and a waiting request. A late answer changes nothing. |

Only text that differs is recorded, and other recordings are reused. A meaning that the learner wrote or took from a glossary stays. The local AI changes the example only. New versions are finished before the regular queue. A failed picture or recording keeps its reason and is not repeated. An own picture ends the choice. Media cleanup leaves waiting files alone.

### Exchange with the AI provider

`./vocab` starts a loop on the host if `claude` or `codex` is installed and signed in, which it checks with their own status commands. Before the page opens it tells the app what it found (`POST /describe/assistants`). The loop asks the app for work every five seconds, pipes the request into `claude -p` or `codex exec` and posts the answer back. Both start in an empty folder, without API keys and without the learner's settings. Claude Code runs with no tools. Codex has no such switch, so its tools are turned off one by one and its sandbox is read-only. Because its settings file is ignored, Codex uses its default model.

| Step | Rule |
|---|---|
| Mark | A new card of a paste with the option `describe` gets `describe` in `field_meta_json`, in the same transaction that creates it. The local AI leaves marked cards alone. Duplicates are never marked. |
| Request | `POST /describe/next` names the connected assistants in a header. The first request makes one list of all marked cards of one language, once no paste is being sorted. Each request returns up to ten cards of this list, a new number and the assistant to use, or 204. The loop has three writers, named in a header, and each gets different cards. A writer that asks again, or is silent for 20 minutes, loses its earlier request. The assistant is the one chosen or used last, at first the only connected one. If several are connected and none was chosen, cards wait and the page asks ([D31](decisions.md)). If it is missing, its cards wait. The list, open requests and finished cards are saved in the setting `describe`. |
| Answer | `POST /describe/<number>/answer` saves the raw text as a paste in mode `ai` before reading it, and notes which cards it describes. Nothing is imported yet. An older or unknown number changes nothing. |
| One file | When no card of the list is missing, the app joins the answers into one JSON array in the order of the list, each card once. It saves and imports this file with the rules above, then deletes the partial answers. Every question gets its safe default, so the learner's own work stays. |
| Left over | A card without a usable answer is asked for again, three times in all. Then it needs attention, and the rest of the list is imported without it. |
| Failure | `POST /describe/<number>/failed` keeps the reason. New tries follow after 1 minute, 10 minutes, 1 hour and 3 hours. Then all unfinished cards need attention. Writers that fail together count as one failure. If the learner continues without AI, finished descriptions are still used. |

These addresses require the terminal header and refuse browser requests. Automatic export waits for marked cards, but not for ones that need attention.

## Pronunciation

Kokoro Heart (`af_heart`) is the daily default, selected after listening comparisons with Bella, Michael and Piper Lessac. The full-precision model and voice vectors total about 354 MB and are pinned by SHA-256 in `vocab`. A CPU worker loads once per batch and the cache avoids repeat inference. The Kokoro-only executable temporary mount is required by the phonemizer library. See [D11](decisions.md) and [speech trial evidence](validation.md). Words, sentences and long expressions have separate rates in `KokoroProvider` ([D25](decisions.md)).

Choose one speech override when starting the app manually. Stop the launcher or other Compose app before switching. All overrides retain the registry volume and use read-only models where applicable.

| Provider | Invocation |
|---|---|
| Kokoro Heart | `docker compose -f compose.yaml -f compose.kokoro.yaml up --build -d` |
| Piper | `VOCAB_PIPER_MODEL=en_US-lessac-medium.onnx VOCAB_PIPER_LANGUAGE=en docker compose -f compose.yaml -f compose.piper.yaml up --build -d` |
| eSpeak NG | `docker compose -f compose.yaml -f compose.espeak.yaml up --build -d` |

The Piper example requires the chosen licensed ONNX voice and matching `.onnx.json` config in `models/`. eSpeak includes its pinned Debian package and uses `en-us` by default. Set `VOCAB_ESPEAK_VOICE` and `VOCAB_ESPEAK_LANGUAGE` for another installed voice. Check available English voices with `docker compose -f compose.yaml -f compose.espeak.yaml exec app espeak-ng --voices=en`. Stop a manual override using the same files and `stop`.

**More → Say it differently** allows a different spoken text and speed, useful for ambiguous pronunciation. Inspect word stress and contextual pronunciation before approving. The app stores validated PCM WAV audio. Anki media delivery requires `VOCAB_ANKI_MEDIA=enabled` alongside write mode. Daily startup sets both. A manual image defaults to Anki disabled.

Sources for model selection and licenses: [Kokoro full-precision release](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1), [Kokoro voices](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md), [Piper API](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/API_PYTHON.md), [Piper voice licensing](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/LICENSING.md) and [eSpeak Debian package](https://packages.debian.org/bookworm/espeak-ng).

## Illustrations

The daily engine, stable-diffusion.cpp, runs on the host at port 7860, because Docker on macOS cannot use the graphics chip. The app needs only its local HTTP address, so a build for another system could replace it, but none has been tested. Setup installs the Apple GPU build and its models under `models/image/`:

| File | Purpose |
|---|---|
| `flux-2-klein-4b-Q4_K_M.gguf` | Default FLUX.2 klein 4B weights, about 2.6 GB |
| `qwen3-4b-ud-q2_k_xl.gguf` | Image model's text encoder, about 1.7 GB |
| `taef2.safetensors` | Image decoder |
| `sd-server`, `libstable-diffusion.dylib` | Pinned engine and library |

The separate `bonsai_image_4b-q8_0-q2_0.gguf` from older setups remains a supported fallback if the default weights are missing. The launcher starts the engine with memory mapping and a 60-second weight residency timeout. It reuses an already responding server. Images use four steps and animated-film scenes. Prompt rules preserve the intended subject, depict idioms in context and normally omit words without a visual scene. Existing pictures remain usable without their original weights, provided the registered local or exported bytes are preserved.

The experimental Draw Things adapter is still available through the advanced editor. It requires `VOCAB_DRAW_THINGS_LOCAL=verified`, `VOCAB_DRAW_THINGS_MODEL`, `VOCAB_DRAW_THINGS_REVISION` and `VOCAB_DRAW_THINGS_SAMPLER`, with optional `VOCAB_DRAW_THINGS_STEPS` and `VOCAB_DRAW_THINGS_GUIDANCE`. Choose the local checkpoint, prompt and seed explicitly. Its synthetic contract passes. Real endpoint compatibility and resource use remain unverified.

Manual attachments support validated PCM WAV and non-interlaced 8-bit RGB/RGBA PNG. Review the actual preview before approval. Earlier image model comparisons and speech experiments are recorded in [validation](validation.md) and [decisions](decisions.md). Sources for the installed image stack: [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp), [FLUX.2 klein](https://huggingface.co/unsloth/FLUX.2-klein-4B-GGUF), [Qwen3 encoder](https://huggingface.co/unsloth/Qwen3-4B-GGUF) and [TAEF2](https://huggingface.co/madebyollin/taef2).

## Media contract

- One optional callable per kind. Recipe key hashes canonical inputs, including provider and exact model/voice revisions, normalized spoken text or prompt, language, pronunciation/sense, speed, sample rate, codec, dimensions, seed and settings as applicable. Cache successful results only. Regenerate pictures with a new seed. Manual replacement changes only the selected reference. Keep old versions referenced by approved exports.
- Distinguish recipe key from SHA-256 of final bytes. Bound size, duration and pixels. Decode and re-encode imported pictures to PNG/JPEG, strip metadata and reject invalid, active or unsupported media. Use trusted decoders with timeouts. Write a temporary file inside the volume, verify, then atomically install by digest. Link to the draft by revision. Missing or corrupt bytes invalidate the preview and block an approved media export until repaired or removed and reapproved.
- Before sending, look up `vocab_<fullhex>.<ext>`. Verify existing content by bytes. A mismatch gets a new generated basename. Use base64 data only. The [selected API v1](https://github.com/FooSoft/anki-connect/blob/bf0684b15c02406849f505a9b258f2c040c28dd4/API_V1.md) documents media.store with collision=rename by default. Require explicit collision=rename, include the session, poll operations.get until terminal success, then check the returned safe basename and use media.get to compare bytes. Validate those semantics in V4. If uncertain, stop and inspect. Never send host paths or remote URLs. A file upload is not a note receipt.
- Render only verified names in `[sound:vocab_….wav]` or an app-generated image element. Upload failure never changes a pending note into an export. A crash between upload and creation can leave an orphan in Anki. Recheck and reuse, never auto-clean Anki. For local cleanup, list unreferenced files after a grace period, exclude active jobs, selected assets and retained delivery snapshots, preview count and bytes, then require confirmation. Keep the registry intact.

A failed, cancelled or expired media operation is recorded and may be retried on an explicit subsequent send after checking existing bytes. Pending operations retain their handles. Media previews support HTTP byte ranges.

Speech workers report only a sanitized exception type on failure and explicitly distinguish timeouts. Per-draft validation errors retain their safe messages and processing continues. A voice engine failure stops the batch and shows the count of remaining unattempted items, preserving completed audio and manual edits.
