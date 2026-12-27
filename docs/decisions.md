# Evidence and architecture decisions

Initial desk review on **2026-12-22**, followed by dated implementation decisions. Earlier entries describe the evidence available when each decision was made. See [experiments](validation.md). Recheck mutable pages at implementation and record tested versions there.

## D1 · Own the registry and reuse the rest

[Anki](https://github.com/ankitects/anki) already studies and schedules. Its [editor](https://docs.ankiweb.net/manual/editing) checks first-field duplicates within a note type. The [browser](https://docs.ankiweb.net/manual/browsing) can find duplicates. [Text import](https://docs.ankiweb.net/manual/importing/text-files) supports mapping, delimiters and updates. This is the lowest-effort option for occasional lists. It cannot prove what was deleted after import from the remaining notes alone.

[Yomitan](https://yomitan.wiki/) covers browser capture, dictionaries, pronunciation and direct card mining. [Lute v3](https://github.com/LuteOrg/lute-v3) is the closer alternative if reading and annotating texts dominate. [HyperTTS](https://github.com/Vocab-Apps/anki-hyper-tts) covers audio within Anki. Try those workflows first with synthetic examples. I found no documented guarantee across these tools of independent encounter retention plus recovery of a lost export acknowledgment across arbitrary sources. This is a scope comparison, not proof of absence. Avoid a fork and its ongoing merge cost. Revisit if one passes A–G, I and J in [verification](verification.md) with less customization.

## D2 · Docker is required

One Compose service using a maintained slim glibc Python ARM64 image, one named volume, host Anki. [Docker Desktop terms](https://docs.docker.com/subscription-billing/desktop-license/) include free personal use. Desktop adds a VM, storage lifecycle and a networking boundary. [Volume persistence](https://docs.docker.com/engine/storage/volumes/) and [Compose profiles](https://docs.docker.com/compose/how-tos/profiles/) fit a single app and disposable tests. [Host DNS](https://docs.docker.com/desktop/features/networking/networking-how-tos) identifies the host, with no portable guarantee about loopback-only listeners. Follow the [connection gate](architecture.md). Revisit routing if Desktop changes. Preserve Docker deployment.

## D3 · Small Python web app

| Role | Choice, evidence and maintenance implications |
|---|---|
| Runtime | CPython 3.13 baseline, supported series per [Python lifecycle](https://devguide.python.org/versions/). PSF license. Pin a patched compatible build once ARM64 dependencies pass. Standard library includes CSV, Unicode, HTML parser, HTTP, SQLite and testing primitives. Go offers a convenient binary but complicates sharing the Python NLP and media ecosystem. Rails would supply many conventions for a small amount of UI and still need separate NLP integration. |
| Web | [Flask 3.1 family](https://flask.palletsprojects.com/en/stable/) with Jinja autoescaping and [Waitress](https://flask.palletsprojects.com/en/stable/deploying/waitress/) for one process and threaded requests. BSD-family Flask/Jinja, ZPL-2.1 Waitress. Small amount of local JS for keyboard, save and polling. Conventional forms work across refreshes. We own CSRF, validation and explicit UI state. |
| Alternatives | [NiceGUI](https://github.com/zauberzeug/nicegui) (MIT) is attractive for rapid Python screens but adds a live client/server state model. [FastAPI templates](https://fastapi.tiangolo.com/advanced/templates/) (MIT framework) suit a larger typed HTTP API. [HTMX](https://htmx.org/docs/) (0BSD) can replace repeated fragment fetch logic if it grows. Native UI complicates Docker. Revisit only on observed UI friction. |
| Persistence | [sqlite3](https://docs.python.org/3/library/sqlite3.html), public-domain SQLite, explicit SQL, no ORM. One writer is fine if locks are short. Revisit after measuring contention. |
| Tooling | [uv in Docker](https://docs.astral.sh/uv/guides/integration/docker/) (MIT/Apache-2.0) to resolve and sync a committed lock, [pytest](https://docs.pytest.org/en/stable/) (MIT) for parametrized fixtures. Both build/test only. Freeze transitive versions. Record exact versions and license files at lock time. |
| Linguistic | Standard library plus English dictionary lookup from [LemmInflect](https://pypi.org/project/lemminflect/) (MIT code, 0.2.4 published 13 Dec 2026). Validate packaged data terms, dependencies and ARM64 startup first. [Dictionary API](https://lemminflect.readthedocs.io/en/latest/lemmatizer/) returns possible forms by POS. [spaCy](https://spacy.io/usage/linguistic-features/) (MIT code, separate pipelines) offers contextual tags, but rule mode depends on POS and isolated terms lack context. Revisit for paragraph extraction. |

No Redis, external database, Node build, ORM, vector store, embeddings or ML stack in the core. Keep providers in optional build groups. [Provider decisions](enrichment.md) cover their separate dependencies, weights, costs and experiments.

## D4 · Use the running Desktop integration

[Official development guide](https://docs.ankiweb.net/developers/development) documents add-ons and Python libraries for collections. An in-process add-on couples the app to Anki releases and loses independent offline capture. Direct library access would require sensitive storage and concurrent ownership. Do neither. AnkiConnect adds one host dependency but exposes the open collection over HTTP. Use a small client inside the app. Avoid a wrapper that hides request outcomes. Never automate AnkiWeb.

**22 December 2026 update.** The maintainer's [GitHub repository](https://github.com/FooSoft/anki-connect) had been archived in November 2025. The public GitHub API now reports archived=false and a push on 18 December 2026. SourceHut remained inaccessible to this review. The [published license](https://github.com/FooSoft/anki-connect/blob/bf0684b15c02406849f505a9b258f2c040c28dd4/LICENSE) is GPLv3. Install the add-on separately via [AnkiWeb 2055492159](https://ankiweb.net/shared/info/2055492159) when validating a permitted disposable profile.

**Select API v1.** The maintainer recommends it for new integrations. Public commit [bf0684b](https://github.com/FooSoft/anki-connect/commit/bf0684b15c02406849f505a9b258f2c040c28dd4) provides the [v1 reference](https://github.com/FooSoft/anki-connect/blob/bf0684b15c02406849f505a9b258f2c040c28dd4/API_V1.md) and machine-readable schema. Session validation, string IDs, explicit filtered deck membership, per-item bulk errors and operation states address key risks in this project. The previously proposed compatibility v6 path is superseded. The installed release and Mac route remain unverified, so live integration stays disabled. A single read-only v1 client now passes synthetic tests. See [read contract](anki.md) and [V2 evidence](validation.md). Revisit only if the installed add-on lacks required capabilities and a supported upgrade is unsuitable.

[APKG imports](https://docs.ankiweb.net/manual/importing/packaged-decks) may update existing objects and depend on import choices. [genanki](https://github.com/kerrickstaley/genanki) (MIT, [PyPI release](https://pypi.org/project/genanki/) dated 12 Nov 2023) writes packages and supports stable GUIDs, with no live receipt. Validate current round trips before adopting. Defer APKG unless offline transfer matters. Prefer plain TSV for inspectable interchange. A generated file only proves file creation. Keep file history separate from confirmed live export.

## D5 · Prefer facts over lifecycle automation

A term, an encounter, a draft, a remote observation and an export receipt answer different questions. Store these facts directly. One lifecycle enum would conflate a currently absent note with a never-exported term. A complete scan is simpler than incremental invalidation across deck moves and deletions. Pay a measured scan cost and disclose stale reads. Deferred writes and unique operation tags cost extra calls and leave visible metadata in Anki, but make interrupted writes inspectable. Revisit if a verified API supplies atomic idempotent creation or scans measurably impede daily use.

## Follow-up D6 · Offline morphology fallback

22 December 2026. Offline uv resolution failed at system-configuration initialization under the active sandbox, so broader dictionary installation is pending. A reviewed finite set of English relationships covers the required examples and sends every relation to review. This keeps the identity path predictable and provider-free. Revisit when LemmInflect can be installed and tested in ARM64 Docker, including false-warning rates against the same regression pairs.

Follow-up implementation extends this fallback with bounded regular inflection candidates, indexed by existing surface keys. The rule version is `english-reviewed-regular-2`. The number of candidate forms per surface is small, and a generated relationship can only request review. Existing rows participate immediately without a key migration. Synthetic scale and symmetry tests pass. Revisit dictionary coverage or rule refinement after observed false warnings or missed real forms, including comparatives.

## D7 · Keep optional enrichment explicit and bounded

22 December 2026. Use the imported TSV glossary, WAV and a bounded truecolor PNG decoder in the core. Piper inference is an optional subprocess boundary using the documented [Python API](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/API_PYTHON.md). Actual package installation and voice validation remain open. A general decoder and encoder would simplify JPEG/MP3 import and broader compatibility once the locked ARM64 dependency trial passes. Until then, reject unsupported encodings and retain the original core dependency set.

For local text suggestions, use the documented [Docker Model Runner API](https://docs.docker.com/ai/model-runner/api-reference/) with an explicitly installed model and validated JSON response. The experimental Draw Things host adapter follows the interface discussed in [issue 127](https://github.com/drawthingsai/draw-things-community/issues/127), with related compatibility reports in [issue 142](https://github.com/drawthingsai/draw-things-community/issues/142) and [issue 180](https://github.com/drawthingsai/draw-things-community/issues/180). Community issue reports are provisional evidence for integration. Keep both providers disabled until the local route, output format, quality and resource experiments pass. One shared lock bounds simultaneous requests, no runtime downloads, no external APIs. Revisit only after actual use establishes a need and hardware measurements support it.

## D8 · Respect existing field order

22 December 2026. A regular note type can use a vocabulary field other than its first field. Require the term mapping to equal the collection's verified word mapping and require either the term or required answer to occupy the first field. Full mapped collection rechecks enforce word identity while the Anki validation response independently enforces first-field constraints. Synthetic tests cover successful creation, external mapped-word conflicts and unrelated first-field conflicts. Actual template behavior and installed Anki validation remain V4 gates. This avoids forcing the user to reorganize otherwise compatible note types.

## D9 · Explicit review of exceptional mapped notes

23 December 2026. A relevant note type may contain a blank or ambiguous mapped field. Blocking every delivery until that field is fixed externally would make an otherwise useful collection unusable. Permit an explicit local term or intentional exclusion tied to the exact mapped contents, mapping and known card membership. Keep broad coverage errors protected. Store the small decision map in the existing binding and retain applied evidence in complete scans. A changed fingerprint requires a fresh review, while normally extractable fields return to ordinary mapping. The synthetic export test confirms that a reviewed blank field allows delivery and that later valid duplicate content blocks it. This supplies a practical recovery path without editing Anki or adding a separate exception service.

## D10 · Low-footprint speech fallback image

23 December 2026. The optional `runtime-espeak` build target and Compose override provide a direct Linux ARM64 speech path without model weights or Python inference dependencies. Use the pinned [Debian Bookworm package](https://packages.debian.org/bookworm/espeak-ng) and its matching data and shared library versions. A configured voice must appear in the installed voice list, and the provider records the package revision, voice, spoken text and speed in the recipe. The [documented CLI](https://manpages.debian.org/bookworm/espeak-ng/espeak-ng.1.en.html) supports the required UTF-8 stdin and file output. A user can choose this fallback while Piper packaging and quality trials remain open. The default image remains small. Synthetic command tests pass; the optional image requires a real build and playback validation before adoption as a pronunciation provider.

## D11 · Kokoro executable temporary mapping

23 December 2026. The Round 3 reviewer reproduced a shared-library mapping failure when the phonemizer copied its eSpeak library into the container's noexec temporary mount. The reviewer generated valid WAVs with the same image and executable temporary mount. The user approved setting `/tmp:size=64m,exec` only in the Kokoro override. This allows executable mappings from that 64 MiB temporary filesystem, including execution of a program placed there. The base and other pronunciation overrides retain their existing temporary-mount options. The model mount remains read-only and the container retains its other restrictions. Revisit this exception if the library gains a supported loading path outside the temporary directory. Final Compose validation remains open.

## D12 · One page and automatic preparation

23 December 2026. The learner found the separate inbox, preparation, mapping and export screens harder to use than the task itself. The home page now covers paste, questions, cards and sending. Preparation is automatic for blank fields. One click approves and sends the shown card versions. The protections stay: revision-bound approval, a fresh Anki read, duplicate checks, no automatic sending and no resend after an unknown outcome.

Trade-offs. AI text can reach Anki if the learner does not read it, so it is labeled on the card. An installed local model is used without separate configuration, and the app still never downloads one. Preferences use the existing settings table, so no migration was needed. The earlier screens stay as advanced tools instead of being removed. Revisit if automatic text is often wrong or if cards are sent unread.

## D13 · Complete cards from the learner's own template

23 December 2026. The learner's note type has separate fields for word, IPA, sound, image, meaning, example, and recordings of the meaning and example. A target mapping can now name a field for each part. Parts without a field keep the earlier behavior, so existing mappings still work. The preview renders the note type's own templates and CSS from the last Anki check in a frame without scripts.

- **Text.** One model call per card returns meaning, example and a picture description. The example must contain the word, or it is asked for once more and then left blank. If neither sentence contains the word, the app reports a possible misspelling.
- **IPA** comes from the voice engine's phonemizer, not from the language model, so it matches the recording. Words with two pronunciations, such as *record*, may need a manual correction.
- **Pictures** use a host process because Docker cannot use the Mac's graphics chip. It listens on 127.0.0.1 only and allows one extra address, `host.docker.internal`, through its own option. Photos were clearer than drawings and two steps were enough. Pictures are skipped for abstract words and longer phrases.
- **Anki timeout** rose from 5 to 120 seconds. Real Anki paused for 10 to 50 seconds in the background. A longer wait is safer than an unclear result. A closed Anki still fails at once.

Trade-offs. A card takes about 13 seconds, mostly speech on the CPU. Revisit if translated meanings matter, because the tested 4B model translates poorly.

## D14 · Simple pictures, calmer speech and dictionary definitions

23 December 2026. The learner found the first real cards poor: distorted people, rushed speech and wordy text. The same models stay, because better use of them was enough. This replaces the picture style and text prompt in D13.

- **Pictures.** One object per picture, never people, as a flat illustration. SD-Turbo [ignores negative prompts and guidance](https://huggingface.co/stabilityai/sd-turbo) and filled empty space with clutter with every sampler tried. Drawing over a white page with a soft spot in the object's color (img2img, strength 0.95, two steps, sgm_uniform) gave clean backgrounds and true colors. More steps washed out colors. Flash attention and direct convolution were slower.
- **Speech.** Kokoro at speed 1.0 read sentences at 183 to 259 words per minute. Sentences now use the model's own speed control at 0.78, about 140 to 160. Single words use 0.85 with a full stop and the voice style of a 41-phoneme text, because the style for very short text is clipped. Sentence pauses are at least 0.5 seconds.
- **Text.** The model writes the example first and then defines the word as used there, which stopped mixed-up senses. Definitions follow dictionary style and do not repeat the word. One correction round, then light cleanup of labels and Markdown. Text typed by the learner is never cleaned.
- **Older cards** are remade only when the learner clicks. Typed text, own files and approved cards stay.

## D15 · Bonsai pictures and undistorted single words

23 December 2026. The learner heard a click after *fragile* and found the pictures confusing. Both were traced and measured. This replaces the picture part and the single-word part of D14.

- **The click came from the model's input.** Raw model output already had it. Trimming, WAV writing, storage and playback added nothing. D14 gave single words the style of a longer text, which left ticks at the end. It also slowed them to 0.85, which made the model add a voiced "uh" before the word. All four voices tried did the same at that pace.
- **Fix.** Single words use the voice's own style, no added full stop and pace 1.1. Phrases of two to four words use 0.9. The worker looks for ticks in the last sound and tries two other paces if it finds any. Nothing is cut or filtered. Short silence is added around the recording. Sentences were clean and keep their settings, so they are not recorded again.
- **Pictures use [Bonsai Image 4B](https://huggingface.co/prism-ml/bonsai-image-ternary-4B-mlx-2bit)** (Apache-2.0), a compact version of FLUX.2 klein 4B, in the same engine. The learner chose it after the first results. It draws people and simple scenes well, so those are allowed again. Ideas, adverbs, idioms and anything with written words still get no picture.
- **Not chosen.** The full klein 4B was not benchmarked after that choice. MiniT2I needs a 3 GB text encoder and 100 steps in this engine. SeFi-Image has a non-commercial license.

Trade-off. A picture takes about 30 to 50 seconds on a busy M2 instead of 7. Pictures are made in the background. Three steps would save about a quarter but left small speckles. Bonsai often gets relations wrong, such as a bird *outside* a cage. Revisit if waiting becomes a problem.

## D16 · One script for setup, daily use and trials

23 December 2026. `./vocab` replaces separate commands for the engine, Compose and models.

- **Setup is the only step that downloads.** Every file has a fixed address and SHA-256 checksum. Daily starts only check that files exist.
- **A trial** adds `compose.try.yaml`, which keeps `/data` in memory, and turns Anki off. It cannot touch saved words or the collection.
- **Every start rebuilds the app** from the Docker cache, so code changes are picked up. If that fails, such as offline, the last image is used.

## D17 · Pictures that show the right meaning

23 December 2026. The learner entered *Jesus* and got a boy with a book. This replaces the picture style and the picture rules in D15.

- **Cause.** The text model understood the word ("A religious figure…") but described the picture as "a man with a calm face holding a book". The picture engine never sees the word, so the meaning was lost there. The full FLUX.2 klein 4B drew the same boy from the same description, so a larger picture model alone does not help.
- **Fix.** Still one text request per card. The model now names the subject before it describes the picture. The app adds a missing name, repeats the subject for the picture engine, drops details about written words instead of the whole picture, and drops literal words of an idiom.
- **Idioms** may have a picture of their real meaning. Adverbs, grammar words and ideas without a scene still get none.
- **Style.** An animated-film look with a soft background replaces flat drawings on white, which caused floating heads and arms.
- **Compared on this Mac with the same descriptions.** [FLUX.2 klein 4B Q4](https://huggingface.co/unsloth/FLUX.2-klein-4B-GGUF) (Apache-2.0, 2.6 GB) made fewer body mistakes than Bonsai at nearly the same speed. [Z-Image-Turbo Q4](https://huggingface.co/unsloth/Z-Image-Turbo-GGUF) (Apache-2.0, 3.9 GB) took more than twice as long and was not clearer. Klein was recommended after the comparison. It is now the default setup model, with the earlier Bonsai fallback retained. On 23 December the installed klein, encoder, decoder and engine hashes matched the launcher pins.
- **Not tried.** FLUX.3 Image Klein needs 16 steps and a second 2.5 GB text encoder. Qwen-Image 2.1 Turbo and MOSS-Image need text encoders of 5 GB or more, which did not fit on the disk.
- **No automatic check of finished pictures.** It would need a vision model in memory beside the others. The Mac already uses more than 12 GB of swap.

Known limits. The 4B text model sometimes invents a color, such as a red light on a lighthouse, and *reluctant* and *whisper* are still unclear. Older pictures change only through **Make them again**.

## D18 · Safe use with a real Anki collection

23 December 2026. The learner will move from a test profile to a collection with years of reviews.

- **Follow, do not switch.** The app remembers a setup per profile and activates it when that profile is open. This replaces the typed profile name and the "different source" option. Following is safe for reading. Writing always needs the confirmation.
- **No default deck.** The saved default was the fullest existing deck, one click from a write. It now holds only the note type and fields. Older settings keep working and their deck is ignored.
- **Reading is not permission to write.** The duplicate-check scope and the destination are separate. A new deck made by the app joins a limited scope, so later checks see its cards.
- **One confirmation.** It is fingerprinted and rebuilt on send. The session ID in every AnkiConnect request closes the remaining gap: the pinned add-on rejects a request from an earlier session just before running it.
- **Evidence per profile.** Test-profile words no longer hide words in the real collection.
- **No migration.** The setups live in the settings table.
- **Limits.** AnkiConnect gives no permanent collection ID, so the name is the guard. A deleted and recreated profile with the same name looks the same until the count-drop check or the learner notices. Another program can still add the same word between the last check and the write.

## D19 · Fast groups and automatic export

23 December 2026. Adding cards took about 7 seconds each, and large batches needed the learner at the end.

- **Cause.** 97% of the time was waiting for Anki: 1,438 small requests for ten cards at about 50 ms each. Most repeated the same complete reads and session checks. Encoding, media bytes and SQLite took under 2 of 72 seconds.
- **Fix.** Related requests travel together, and up to 20 cards share the reads. All checks remain, once per group instead of once per card. No parallel connections: four threads only halved the time per request.
- **Trade-off.** A lost reply can leave up to 20 cards unsure instead of one. The app now looks right away and settles what a complete read proves. An unsure card is freed without a click only when its Anki session has ended.
- **Permission per batch.** It is stored with the batch and compared with a live read. It is not a setting, so it can never become a standing permission. A changed profile ends it even if the learner switches back.
- **The new deck is created at export**, so turning it off leaves no empty deck.
- **500 cards are prepared** instead of 100, because a night's batch would otherwise stop halfway.
- **Sleep.** `./vocab awake` uses the Mac's own `caffeinate` while the app reports work. The app runs in Docker and cannot do this itself. No background service and no changed settings. A closed lid still puts the Mac to sleep.
- **No migration and no new dependency.**

## D20 · A larger text model and objects drawn alone

23 December 2026. *harmonica* became a boy with a gourd full of holes. This replaces the text model of D13 and adds to the picture rules of D17.

- **Two causes.** The 4B text model invents how things look. The picture model does not know some objects by name either: "a harmonica" alone gave a walkie-talkie.
- **Asking the 4B model for more detail made it worse**, such as "seven rows of holes" and "a handle on the side".
- **Text model.** Qwen3.5 9B at 4 bits replaces Qwen3 4B. It describes most objects correctly and writes better definitions. The app prefers it by name and falls back to any installed model. The wait for an answer is now three minutes, because the first one can take 40 seconds.
- **Rules.** Things are a separate kind. They are drawn alone and whole, always with the word itself, and details about people or use are dropped. Buildings and places keep their scene.
- **Tried and dropped.** WordNet descriptions broke the hourglass and accordion. Realistic and encyclopedia styles turned a harmonica into a stone. A rule for plain part names and arrangement did not help. Qwen3.5 4B is close at half the size, but put a heart beside the stethoscope and missed the harmonica.
- **MLX** was not measured. It is not installed in this Docker Model Runner and would be a second runtime. Reports for this model on other Macs show about 25 to 40% more speed.

Trade-off. Text takes about 15 seconds per card instead of 4, and 3.6 GB more disk. Memory is tight on 16 GB. Known limits: harmonica, anvil and trombone are still drawn wrong, and portraits such as Napoleon can get invented clothes or hair. Attach an own picture for those.

## D21 · Descriptions that show how a thing is built

23 December 2026. The prompts were still those written for the 4B model. This replaces the object rules of D20.

- **The description decides.** With correct descriptions written by hand, the same picture engine and style drew a believable harmonica, anvil and trombone. This corrects D20, where the trombone was thought to be beyond the picture model. It knows few unusual objects by name, so the text has to give their shape.
- **The app deleted important parts.** The filter against people also removed "each arm holding a candle-shaped bulb". 9 of 71 object descriptions lost a part. *Holding* and *used* no longer count as people.
- **Rules for things.** The best known variety, then outline and proportions, then two or three parts and where they sit, one of them the part that does the work. Before that the model lists the proper part names in a new field `parts`. It recalls names better than looks. The list is not sent to the picture engine.
- **Examples leak.** With a violin and a wheelbarrow as examples, harmonicas and sextants got handles. A button and a drum replaced them.
- **Limit.** The model does not know how some things look, and a larger share of detail means more invention. [Artificial Analysis](https://artificialanalysis.ai/articles/qwen3-5-small-models) measured 14.7% correct facts for the 9B with reasoning and 12.8% for the 4B.
- **Tried and dropped.** Thinking mode (no answer after 2,500 tokens and 5.5 minutes). A free reasoning sentence and separate shape slots. Qwen's recommended sampling (more inventions, so temperature 0.3 stays). Encyclopedia introductions as reference (they explain use, not shape). A plain style. "No valves" in the prompt (no effect). Negative prompts (pixel-identical result). A 4-bit text encoder for the picture engine helped the sextant and hurt the trombone, so 0.8 GB more is not justified yet.

Trade-off. About 3 seconds more text per card. Harmonica, trombone, sextant, metronome, bagpipes and Napoleon are still wrong. **New picture** changes only the seed, so it cannot repair a wrong description.

## D22 · Card text from ChatGPT or Claude, pictures drawn locally

23 December 2026. The 9B model does not know how many things look (D21), larger models do. The learner carries a request and an answer by copy and paste. No API, account or browser automation is involved, and the local workflow is unchanged.

- **Format.** JSON. Descriptions contain commas, quotes and semicolons, which easily break CSV, and TSV depends on tabs surviving a chat window. Plain text needs its own rules for every field. Objects are read one by one, so one damaged object or a cut-off answer costs only itself.
- **Fields.** `word`, `meaning` and `image_prompt`, plus `example` and `id`. With the example no local text call is left. The meaning is required because the picture belongs to one sense.
- **No new pipeline.** An answer is a saved paste with its own mode and uses the same preview, confirmation, duplicate check and automatic export. The check page runs the real import and rolls it back, so there is no second set of matching rules. No migration: the description lives in `field_meta_json`.
- **One prompt file.** The button and the reader use `src/vocab/ai-prompt.md`. It is under `src/` because only that folder is copied into the image.
- **Length.** See D23 for the length the master prompt asks for. [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp/blob/addada6/src/conditioning/llm_conditioner.cpp) pads FLUX.2 klein prompts to 512 tokens and does not cut longer ones. [Diffusers](https://huggingface.co/docs/diffusers/main/en/api/pipelines/flux2) also uses 512 by default. With the style sentence that leaves about 450, so the app accepts 1,800 characters. The earlier 1,500 character cut is gone. Token counts are estimates from about 4.3 characters per token.
- **Identity.** A card number counts only together with the right word. A different meaning is never replaced silently.
- **Order.** Manual, imported, local. The app still adds its picture style to every description, so all cards look alike.
- **Two senses in one export.** The first card for a word used to reopen the question for a second card with its own meaning label, and the automatic export then left it out. The labeled card is now sent after the plain one and keeps its earlier decision. The duplicate check before each send is unchanged.

Trade-off. The answer is written elsewhere, so its quality depends on that model, and the word list leaves the Mac when the learner pastes it there.

## D23 · A master prompt written for FLUX.2 klein 4B

24 December 2026. The master prompt now lists the weaknesses of the picture model and what to write instead. It stays one file for every kind of word.

| Weakness | Evidence | Rule in the prompt |
|---|---|---|
| Uncommon things become the nearest familiar one | Own pictures from the name alone: sextant as a compass, anvil as a hammer, harmonica as a control box, trombone as a trumpet. [R2F](https://arxiv.org/abs/2410.22376) finds that familiar concepts help with rare ones. | Never rely on the name. Begin with the shape that rules the wrong thing out. |
| The beginning counts most | [Vendor guide for FLUX.2](https://docs.bfl.ml/guides/prompting_guide_flux2) | Silhouette, proportions and view in the first two sentences. |
| Long prompts lose accuracy | [DetailMaster](https://arxiv.org/abs/2505.16915), all 10 models where length was compared. The vendor calls 30 to 80 words usually ideal, more for complex scenes. | Three to seven parts, described exactly. Usually 100 to 200 words for a thing with parts. |
| Positions and counts | [GenEval 2](https://arxiv.org/abs/2512.16853): FLUX.1 has 37% of positions and 56% of counts right. | One short sentence and one place per part. Exact numbers up to four. |
| "Without" is ignored | [T2I-NSI](https://arxiv.org/abs/2611.09304), tested on FLUX.2 klein 9B. Negative prompts do not exist for FLUX.2. | Describe only what is there. |
| Small square picture | 512 pixels are 32 by 32 cells for the model. | Large subject, long things diagonal, tiny parts left out. |
| Words and layers taken literally | Own pictures: rounded bar as a tin, the "curved horn" of an anvil as a bull horn, three layers as three loose plates. | Shape words, plain comparisons, one closed body seen from outside. |

This corrects the wish for ever longer text: 238 words made the trombone worse, 157 words in the new order made it right twice. Prompting cannot repair counting, regular patterns and lettering. No vendor guide for klein was available, so the FLUX.2 guide and tests of related models stand in for it.

## D24 · Claude Code through a pipe instead of an exchange folder

24 December 2026. Copying requests and answers by hand was the last manual step of D22. The request was for a shared folder with request and answer files. A simpler way does the same.

- **A pipe, not files.** `./vocab` already runs the picture engine on the Mac, so it can also run a small loop: ask the app, `claude -p`, post the answer. The raw answer is saved in SQLite before it is read. That leaves no half-written files, no folder watcher, no clean-up, no second store and no change to the Compose files.
- **The mark is on the card.** The waiting state is saved with the card, so there is no job table and no migration. Several pastes cannot mix, because an answer is matched by request number, card number and word.
- **No rights for Claude.** It runs with `--tools ""` and `--safe-mode`, so text in a word list cannot make it do anything on the Mac. API keys are removed from its environment, so it uses the plan of the learner and never a paid key.
- **On by default** when Claude Code is found, with a visible box that remembers the choice. This is the one place where the app sends words out by itself.
- **Other assistants.** ChatGPT and Claude in the browser cannot reach local files or this app, so they keep the copy and paste of D22. Codex CLI followed on the same day through the same loop.
- **Codex.** It has no switch for "no tools". Turning off its tools by name left none that worked: in a test it could not read a file in its own folder. A later Codex version may add tools, and then the read-only sandbox still prevents changes but not reading. Check the list in `vocab` after a large Codex update.
- **The learner changes the assistant, not the app.** An automatic change after a usage limit would send words to a second company unasked. One button does it.

Trade-off. Answers are imported without a check page. Questions get the answer that changes nothing of the learner's.

## D25 · Library for thousands of words, and deleted words added again

24 December 2026. The Library was a list of names and places. Deleting a note in Anki was recognized correctly, but coming back meant a checkbox under "Add another meaning" and an empty card.

- **One query, no search engine.** Each request builds one row per word in memory and compares text in Python. This handles accents and curly apostrophes without a second copy of the data. An index of text is not needed at 10,000 words.
- **One index.** Migration 012 adds `draft(term_id, state)`. Without it, each card read all past exports.
- **Recognition is unchanged.** A deleted card is not a deleted note. Only a complete check that no longer finds the note counts.
- **Add it again** copies text, tags and media of the last exported card into a new card and keeps the old card and its receipt. It is sent only after the usual confirmation. If the note returns to Anki first, the new card is blocked, because it would be there twice.
- **Two speech rates.** Sentences use 0.80 instead of 0.78, about 5% quicker. Kokoro rounds sound lengths, so 0.803 is already 10%. Words, short phrases and long expressions to learn keep their pace. Sentences at 0.78 still count as current, so nothing is recorded again by itself. **Record again** makes a new one.
- **Media may be cached by the browser.** Their address is the hash of their content. Pages are still never cached.

Trade-off. Words that came only from Anki have no meaning here, so they are found by their word only.

## D26 · Claude or Codex first, Qwen only on request

24 December 2026. Larger external models describe pictures clearly better (D22), but setup still downloaded 7 GB for the local text model. This changes the defaults of D16, D20 and D24.

- **Setup** downloads only pictures and voice. `./vocab setup offline` adds Qwen. A question comes only in Terminal, and only if nothing could write the cards. Installed models are never removed.
- **Signed in, not only installed.** The launcher asks `claude auth status` and `codex login status`, without API keys and without showing their output.
- **The app hears it before the page opens.** Otherwise the first paste after a start could miss the assistant.
- **One choice.** Settings has a single list: Claude, Codex, local AI or nobody. It uses the existing preferences, so there is no migration.
- **No silent change.** The app remembers the assistant it used. If that one is missing, cards wait, also when the other assistant or a local model is there. Before, the other installed assistant took over.
- **Terminal and `./vocab try`** follow the same choice. They used only the local model before.

Trade-off. Without internet and without Qwen, new cards wait or get their meaning by hand.

## D27 · Long lists in parallel groups of ten, one JSON file

24 December 2026. The request was for groups of about 50 words. Measured with the master prompt and the commands of the loop, 50 words of all kinds:

| Assistant | Words per request | Seconds per request | Words per picture description |
|---|---|---|---|
| Claude | 10 | 38 to 51 | 154 |
| Claude | 25 | 94 and 101 | 155 |
| Claude | 50 | 175 | 151 |
| Codex | 10 | 64 | 151 for the first ten words |
| Codex | 25 | 113 and 124 | 129 for the same ten words |

- **Ten stays.** No answer lost, repeated or cut off a word. Larger groups gave nothing better, and Codex wrote less. Claude needed about 20% more output tokens in groups of ten than in one of 50. A failure costs only ten words.
- **Three at a time.** This is what makes long lists faster. Eight parallel requests also worked, but three load the Mac and the plan's limit more gently.
- **One file at the end.** The cards change only when the whole list is there. Before, each answer was imported at once. The joined JSON uses the normal import, so there are no second rules and no migration.
- **A word that fails three times does not block the others.** The page names it.

Trade-off. The first picture comes later, and after a usage limit finished descriptions wait with the rest. **Continue without AI** uses them at once. One measurement per size, so small differences may be chance.

## D28 · Two CI jobs

24 December 2026. One job runs the existing Docker tests on an ARM64 Linux runner, starts the real app image and checks that a saved word survives a restart. The other tests `./vocab` on macOS with stand-ins, because the script runs only there. Ruff reports only real mistakes (`E9`, `F`), not style. Models, real assistants and Anki stay out of CI. Actions are pinned by commit, and Docker layers are not cached because the image builds quickly.

## D29 · Images for ARM64 and x86-64

24 December 2026. The Compose files no longer force `linux/arm64`, because nothing in the images needs it. Docker builds for the machine it runs on, so a Mac still gets ARM64. This changes D28: the Docker tests now run on both kinds of Linux runner.

The app is meant to stay neutral. Only `./vocab` is limited to macOS on Apple Silicon so far, because it downloads a Metal build of the picture engine and uses macOS commands. The documents claim other systems only as far as they are tested. Revisit when someone can test a setup script on another system.

## D30 · A new picture beside the old one

26 December 2026. After about 700 cards the pictures look good, but a few show the wrong thing, such as a standing chair for *upside down*.

- **Two causes.** A state word alone does nothing: "an upside-down chair on a table" gave a standing chair, and *inside out*, *backwards* and *face down* failed the same way. FLUX.2 klein also repairs unusual states against a correct description. An overturned table with "four legs pointing up" got a second top, and a crooked cake became straight.
- **Two real cards.** The *upside down* and *dented* cards were read from the registry in read-only mode. The chair description was right ("all four legs pointing straight up"), and the image model ignored it. The can description asked for a "large deep hollow" with edges and a "dark center", and the model cut that shape out of the metal.
- **Master prompt.** One new section with three questions: the familiar everyday situation, the condition that makes the picture true, and the nearest wrong idea. Position and direction are written as geometry. A changed surface is written in everyday words with its cause, on a whole familiar thing. Our first version asked for geometry everywhere and still gave a can with a window. The prompt grew from 8,536 to 10,792 characters. The descriptions stayed the same length (737 instead of 727 characters on average), but Claude thinks longer: 5,154 instead of 2,536 output tokens and 45 instead of 21 seconds for eight words, measured once. No rule names a single word. Mistakes become rarer, they do not end.
- **The learner chooses.** A new picture, from the same or another description, waits in `field_meta.image.trial` beside the current one. Text, audio, approval and revision stay as they are until **Use the new one**. Before, a new picture replaced the old one at once. No migration.
- **Get a better description** uses the existing exchange. The request carries the rejected description and what the learner says is wrong. Only the new description is taken from the answer.
- **Cards already in Anki** can get a new picture to save by hand. The app still never changes a note. The pinned add-on has `notes.update`, which writes only the named fields and touches no card or schedule, so replacing one picture is possible. It would change a core rule and needs a separate decision and a live test.
- **No automatic check yet.** Claude Code (images in `stream-json` input) and Codex (`--image`) can judge pictures with the existing login. See [evidence](validation.md#wrong-pictures-and-checking-them--26-december-2026). Haiku called the standing chair correct, so a cheap first pass misses exactly these errors. Sorting words by risk first saves little, because checking everything is cheap.

## D31 · No preferred AI provider

26 December 2026. The app supports Claude Code and Codex and stays neutral between them.

- **No default between two.** Until now Claude was used if both were connected and nothing was chosen, only because it came first in a list. Now the words are saved, the cards wait and the page asks once. This changes the rule of D24 and D26 for this case. One connected provider is still used without a question.
- **Choices are kept.** A saved choice stays, also if it came from the old default, because the app cannot tell the two apart. **Settings** changes it.
- **Words.** Pages speak of the AI provider or an AI chat. A provider is named where the learner chooses it, where words are sent to it, or where it behaves differently. Lists are in alphabetical order.
- **Facts stay.** Measured differences, such as those in D22 and D27, are kept with their evidence. Older entries here and in the validation log keep the names used then.

## D32 · Finished decks for another profile

26 December 2026. An exported card could not be sent again. Pasting its word in another profile made a new card with new text and usually a new picture.

- **A deck is what the receipts say.** The Decks page groups confirmed exports by profile and deck name, so there is no new table and no migration, and older exports are included. The name is the one from the export, also if the deck was renamed in Anki later.
- **Copies, only while sending.** After the confirmation each card is copied with its text, tags and media references, as **Add it again** does. The old card and its receipt stay. Copies that did not arrive are removed, so the deck simply offers them again. A card with an unclear outcome stays protected. Background work leaves finished copies alone.
- **The same checks.** The confirmation page, the live comparison and the sender are the existing ones. The open profile decides what is a duplicate. Words that were deleted there stay out and need **Add it again**.
- **Second meanings** go too, but not beside a note that the app did not make, because that note may already have this meaning.
- **Related words.** A card that was exported before does not ask again about words the learner already saw here. Only a related note that the profile itself brings, such as its own *harbor* for *harbors*, still holds the card back.
- **Two cards for one word** in one manual export: the second was refused, because its permission was fixed before the first arrived. The sender now sends it in a second round. This also repairs normal exports.

## D33 · A new version of a card, also in Anki

26 December 2026. With D30 a new picture could show a bicycle while the example still spoke of a chair.

- **One proposal.** The waiting picture of D30 now also holds changed text and its recordings. Everything is checked together and saved in one transaction. No migration.
- **Two ways, no settings.** **New picture** is the same idea. **New picture and example** is another scene. A description that the learner types counts as another scene, because the app cannot tell a small change from a big one. The writer is asked to keep an example that still fits, so nothing is recorded again then.
- **The sense stays.** The request says that the meaning is fixed and may only be reworded if it contradicts the scene. The local AI does not touch the meaning.
- **Notes in Anki can change now.** This replaces "never changes a note" from D30, at the learner's request, for one case: the changed fields of a note that the app made, after a page that shows them. `notes.update` of the pinned add-on writes the named fields and nothing else. We read this in its source and have not tried it in real Anki. See the [rules and limits](anki.md#new-version-of-a-card-in-anki).
- **No lasting link.** A change made in Anki is not copied back here. It is only shown when it would be replaced.

## D34 · Subjects the picture model can draw

26 December 2026. With the prompt of D30, *upside down* became a mug lying on its side and *dented* a car door with a smooth fold that looks designed. Both descriptions were correct, and nothing was lost on the way: the engine gets the description word for word plus the style sentence.

- **Cause.** For these pictures the limit was the picture model, not the description. Of 14 upside-down pictures of a chair, mugs, glasses and cars, one was right, with nine different wordings of our own and of both providers. All eight of people and animals had the right position, three of them with wrong arms or hands. More geometry did not help. The prompt of D30 even advised "a simple thing" for unusual positions, which led to mugs and glasses.
- **Order of work in the master prompt.** First the visible proof of the meaning, then the nearest wrong idea, then three possible subjects and the one that the model can draw this way, then the simplest scene. The proof stands beside the state word in the first two sentences. A table shows this for six kinds of words. None of them is a word that failed.
- **Three measured weaknesses are new in the list.** Unusual positions work reliably only with people and animals. One damaged place on a smooth surface becomes a hole, a part or a design line, while dents all over an old pot or bin were recognizable in seven of seven pictures. Words of violence and deep places tear a surface open. Everything named is drawn: a dent "as wide as a dinner plate" got a disc, and the shopping cart that caused it stood in the picture.
- **No picture** is allowed when no ordinary scene shows the meaning without misleading. It is not a way out for difficult words.
- **The example is written after the picture** and names the same main thing. One provider had written about a bicycle under a picture of ice cream.
- **A rejected picture.** The request now says: if the old description was right, take another subject instead of more words.
- **Text encoder and length.** klein reads layers 9, 18 and 27 of Qwen3 4B, here with 2-bit weights. The [pinned engine](https://github.com/leejet/stable-diffusion.cpp/blob/addada6/src/conditioning/llm_conditioner.cpp) fills prompts up to 512 tokens and does not cut longer ones. Our longest saved description has 887 characters, so length was never the problem. The engine reads round and square brackets as weights and removes them, so the prompt forbids them. [Black Forest Labs](https://docs.bfl.ml/guides/prompting_unified_reference.md) says of klein only that it gets exactly what is written and prefers prose. The [model card](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B) warns that it may not follow the prompt.
- **Not done.** No rule for a single word, no second model call, no automatic check of each picture, no new dependency. See [evidence](validation.md#subjects-the-picture-model-can-draw--26-december-2026).

Trade-off. The prompt grew from 10,792 to 13,800 characters. The provider prefers people and animals for positions, so a card may show a girl on a bar and not the mug that the learner thought of. *Inside out*, harmonica and thimble stay wrong. For these the ways out are an own picture, no picture or a stronger picture model. The most promising next step is a check of each finished picture by the chosen provider with one redraw. It found these errors here, but it means more model calls, so the learner decides.

## D35 · Poses and connections the picture model can draw

26 December 2026. With D34 *upside down* had the right position, but the bodies were often impossible. The checks of D34 had asked about the meaning, so some of these pictures counted as right.

- **Cause.** We looked again at the saved pictures. All five of children hanging by their bent knees were impossible: feet stuck to the bar, extra hands or a missing arm. The descriptions were correct. The model fails where a joint or contact is hidden. Standing, sitting, lying, a handstand and two hands around one thing came out naturally.
- **Choice of subject.** Of three possible subjects, those that do not show the meaning go first. Then the one wins that the model draws most reliably and that looks natural. People stay where behavior, feeling or a body carries the meaning.
- **Two more weaknesses in the list.** Hidden joints and contacts, and guessed connections between parts. Both say what to choose instead. The final check follows each limb and part to what holds it.
- **No upside-down objects.** They look simpler, but only one of 14 was right in D34. The advice is a pose that rests openly on the ground.
- **Not done.** No sentence such as "perfect anatomy", no second model call, no change to style, settings or the local AI. See [evidence](validation.md#natural-bodies-and-connections--26-december-2026).

Trade-off. The prompt grew from 13,800 to 15,898 characters. Pictures use calmer poses, and *upside down* will often be a handstand.

## D36 · A picture only if it helps

26 December 2026. The master prompt asked whether a picture is possible. For borderline words a scene can nearly always be found, so *on behalf of* got a captain with a trophy and *approximately* a half-full jug.

- **The new rule.** The provider imagines someone who sees the picture without the word. If they would most likely name a different, simpler idea, and no other ordinary scene changes that, the description stays empty. This replaces the older advice to skip only when no ordinary scene was found.
- **Not too strict.** Being abstract or difficult is no reason to skip. Feelings, qualities of people, actions, ideas and idioms with a clear everyday scene keep their picture.
- **Unchanged.** An empty description already meant no picture, and the local AI does not fill it. No code change and no extra AI call. The local AI keeps its own rule.

Trade-off. The prompt grew to 16,442 characters. The finished card does not say that the picture was left out on purpose, only the import preview does. See [evidence](validation.md#a-picture-only-if-it-helps--26-december-2026).

## D37 · The deck name on a card comes from Anki

27 December 2026. Every exported card said "4000 Essential English Words", whatever its deck.

- **Cause.** The title was plain text in the learner's note type. The app only reads that template. Decks that reach another profile as a file can bring their own copy of the note type. Here it became "4000 EEW+" beside an older "4000 EEW", so the edit has to be made in the type that the cards use.
- **Correction.** The learner puts Anki's `{{Deck}}` in the template. Anki fills it in whenever it shows a card, so old cards and renamed decks follow at once. The app never edits templates.
- **Preview.** Only the app's own preview needed code, because it left `{{Deck}}` empty. It shows the deck name from the export, or "Deck name" before that. It does not follow a later rename in Anki. See [evidence](validation.md#deck-name-on-cards--27-december-2026).

## Scope review

The main residual risk is concurrency across two applications. A local transaction cannot make a remote write atomic. Keep recovery conservative. The smallest useful cut is saved input, identity, observation and review. Defer the export ledger until writes, media metadata until media, and any persistent job table until an actual scheduling need. Keep these decisions current with dated changes, evidence and consequences.
