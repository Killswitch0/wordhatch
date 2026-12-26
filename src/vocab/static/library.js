// The Library: results follow the search box and filters, and a preview opens over the list.
const filters = document.getElementById("library-filters");
const query = document.getElementById("q");
const preview = document.getElementById("preview");
const cardFace = document.getElementById("face");
const chosen = new Map(JSON.parse(sessionStorage.getItem("chosen-words") || "[]"));
const results = () => document.getElementById("results");
const rows = () => [...results().querySelectorAll(".word-row")];
const here = () => location.pathname + location.search;
let request = null;
let typing = null;
let sound = null;

function play(address) {
  sound?.pause();
  sound = new Audio(address);
  return sound.play().catch(() => toast("This recording can't be played."));
}

function showSelection() {
  for (const row of rows()) {
    const ticked = chosen.has(row.dataset.term);
    if (ticked) chosen.set(row.dataset.term, {open: row.dataset.open === "yes", former: row.dataset.former === "yes"});
    row.classList.toggle("ticked", ticked);
    row.querySelector("input").checked = ticked;
  }
  const words = [...chosen.values()];
  const open = words.filter((word) => word.open).length;
  const former = words.filter((word) => word.former).length;
  sessionStorage.setItem("chosen-words", JSON.stringify([...chosen]));
  document.getElementById("selection").hidden = !words.length;
  document.getElementById("selected-count").textContent = `${words.length} selected`;
  document.getElementById("select-page").hidden = rows().every((row) => chosen.has(row.dataset.term));
  const again = document.getElementById("add-again");
  again.hidden = !former;
  again.textContent = `Add ${former} deleted word${former === 1 ? "" : "s"} again`;
  document.getElementById("retry").hidden = !open;
  const send = document.getElementById("export-words");
  if (send) {
    send.hidden = !open;
    send.textContent = `Add ${open} card${open === 1 ? "" : "s"} to Anki`;
  }
}

function settled() {
  sessionStorage.setItem("library", here());
  showSelection();
}

// Replace the list. Only the newest request counts, so fast typing never shows an older answer.
async function load(address, remember = address) {
  request?.abort();
  const mine = request = new AbortController();
  results().classList.add("loading");
  try {
    const response = await fetch(address, {signal: mine.signal, cache: "no-store"});
    if (!response.ok) throw new Error("Unavailable");
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (mine !== request) return false;
    const focused = document.activeElement?.closest?.(".word-row")?.id;
    results().replaceWith(page.getElementById("results"));
    for (const [name, count] of Object.entries(JSON.parse(results().dataset.counts))) {
      filters.querySelector(`[data-count="${name}"]`).textContent = count;
    }
    const checked = document.querySelector("[data-checked]");
    if (checked) checked.replaceWith(page.querySelector("[data-checked]"));
    history.replaceState(null, "", remember);
    if (focused) document.getElementById(focused)?.querySelector("a").focus();
    settled();
    return true;
  } catch (error) {
    if (error.name !== "AbortError") {
      results().classList.remove("loading");
      results().querySelector("[role='status']").textContent = "The app is not answering. Try again in a moment.";
    }
    return false;
  }
}

// Sort, page size and view are remembered by the app, so they are sent once and stay out of the address.
function search(look) {
  const wanted = new URLSearchParams();
  for (const [name, value] of new FormData(filters)) {
    if (value.trim() && !["sort", "size", "view"].includes(name) && !(name === "state" && value === "all")) wanted.set(name, value.trim());
  }
  const address = (values) => filters.getAttribute("action") + (values.size ? "?" + values : "");
  const remember = address(wanted);
  if (look) wanted.set(look.name, look.value);
  return load(address(wanted), remember);
}

query.addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(() => { typing = null; search(); }, 120);
});
filters.addEventListener("change", (event) => {
  if (event.target === query) return;
  search(["sort", "size", "view"].includes(event.target.name) ? event.target : null);
});
filters.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearTimeout(typing);
  if (typing) await search();
  typing = null;
  if (rows()[0]) openWord(rows()[0].dataset.term);
});

document.addEventListener("click", (event) => {
  const player = event.target.closest?.("[data-play]");
  if (player) {
    play(player.dataset.play);
    return;
  }
  const row = event.target.closest?.(".word-row");
  if (!row || event.target.matches("input") || event.metaKey || event.ctrlKey || event.shiftKey) return;
  event.preventDefault();
  openWord(row.dataset.term);
});
document.addEventListener("change", (event) => {
  const row = event.target.closest?.(".word-row");
  if (!row) return;
  if (event.target.checked) chosen.set(row.dataset.term, {}); else chosen.delete(row.dataset.term);
  showSelection();
});

