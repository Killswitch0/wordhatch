# Wordhatch for Anki

Wordhatch turns words and phrases into reviewed Anki cards on your computer. The app remembers previous encounters, checks duplicates across decks, and makes meanings, examples, IPA, audio and pictures.

<table>
  <tr>
    <th width="33%">1. Add words</th>
    <th width="33%">2. Get finished cards</th>
    <th width="33%">3. Export to Anki</th>
  </tr>
  <tr>
    <td><img src="docs/images/add-words.webp" alt="The Add words page with eight English words and phrases, one per line"></td>
    <td><img src="docs/images/generate-cards.webp" alt="Finished cards with pronunciation, meaning, example, picture and audio buttons"></td>
    <td><img src="docs/images/export-to-anki.webp" alt="The confirmation page with the Anki profile, the number of cards and the new deck"></td>
  </tr>
</table>

Every word stays in your **Library**, with its picture, meaning and audio:

![The Library with eight picture cards: windowsill, noodles, melt, raincoat, rusty, desk lamp, spices and laundry basket](docs/images/library.webp)

- **The AI provider you choose** writes the meanings and picture descriptions. Claude Code and Codex are supported equally, with the login you already have and no API key. Your new words are sent to Anthropic or OpenAI for this. A local AI is also possible.
- **Your computer** records the audio, draws the pictures and keeps all your data.
- **Qwen 9B**, a local AI, is optional. It writes the text without internet, but describes pictures less exactly.

## Quick Start