document.addEventListener("keydown", (event) => {
  if (event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return;
  if (preview.open) {
    previewKey(event);
    return;
  }
  if (event.target === query) {
    if (event.key === "ArrowDown" && rows()[0]) {
      event.preventDefault();
      rows()[0].querySelector("a").focus();
    }
    return;
  }
  if (event.target.matches("input:not([type='checkbox'], [type='radio']), select, textarea")) return;
  if (event.key === "/") {
    event.preventDefault();
    query.focus();
    query.select();
    return;
  }
  const row = event.target.closest(".word-row");
  if (!row) return;
  const list = rows();
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const next = list[list.indexOf(row) + (event.key === "ArrowDown" ? 1 : -1)];
    if (next) next.querySelector("a").focus(); else if (event.key === "ArrowUp") query.focus();
  } else if (event.key === " " && event.target.matches("a")) {
    event.preventDefault();
    row.querySelector("input").click();
  } else if (event.key.toLowerCase() === "p") {
    const button = row.querySelector("[data-play]");
    if (button) play(button.dataset.play);
  }
});

// Actions for the ticked words. The selection stays while searching, so words can be collected one by one.
document.getElementById("select-page").addEventListener("click", () => {
  for (const row of rows()) chosen.set(row.dataset.term, {});
  showSelection();
});
document.getElementById("select-none").addEventListener("click", () => { chosen.clear(); showSelection(); });
document.getElementById("selection").addEventListener("submit", (event) => {
  event.target.querySelectorAll("[name='term']").forEach((input) => input.remove());
  for (const term of chosen.keys()) event.target.append(Object.assign(document.createElement("input"), {type: "hidden", name: "term", value: term}));
});
async function batch(address, wanted, done) {
  const terms = [...chosen].filter(([, word]) => wanted(word)).map(([term]) => term);
  try {
    const result = await post(address, {term: terms});
    toast(done(result) + (result.problem ? " " + result.problem : ""));
    await load(here());
  } catch (error) {
    toast(error.message);
  }
}
document.getElementById("add-again").addEventListener("click", () => batch("/library/add-again", (word) => word.former,
  ({added}) => `${added} card${added === 1 ? " is" : "s are"} back and can be added to Anki.`));
document.getElementById("retry").addEventListener("click", () => batch("/library/retry", (word) => word.open,
  ({started}) => `Looking for missing parts of ${started} card${started === 1 ? "" : "s"}.`));

document.getElementById("check-anki")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.target.querySelector("button");
  const before = event.target.querySelector("[data-checked]").dataset.checked;
  button.disabled = true;
  try {
    await post("/prepare-again", {});
    for (let tries = 0; tries < 20; tries += 1) {
      event.target.querySelector("[data-checked]").textContent = "Checking Anki…";
      await new Promise((done) => setTimeout(done, 1000));
      if (!preview.open) await load(here());
      const now = event.target.querySelector("[data-checked]").dataset.checked;
      if (now && now !== before) break;
    }
  } catch (error) {
    toast(error.message);
  }
  button.disabled = false;
});

// The preview. Open cards can be changed here. Changes are saved when a field is left.
const word = () => document.getElementById("word");
const fields = () => [...word().querySelectorAll("input:not([data-picture]), textarea:not([data-picture])")];
const pictureFields = () => [...word().querySelectorAll("[data-picture]")];
const changed = () => fields().filter((field) => field.value.trim() !== field.defaultValue.trim());
let shownWord = null;
let faceSide = "back";
let saving = null;
let expecting = 0;
let earlier = {};
let writingNew = null;

function say(message, error = false) {
  const note = document.getElementById("word-note");
  note.textContent = message || "";
  note.classList.toggle("error", error);
}

function showFace() {
  const {card, revision, look} = word().dataset;
  cardFace.hidden = !card;
  document.getElementById("no-face").hidden = Boolean(card);
  const wanted = card ? `/cards/${card}/face/${faceSide}?v=${revision}${look ? `&new=${look}` : ""}` : "";
  if (wanted && cardFace.getAttribute("src") !== wanted) cardFace.src = wanted;
}

async function showWord(term) {
  const response = await fetch(`/library/${term}`, {cache: "no-store"});
  if (!response.ok) throw new Error("This word could not be opened.");
  const next = new DOMParser().parseFromString(await response.text(), "text/html").getElementById("word");
  if (shownWord !== term) return;
  // Never replace text the learner is changing.
  if (word().dataset.term === term && (changed().length || [...fields(), ...pictureFields()].includes(document.activeElement)
    || pictureFields().some((field) => field.value !== field.defaultValue))) return;
  word().replaceWith(next);
  for (const [part, old] of Object.entries(earlier)) {
    const field = fields().find((item) => item.name === part);
    if (!field || field.value === old) continue;
    delete earlier[part];
    if (old) toast(part === "answer" ? "New meaning." : "New example.", "Undo", async () => {
      if (shownWord !== term) return;
      field.isConnected || await showWord(term);
      fields().find((item) => item.name === part).value = old;
      await save();
      showFace();
    });
  }
  const list = rows();
  const place = list.findIndex((row) => row.dataset.term === term);
  document.getElementById("preview-place").textContent = place < 0 ? "" : `${place + 1} of ${list.length} on this page`;
  showFace();
}

async function openWord(term) {
  shownWord = term;
  earlier = {};
  expecting = 0;
  say("");
  try {
    await showWord(term);
    if (!preview.open) {
      preview.showModal();
      document.activeElement?.blur();
    }
  } catch (error) {
    toast(error.message);
  }
}

async function saveOnce(retry) {
  const box = word();
  const dirty = changed();
  if (!dirty.length) return true;
  const sent = Object.fromEntries(fields().map((field) => [field.name, field.value.trim()]));
  const body = new FormData();
  for (const [name, value] of Object.entries({...sent, csrf: results().dataset.csrf, revision: box.dataset.revision})) body.set(name, value);
  let response, result;
  try {
    response = await fetch(`/cards/${box.dataset.card}`, {method: "POST", body, headers: {Accept: "application/json"}, keepalive: true});
    result = await response.json();
  } catch {
    say("Not saved yet. Your text is still here.", true);
    return false;
  }
  if (response.ok) {
    for (const field of fields()) field.defaultValue = sent[field.name];
    box.dataset.revision = result.revision;
    say(result.moved ? "Saved as another word." : "Saved.");
    if (result.moved) {
      preview.close();
      toast(`Saved as ${sent.term}.`);
    } else expecting = Date.now() + 4000; // New audio or a new picture may follow.
    return true;
  }
  if (!result.saved || String(result.revision) === box.dataset.revision) {
    say(result.error || "Could not save.", true);
    return false;
  }
  // The app changed this card in the background. Take its text only where the learner did not type.
  const clash = dirty.some((field) => result.saved[field.name].trim() !== field.defaultValue.trim() && !result.automatic.includes(field.name));
  for (const field of fields()) {
    if (!dirty.includes(field)) field.value = result.saved[field.name];
    field.defaultValue = result.saved[field.name];
  }
  box.dataset.revision = result.revision;
  if (!clash && retry) return saveOnce(false);
  say("This card was also changed in another tab. Your text is still here. Edit it again to keep yours.", true);
  return false;
}

async function save() {
  while (saving) await saving;
  saving = saveOnce(true).finally(() => { saving = null; });
  return saving;
}

async function step(offset) {
  if (!(await save())) return;
  const list = rows();
  const next = list[list.findIndex((row) => row.dataset.term === shownWord) + offset];
  if (next) {
    openWord(next.dataset.term);
    return;
  }
  const page = results().querySelector(offset > 0 ? "[rel='next']" : "[rel='prev']");
  if (page && await load(page.getAttribute("href"))) openWord(rows().at(offset > 0 ? 0 : -1).dataset.term);
}

function flip(next) {
  faceSide = next || (faceSide === "back" ? "front" : "back");
  preview.querySelectorAll("[data-side]").forEach((tab) => tab.setAttribute("aria-pressed", String(tab.dataset.side === faceSide)));
  showFace();
}

async function playCard() {
  for (const button of cardFace.contentDocument.querySelectorAll("[data-play]")) {
    await play(button.dataset.play);
    await new Promise((done) => { sound.onended = done; sound.onpause = done; sound.onerror = done; });
    if (!preview.open) return;
  }
}

function previewKey(event) {
  if (event.target.matches("input, textarea")) {
    if (event.key === "Enter" && event.target.matches("input")) event.target.blur();
    return;
  }
  if (event.key === "ArrowLeft" || event.key === "ArrowRight") step(event.key === "ArrowLeft" ? -1 : 1);
  else if (event.key === " " && !event.target.matches("button, a")) { event.preventDefault(); flip(); }
  else if (event.key.toLowerCase() === "p") playCard();
}