The app runs in Docker and is not tied to one operating system. The setup script `./vocab` currently supports macOS 26 or newer on Apple Silicon. For other systems, see [Where it runs](#where-it-runs).

You need:

- [Docker Desktop](https://www.docker.com/products/docker-desktop), opened once
- [Claude Code](https://code.claude.com/docs/en/setup) or the [Codex CLI](https://developers.openai.com/codex/cli), signed in. Run `claude` or `codex` once in a terminal.
- for sending cards, [Anki](https://apps.ankiweb.net/) with the [AnkiConnect add-on](https://ankiweb.net/shared/info/2055492159) (code `2055492159`). Restart Anki after adding it.

Get the code with `git clone`, or download it as a ZIP file from GitHub. Open a terminal in the project folder and run this once:

```sh
./vocab setup
```

After that, one command starts everything and opens the page:

```sh
./vocab
```

Setup finds Claude Code and Codex by itself. If you have both, the page asks you once which one to use. The app has no favorite. It asks a question only if it finds neither.

| Other tasks | Command |
|---|---|
| Try a few cards without Anki | `./vocab try fragile "break the ice"` |
| Keep the computer awake while cards are made | `./vocab awake` |
| Stop | `./vocab stop` |
| Add the optional local AI | `./vocab setup offline` |
| Run automated tests | `docker compose --env-file /dev/null run --rm --build test` |

| Setup | Downloads | Free space needed |
|---|---|---|
| Standard, `./vocab setup` | about 5 GB: pictures and voice | 7 GB |
| With local AI, `./vocab setup offline` | about 12 GB: the same and Qwen 9B | 14 GB |

Setup checks downloaded files, resumes interrupted downloads, skips complete files and never deletes models. The app itself never downloads models.

### Without Claude Code and Codex, or without internet

1. Turn on Docker Model Runner: `docker desktop enable model-runner`
2. Run `./vocab setup offline`.
3. Start with `./vocab`. If Claude Code or Codex is connected too, choose **Local AI** in **Settings**.

You can do this at any time later. Without any AI, the app still makes audio, and you write the meanings yourself or [copy them from a chat](#by-hand-with-any-ai-chat).

### Change who writes the cards

Choose Claude, Codex, the local AI or nobody in **Settings → New cards**. The box under the text field does the same for Claude and Codex. The app never changes to another one by itself. If your choice is not available, new cards wait and the page says so.

Open **http://127.0.0.1:8787** if the browser does not open automatically. Daily startup starts Docker if needed, starts or reuses the local picture engine and opens the app. The trial uses temporary storage, disables Anki and discards its cards when stopped. The daily app and trial share the same address, so starting one stops the other.

## Where it runs

| System | Status |
|---|---|
| macOS 26 or newer, Apple Silicon | All features, with `./vocab`. This is the setup in daily use. |
| Linux, ARM64 and x86-64 | The core app is tested on every push: adding, reviewing and editing words. Audio, pictures, Anki and `./vocab` are not tested on a real Linux machine. |
| Windows | Not tested. There is no setup script. |

Start only the core app with `docker compose --env-file /dev/null up --build -d` and open **http://127.0.0.1:8787**. Without the script, no AI is connected, but you can [copy meanings from a chat](#by-hand-with-any-ai-chat).

Only two parts depend on the system: the script, and the picture engine it installs, which is built for Apple graphics chips and macOS 26. The app reaches the engine through a local address, so a build for another system could take its place.

## Use it every day

1. Paste words or phrases, one per line. Press **Add words** (⌘ or Ctrl + Enter).
2. Resolve possible duplicates, such as *ran* and *run*, with **Keep as a card** or **Skip**. New cards fill in as generation finishes.
3. Press **Review** to see both sides using your Anki template. Edit any field, regenerate individual parts, attach your own media, listen and approve. Your edits save automatically. Untick cards you want to leave for later.
4. Press **Export all N ready cards**, or untick some and press **Add N cards to Anki**. You don't have to open or approve cards one by one. One page shows the profile, the deck, the number of cards, the duplicates left out and the note type. A new deck is already chosen. Press **Create "…" and add N cards**. Keep the Anki window visible while cards are added.

On first connection, choose **Connect Anki**, review the open profile, note type and field mappings, then confirm. The app remembers mapping choices and vocabulary history. Nothing is written to Anki unless you confirmed the profile and deck for those cards.

No suitable note type yet? The separate [Anki Style](https://github.com/Killswitch0/anki-style) template has a field for every part of a card. It is optional, and your own note type works too.

### Cards from your AI provider, without copying

Large external models usually describe how things look more exactly than the small local AI. The pictures are still drawn on your computer. `./vocab` connects what is installed and signed in.

1. Type your words. Add a hint in brackets where a word has several meanings: `bank (side of a river)`.
2. Leave **Get meanings and picture descriptions from** ticked and press **Add words**. If you have both, choose one next to it. Until you choose, new cards wait.

That is all. The page shows **Waiting for AI descriptions**, **Descriptions received. Generating cards** and **Completed**. For cards you already have, press **Better pictures with external AI**, tick them and press **Generate descriptions**.

- The words, with any meaning and example already on the card, are sent to Anthropic (Claude) or OpenAI (Codex). Untick the box to keep them on your computer. The app remembers your choice.
- It uses the limits of your Claude or ChatGPT plan, not an API key. A list of any length is split into groups of ten, and three groups are written at the same time. Finished groups are saved. Pictures and audio start when the whole list is written. Under **Last paste** you can then download it as one JSON file.
- Your last choice also counts for cards that still wait. If you choose **Local AI** in Settings, waiting words are not sent out any more.
- **Needs attention** says what went wrong. After a failure or a usage limit the app tries again by itself for about four hours. You can also press **Try again now**, **Use … instead** for the other provider or **Use the local AI** (**Continue without AI** if no text model is installed). An answer that could not be used is saved and linked.
- You can close the page or restart the app at any time. Waiting cards continue, and finished groups are not written again. Words you add meanwhile form the next list.

### By hand, with any AI chat

A chat in the browser cannot read or write files for this app, so here you carry the text by copy and paste.

**New words**

1. Type the words into the box, one per line. Add a hint in brackets where a word has several meanings: `bank (side of a river)`.
2. Press **Copy request for an AI chat** and paste it into the chat you prefer.
3. Copy the whole answer, paste it into the same box and press **Add words**. For an overnight run, also tick **Automatically export to Anki when generation is complete**.

**Cards you already have**

1. Press **Better pictures with external AI** above your cards, tick the cards and press **Copy request**.
2. Paste the answer into the box on that page and press **Import answer**.

- A clean answer is imported at once. If a word is missing, unreadable or has another meaning than your card, the app shows it first and asks.
- The descriptions are detailed, so a long list comes in several answers. If an answer stops early, write "continue" in the chat. Paste both parts together, or one after the other.
- The picture description is used word for word. The app only adds its picture style at the end. You can read and change it in **Review**. Empty the field to get the imported text back.
- **A picture shows the wrong thing?** Open the card in **Review** or in the **Library**. **New picture** draws the same idea again and keeps the text and audio. **New picture and example** makes another scene with an example that fits it. You can say what is wrong or what to show, or change the description yourself. The new version appears next to the old card. Look, listen, change the text, then press **Accept & Save** or **Keep the old card**. For a card that is already in Anki, you first see which fields change on your note, and nothing changes there until you confirm. Review history stays.
- Your own description comes first, then the imported one, then the one from the local AI. Your own text, pictures and approved cards change only if you choose that.
- You can also save the answer as a `.json` file and use **Import a file or a table**.
- To use the request without the app, copy [the master prompt](src/vocab/ai-prompt.md) and write your words below it.

### Large batches overnight

1. Open Anki with the right profile and plug the computer in.
2. Paste the words, tick **Automatically export to Anki when generation is complete** and press **Add words**.
3. Check the profile and deck on the next page and confirm. That is the last click.
4. In a terminal, in this folder, run `./vocab awake`. Leave a laptop's lid open. The screen may turn off.

In the morning the home page shows how many cards were made, added, left out as duplicates or not added, and in which deck. With pictures on, expect one to one and a half minutes per card, so 200 words take most of a night.

- The permission is for that paste only and is off by default. **Turn off** ends it at any time.
- Before adding, the app compares the profile, deck and note type with what you confirmed. If anything changed, it adds nothing and keeps the cards. Press **Turn on again** to confirm anew.
- If Anki is closed, the cards wait and are added when the same profile is open again. Finished cards are not made again, also after a restart of the app.
- A card with a missing meaning, recording or picture is tried twice more and then stays in the app. The other cards are added.
- Without `./vocab awake` an idle computer can fall asleep and everything pauses. It continues when the computer wakes up. The command changes no system settings and ends when the work is done.

**Library** finds any word by its spelling, meaning or example. Click a word to see its card, listen, edit it or make a new version of one part. Tick words to add several cards to Anki at once. Words you deleted in Anki are under **Deleted in Anki**, and **Add it again** makes a new card with the same content. The search, filters and page stay when you open a word and come back.

**Settings** controls study language, automatic preparation and advanced tools. Use **More** on a card for tags, attachments and regeneration. Use **Import a file or a table** for CSV, TSV, or Anki exports. Select the historical Anki import option for words that have already appeared in Anki, even if the original deck is gone. Choose the vocabulary column by its one-based position and review the preview. Anki file headers and raw input are preserved.

## Using your real Anki collection

Make a backup in Anki first (**File → Create Backup**).

- **Switch profiles.** In Anki, use **File → Switch Profile**. The app follows within about 10 seconds while its page is open, without a restart. Each new profile needs **Set up** once. After that its setup returns by itself.
- **See which profile is connected.** The home page shows **Connected to Anki profile …** with a green dot. The profile is shown again before you add cards. If Anki has a profile open that the app does not know, the app reads no cards from it and adding is off.
- **Add cards to a new deck.** This is the normal choice, and the app creates the deck for you. You do not need to make an empty deck in Anki. You can change the suggested name. A name that is already used is refused.
- **Send a finished deck to another profile.** Switch the profile in Anki, open **Decks** and press **Export … cards** next to a deck. Check the profile and the deck name, then confirm. Text, audio and pictures are used as they are, and nothing is generated. Words that this profile already has are left out. The first profile is not touched.
- **Your existing decks** are only read, to find words you already have. To add cards to one, choose **A deck I already have**, pick the deck and tick the box. The app never picks one for you and never uses the Default deck as a fallback. It has no commands to edit, move or delete notes, cards or decks, or to change reviews, note types, templates or settings. Media files never replace existing ones.
- **Duplicates** are checked in all decks of the open profile, unless you limited the check in Anki setup, and in the cards the app added to that profile. Words in your test profile do not count as duplicates in your real one. Words you chose to skip or ignore are remembered everywhere.
- **If something changes** after you see the confirmation, such as the profile, a deck, the note type or a card, nothing is added and you confirm again.
- **If adding is interrupted**, the app lists the words that were added, the ones that were not, and any it is unsure about. It checks unsure cards at the next complete look at Anki. A card that is there is marked as added. A card is offered again only if Anki was restarted and there is no trace of it. Any other unsure card stays in the **delivery log**, where you can press **Check in Anki**.

The app knows a profile by its name, because AnkiConnect gives no permanent ID. If you rename a profile, set it up again. If you replace the collection inside a profile, use **Change note type or fields** and tick **This profile now holds a different Anki collection**.

## Models and settings

| Feature | Daily setup |
|---|---|
| Text | Claude Code or Codex. A user-provided TSV glossary can also supply definitions. |
| Text, optional | Qwen3.5 9B (4-bit, about 7 GB) in Docker Model Runner. If it is missing, another text model installed there is used. |
| Pronunciation | Full-precision Kokoro 82M, American English Heart voice. Word, meaning and example audio. |
| Pictures | Host stable-diffusion.cpp with FLUX.2 klein 4B Q4, a Qwen3 text encoder and a small decoder. Earlier Bonsai weights are a supported fallback if klein is missing. |

The picture engine needs its own small Qwen3 file to read descriptions. It is not the optional text model, so do not delete it. Pictures run on the graphics chip and usually take about 30–50 seconds on an Apple M2. Grammar words and abstract ideas may have no picture. Turn automatic generation off in **Settings**. Manual editing and older cards continue to work without models. Import a glossary with `term`, `answer` and optional `example` columns from **Settings → Advanced tools → Glossaries**.

The launcher enables Anki delivery and media in daily mode. The direct Docker startup below leaves Anki disabled and runs the core image without optional speech packages or the host image launcher. It can still discover already running local generation engines.

```sh
./vocab stop
docker compose --env-file /dev/null up --build -d
# Stop this manually started instance before using ./vocab again:
docker compose --env-file /dev/null stop
```

Words from the terminal go to the same AI as words from the page. For stdin capture while the daily app is running, pipe UTF-8 text into `docker compose --env-file /dev/null -p vocab -f compose.yaml -f compose.kokoro.yaml exec -T app python -m vocab.cli capture --language en`. If the acknowledgment is uncertain, retry the same text using the printed `--request-id`.

Additional [provider options and configuration](docs/enrichment.md) include eSpeak NG, Piper, explicit text model selection and experimental Draw Things. [Anki connection and mapping](docs/anki.md) covers read/write modes and the local networking fallback.

## Troubleshooting

| Problem | What to check |
|---|---|
| Setup failed or a model file is missing | Run `./vocab setup` again. It checks files against pinned SHA-256 hashes. |
| Meanings stay empty | Look in **Settings → New cards** at who writes the cards and whether it is connected. Manual editing is always available. |
| `./vocab setup offline` fails | Turn on Docker Model Runner with `docker desktop enable model-runner` and run it again. |
| Pictures are missing or use an earlier model | Check picture generation in Settings and `models/image/server.log` locally. The launcher reuses a responding server on port 7860. To select freshly installed weights, stop and restart the launcher. |
| Audio is unavailable | Use the daily launcher or the Kokoro Compose override. Check the local voice files and audio setting. |
| Cannot connect to Anki | Open Anki with AnkiConnect enabled, verify the intended profile and mappings. See [connection troubleshooting](docs/architecture.md#host-connection-gate). |
| Anki sends slowly or stops | Keep its window visible. 100 cards take about 15 seconds in a small collection and longer in a large one. Review confirmed, unsent and uncertain items in the delivery log. Follow [recovery](docs/anki.md#reconciliation-after-restart-or-retry) before any resend. |
| Cards wait for Claude or Codex | Run `./vocab` again. It says what is connected. If one is not signed in, run `claude` or `codex` once in a terminal, then `./vocab` again. |
| Port 8787 is busy | Stop the daily/trial or manually started Compose instance using its matching stop command. |

## Data, tests and architecture

The app runs Python 3.13, Flask/Jinja, Waitress and SQLite in one Docker service, on ARM64 or x86-64. Vocabulary, drafts, export receipts and registered media live in the named Docker volume `vocab_registry`. Models live in `models/` and Docker Model Runner. Anki owns studying and scheduling. Never remove the registry volume during an update.

[Backup, restore and media cleanup](docs/data.md#operator-workflow) explains how to preserve the volume and preview unused cached assets before any removal.

The automated Python test service has no network and uses disposable storage. For actual generation, use `./vocab try`. Live Anki checks use a separate synthetic profile and volume following [verification](docs/verification.md).

### Checks before a push

GitHub Actions runs [these checks](.github/workflows/ci.yml) on every push and pull request. They use no AI, Anki, models or keys. To run them yourself:

```sh
docker compose --env-file /dev/null run --rm --build test        # Python tests
docker run --rm -v "$PWD:/app:ro" -w /app ghcr.io/astral-sh/ruff:0.17.8 check --no-cache src tests
node tests/test_editor_browser.js                                # needs Node.js
uv run --locked pytest tests/test_launcher.py                    # ./vocab itself, needs uv
```

GitHub also checks the Compose files and starts the app once. Picture quality, voices, real Claude or Codex answers and real Anki exports are tested by hand, so far only on macOS.

## Further reading

- [Roadmap and current status](docs/roadmap.md)
- [Product behavior](docs/product.md), [identity rules](docs/identity.md) and [Anki delivery](docs/anki.md)
- [Architecture](docs/architecture.md), [storage and recovery](docs/data.md) and [providers](docs/enrichment.md)
- [Acceptance tests](docs/verification.md), [validation evidence](docs/validation.md) and [design decisions](docs/decisions.md)
- [Engineering guide](AGENTS.md)

## License

The code is under the [MIT License](LICENSE). Models, the picture engine and dependencies are downloaded separately and have their own licenses. Some speech packages, such as phonemizer, Piper and eSpeak NG, are under the GPL. Check their terms before you share a built Docker image.