// Pictures. A new one waits beside the old one until the learner chooses.
async function picture(action, data = {}) {
  const term = shownWord;
  const box = word();
  try {
    const {revision} = await post(`/cards/${box.dataset.card}/picture${action}`,
      {revision: box.dataset.revision, version: box.dataset.version, ...data});
    box.dataset.revision = revision;
    for (const field of pictureFields()) field.defaultValue = field.value;
    document.activeElement?.blur();
    expecting = Date.now() + 8000;
    say("");
    await showWord(term);
  } catch (error) {
    say(error.message, true);
  }
}

// The learner's own text for the new version. It stays beside the card until they accept it.
async function saveNewText() {
  const changes = [...word().querySelectorAll("[data-new-text]")].filter((field) => field.value !== field.defaultValue);
  if (!changes.length) return true;
  const box = word();
  try {
    const {version} = await post(`/cards/${box.dataset.card}/picture/text`,
      Object.fromEntries(changes.map((field) => [field.dataset.newText, field.value])));
    for (const field of changes) field.defaultValue = field.value;
    box.dataset.version = version;
    box.dataset.busy = "yes";
    say("");
    return true;
  } catch (error) {
    say(error.message, true);
    return false;
  }
}

preview.addEventListener("change", async (event) => {
  if (event.target.dataset.newText) {
    writingNew = saveNewText();
    await writingNew;
    return;
  }
  if (event.target.id === "word-prompt") {
    if (await save()) await picture("", {prompt: event.target.value});
  } else if (!event.target.matches("[data-picture]") && await save()) showFace();
});
preview.addEventListener("click", async (event) => {
  const button = event.target.closest("button, a");
  if (!button) return;
  const {card} = word().dataset;
  if (button.dataset.side) flip(button.dataset.side);
  else if (button.dataset.step) step(Number(button.dataset.step));
  else if (button.id === "close-preview") { if (await save()) preview.close(); }
  else if (button.matches("a") && changed().length) {
    event.preventDefault();
    if (await save()) location.assign(button.href);
  } else if ("note" in button.dataset) {
    event.preventDefault();
    await writingNew;
    if (await saveNewText()) location.assign(button.href);
  } else if (button.dataset.trialAction) {
    await writingNew;
    if (button.dataset.trialAction !== "drop" && !(await saveNewText())) return;
    if (await save()) await picture(`/${button.dataset.trialAction}`, {problem: document.getElementById("word-problem")?.value || ""});
  } else if (button.matches("[data-again], [data-remove], [data-restore], [data-add-again]")) {
    if (!(await save())) return;
    const term = shownWord;
    try {
      if (button.dataset.again) {
        const field = fields().find((item) => item.name === button.dataset.again);
        if (field) earlier[field.name] = field.value;
        await post(`/cards/${card}/again`, {part: button.dataset.again});
        say("Working on it. You can go on.");
        expecting = Date.now() + 8000;
      } else if ("remove" in button.dataset) {
        const {revision} = await post(`/cards/${card}/remove`, {revision: word().dataset.revision});
        toast("Card removed.", "Undo", async () => {
          await post(`/cards/${card}/restore`, {revision});
          if (preview.open) await showWord(term); else await load(here());
        });
      } else if ("restore" in button.dataset) {
        await post(`/cards/${card}/restore`, {revision: word().dataset.revision});
      } else {
        await post("/library/add-again", {term});
        say("Back in your cards. Tick it in the list to add it to Anki.");
      }
      await showWord(term);
    } catch (error) {
      say(error.message, true);
    }
  }
});
preview.addEventListener("cancel", async (event) => {
  if (!changed().length) return;
  event.preventDefault(); // Escape saves first.
  if (await save()) preview.close();
});
preview.addEventListener("close", async () => {
  sound?.pause();
  const term = shownWord;
  shownWord = null;
  await load(here());
  document.getElementById("term-" + term)?.querySelector("a").focus();
});
cardFace.addEventListener("load", () => {
  cardFace.contentDocument.addEventListener("click", (event) => {
    const button = event.target.closest("[data-play]");
    if (button) play(button.dataset.play);
  });
});

// Follow background work, in the preview or in the list.
async function follow() {
  try {
    if (!document.hidden && preview.open && (word().dataset.busy === "yes" || Date.now() < expecting)) {
      const wasBusy = word().dataset.busy === "yes";
      await showWord(shownWord);
      if (wasBusy && word().dataset.busy === "no") say("");
    } else if (!document.hidden && !preview.open && !typing && results().dataset.busy === "yes") await load(here());
  } catch {
    // The app may be restarting. Keep trying.
  }
  setTimeout(follow, 1500);
}

settled();
follow();
if (location.hash.startsWith("#term-")) document.getElementById(location.hash.slice(1))?.querySelector("a").focus();
else if (!query.value) query.focus();
