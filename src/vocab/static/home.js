// The home page: cards save themselves and the board follows background work.
const FIELDS = ["term", "ipa", "answer", "example"];
const unticked = new Set(JSON.parse(sessionStorage.getItem("unticked") || "[]"));
const board = () => document.getElementById("board");
const inputs = (card) => Object.fromEntries(FIELDS.map((name) => [name, card.querySelector(`[name="${name}"]`)]));
const values = (card) => Object.fromEntries(FIELDS.map((name) => [name, inputs(card)[name].value.trim()]));
const same = (first, second) => FIELDS.every((name) => first[name] === second[name]);
const grow = (area) => { area.style.height = "auto"; area.style.height = area.scrollHeight + 2 + "px"; };
const isDirty = (card) => !same(values(card), card.base);
let refreshing = null;
let refreshAgain = false;

function prepareCard(card) {
  card.base = values(card);
  card.querySelectorAll("textarea").forEach(grow);
  const box = card.querySelector("[name='selected']");
  if (unticked.has(card.dataset.id)) box.checked = false;
}

function countSelected() {
  const button = document.getElementById("send-button");
  if (!button) return;
  const boxes = [...document.querySelectorAll("[name='selected']:enabled")];
  const every = boxes.every((box) => box.checked);
  // With nothing unticked, the button also covers finished cards that do not fit on this page.
  const count = every ? Math.max(Number(button.dataset.all), boxes.length) : boxes.filter((box) => box.checked).length;
  button.value = every ? "ready" : "";
  button.textContent = every && count > 1 ? `Export all ${count} ready cards` : `Add ${count} card${count === 1 ? "" : "s"} to Anki`;
  button.disabled = !count || button.dataset.blocked === "yes";
}

function patchCard(card, fresh) {
  const incoming = Object.fromEntries(FIELDS.map((name) => [name, inputs(fresh)[name].defaultValue.trim()]));
  if (!card.saving) {
    for (const name of FIELDS) {
      const input = inputs(card)[name];
      // Never replace text the learner is changing.
      if (input.value.trim() === card.base[name] && incoming[name] !== card.base[name]) {
        input.value = incoming[name];
        card.base[name] = incoming[name];
        if (input.tagName === "TEXTAREA") grow(input);
        offerUndo(card, name);
      }
    }
    if (same(card.base, incoming)) card.dataset.revision = fresh.dataset.revision;
  }
  const picture = card.querySelector(".thumb");
  for (const part of fresh.querySelectorAll("[data-part]")) {
    const old = card.querySelector(`[data-part="${part.dataset.part}"]`);
    if (old.outerHTML !== part.outerHTML) old.replaceWith(part);
  }
  // A picture that arrives can narrow the text, which then needs more lines.
  if (card.querySelector(".thumb") !== picture) card.querySelectorAll("textarea").forEach(grow);
  const box = card.querySelector("[name='selected']");
  box.checked = !box.disabled && !unticked.has(card.dataset.id);
}

async function refresh() {
  if (refreshing) {
    refreshAgain = true;
    return refreshing;
  }
  refreshing = (async () => {
    try {
      const response = await fetch("/board", {cache: "no-store"});
      if (!response.ok) throw new Error("Unavailable");
      const next = new DOMParser().parseFromString(await response.text(), "text/html").getElementById("board");
      const current = board();
      for (const region of next.querySelectorAll("[data-region]")) {
        const old = current.querySelector(`[data-region="${region.dataset.region}"]`);
        if (old.innerHTML !== region.innerHTML || old.hidden !== region.hidden) old.replaceWith(region);
      }
      const list = current.querySelector("#cards");
      const freshCards = [...next.querySelectorAll(".card")];
      const keep = new Set(freshCards.map((card) => card.id));
      for (const card of list.querySelectorAll(".card")) if (!keep.has(card.id) && !isDirty(card)) card.remove();
      let previous = null;
      for (const fresh of freshCards) {
        let card = document.getElementById(fresh.id);
        if (card) patchCard(card, fresh);
        else {
          card = fresh;
          if (previous) previous.after(card); else list.prepend(card);
          prepareCard(card);
        }
        previous = card;
      }
      current.dataset.busy = next.dataset.busy;
      countSelected();
      showReview();
    } catch {
      board().dataset.busy = "yes"; // The app may be restarting. Keep trying.
    }
  })().finally(() => { refreshing = null; });
  await refreshing;
  if (refreshAgain) {
    refreshAgain = false;
    return refresh();
  }
}

function follow() {
  setTimeout(async () => {
    if (board().dataset.busy === "yes" && !document.hidden) await refresh();
    follow();
  }, 900);
}

// Notice a profile change in Anki soon after it happens. One question at a time.
let profile = null;
let asking = false;
async function checkProfile() {
  if (asking || document.hidden) return;
  asking = true;
  try {
    const now = JSON.stringify(await post("/anki/profile", {}));
    if (now !== profile) await refresh();
    profile = now;
  } catch {
    // The app may be restarting. The next check follows soon.
  } finally {
    asking = false;
  }
}

function showError(card, message) {
  const place = card.querySelector("[data-error]");
  place.textContent = message || "";
  place.hidden = !message;
}

async function saveOnce(card, retry) {
  const sent = values(card);
  const body = new FormData(card.querySelector("form"));
  body.set("revision", card.dataset.revision);
  let response, result;
  try {
    response = await fetch(card.querySelector("form").getAttribute("action"),
      {method: "POST", body, headers: {Accept: "application/json"}, keepalive: true});
    result = await response.json();
  } catch {
    showError(card, "Not saved yet. Your text is still here.");
    return false;
  }
  if (response.ok) {
    card.base = sent;
    card.dataset.revision = result.revision;
    showError(card);
    return true;
  }
  if (!result.saved || result.revision === Number(card.dataset.revision)) {
    showError(card, result.error || "Could not save.");
    return false;
  }
  // Something else changed this card. Take its text only where the learner did not type.
  let conflict = null;
  for (const name of FIELDS) {
    const input = inputs(card)[name];
    if (input.value.trim() === card.base[name]) input.value = result.saved[name];
    else if (result.saved[name].trim() !== card.base[name] && !result.automatic.includes(name)) conflict = result.saved[name];
  }
  card.base = Object.fromEntries(FIELDS.map((name) => [name, result.saved[name].trim()]));
  card.dataset.revision = result.revision;
  if (conflict !== null) {
    showError(card, `This card was also changed in another tab: “${conflict}”. Your text is still here. Edit it again to keep yours.`);
    return false;
  }
  return retry ? saveOnce(card, false) : false;
}

async function save(card) {
  while (card.saving) await card.saving;
  if (!isDirty(card)) return true;
  card.saving = saveOnce(card, true).finally(() => { card.saving = null; });
  const saved = await card.saving;
  if (saved) refresh();
  return saved;
}

async function removeCard(card, button) {
  const word = values(card).term;
  while (card.saving) await card.saving;
  try {
    const {revision} = await post(button.dataset.remove, {revision: card.dataset.revision});
    card.base = values(card);
    card.remove();
    toast(`Removed ${word}.`, "Undo", async () => {
      await post(button.dataset.restore, {revision});
      await refresh();
    });
    await refresh();
  } catch (error) {
    showError(card, error.message);
  }
}

function nextGap(card) {
  const cards = [...document.querySelectorAll("#cards .card")];
  const later = cards.slice(cards.indexOf(card) + 1).find((item) => !values(item).answer);
  return later ? inputs(later).answer : document.getElementById("send-button");
}

if (board()) {
  document.querySelectorAll("#cards .card").forEach(prepareCard);
  countSelected();
  follow();
  if (document.querySelector(".connection, [data-region='connection'] .notice")) {
    checkProfile();
    setInterval(checkProfile, 10000);
    window.addEventListener("focus", checkProfile);
  }
  const root = board();
  root.addEventListener("change", async (event) => {
    const card = event.target.closest(".card");
    if (event.target.name === "selected") {
      if (event.target.checked) unticked.delete(card.dataset.id); else unticked.add(card.dataset.id);
      sessionStorage.setItem("unticked", JSON.stringify([...unticked]));
      countSelected();
    } else if (card) await save(card);
  });
  root.addEventListener("input", (event) => { if (event.target.matches(".card textarea")) grow(event.target); });
  root.addEventListener("keydown", (event) => {
    const card = event.target.closest(".card");
    if (!card || event.key !== "Enter" || event.isComposing) return;
    if (event.metaKey || event.ctrlKey) {
      event.preventDefault();
      nextGap(card)?.focus();
    } else if (event.target.name === "term") {
      event.preventDefault();
      inputs(card).answer.focus();
    }
  });
  root.addEventListener("click", (event) => {
    const play = event.target.closest("[data-play]");
    if (play) new Audio(play.dataset.play).play().catch(() => {});
    const review = event.target.closest("[data-review]");
    if (review) openReview(review.closest(".card"));
    const remove = event.target.closest("[data-remove]");
    if (remove) removeCard(remove.closest(".card"), remove);
  });
  root.addEventListener("submit", async (event) => {
    const form = event.target;
    if (form.closest(".card")) event.preventDefault();
    if (form.matches(".decision") && !event.submitter?.formAction.endsWith("/library/add-again")) {
      event.preventDefault();
      const buttons = form.querySelectorAll("button");
      buttons.forEach((button) => { button.disabled = true; });
      try {
        await post("/decide", {occurrence: form.elements.occurrence.value, action: event.submitter.value});
        await refresh();
      } catch (error) {
        form.querySelector("p").append(" " + error.message);
        buttons.forEach((button) => { button.disabled = false; });
      }
    }
    if (form.id === "send-form") {
      event.preventDefault();
      const button = document.getElementById("send-button");
      button.disabled = true;
      const saved = await Promise.all([...document.querySelectorAll("#cards .card")].map(save));
      await refresh();
      if (saved.every(Boolean)) {
        const now = form.isConnected ? form : document.getElementById("send-form");
        const chosen = document.getElementById("send-button");
        for (const [name, value] of [["scope", chosen.value], ["without", [...unticked].join(",")]]) {
          now.append(Object.assign(document.createElement("input"), {type: "hidden", name, value}));
        }
        HTMLFormElement.prototype.submit.call(now);
      }
      else countSelected();
    }
  });
  document.getElementById("capture-form").addEventListener("submit", () => {
    document.querySelectorAll("#cards .card").forEach((card) => { if (isDirty(card)) save(card); });
  });
  window.addEventListener("resize", () => root.querySelectorAll(".card textarea").forEach(grow));
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) document.querySelectorAll("#cards .card").forEach((card) => { if (isDirty(card)) save(card); });
  });
}

// Review: the real card on one side, its parts on the other. Edits go through the card on the page.
const dialog = document.getElementById("review");
const face = document.getElementById("face");
const again = new Map();
let reviewed = null;
let side = "back";
let shown = "";
let player = null;
let describing = null;
let writingNew = null;

// Save the picture description. The app draws a changed one by itself.
async function describe(card) {
  const text = document.getElementById("review-prompt").value.trim();
  if (text === card.querySelector("[data-part='picture']").dataset.prompt.trim()) return;
  if (!(await save(card))) return;
  const {revision} = await post(`/cards/${card.dataset.id}/picture`, {revision: card.dataset.revision, prompt: text});
  card.dataset.revision = revision;
  if (text) card.querySelector("[data-part='picture']").dataset.prompt = text;
  board().dataset.busy = "yes";
}

function offerUndo(card, name) {
  const key = `${card.dataset.id}:${name}`;
  if (!again.has(key)) return;
  const old = again.get(key);
  again.delete(key);
  if (!old) return;
  toast(name === "answer" ? "New meaning." : "New example.", "Undo", async () => {
    inputs(card)[name].value = old;
    await save(card);
    showReview();
  });
}

function showReview() {
  if (!dialog?.open) return;
  const card = document.getElementById(reviewed);
  if (!card) {
    step(0);
    return;
  }
  const cards = [...document.querySelectorAll("#cards .card")];
  document.getElementById("review-place").textContent = `Card ${cards.indexOf(card) + 1} of ${cards.length}`;
  for (const input of dialog.querySelectorAll("[data-field]")) {
    const value = inputs(card)[input.dataset.field].value;
    if (input !== document.activeElement && input.value !== value) input.value = value;
  }
  const picture = card.querySelector("[data-part='picture']");
  const prompt = document.getElementById("review-prompt");
  if (prompt !== document.activeElement && !describing && prompt.value !== picture.dataset.prompt) {
    prompt.value = picture.dataset.prompt;
  }
  document.getElementById("review-prompt-source").textContent = !picture.dataset.prompt ? "" :
    {external: "from external AI", manual: "written by you"}[picture.dataset.promptSource] || "written by the local AI";
  showTrial(picture);
  const note = card.querySelector("[data-part='note']");
  const error = card.querySelector("[data-error]");
  document.getElementById("review-note").textContent = error.hidden ? note.textContent.trim() : error.textContent;
  // A new version is accepted or refused first.
  document.getElementById("approve-card").disabled = Boolean(note.dataset.stage || picture.dataset.new) || !values(card).answer;
  document.getElementById("approve-card").textContent = note.dataset.approved === "yes" ? "Next" : "Approve and next";
  document.getElementById("record-again").hidden = note.dataset.record !== "yes" || Boolean(note.dataset.stage);
  document.getElementById("no-picture").hidden = !card.querySelector(".thumb");
  document.getElementById("review-details").href = `/drafts/${card.dataset.id}`;
  const wanted = `/cards/${card.dataset.id}/face/${side}?v=${card.dataset.revision}${picture.dataset.new ? `&new=${picture.dataset.look}` : ""}`;
  if (wanted !== shown) {
    shown = wanted;
    face.src = wanted;
  }
}

// A new version waits beside the card until the learner accepts it: picture, text and recordings together.
function showTrial(picture) {
  const {trial, new: digest, note, changed} = picture.dataset;
  const old = picture.querySelector(".thumb");
  document.getElementById("trial").hidden = !trial;
  document.getElementById("review-text").hidden = Boolean(digest);
  if (!trial) return;
  document.getElementById("trial-note").textContent = note;
  document.getElementById("trial-pictures").hidden = !digest;
  document.getElementById("trial-text").hidden = !digest;
  document.getElementById("trial-old").parentElement.hidden = !old;
  if (old) document.getElementById("trial-old").src = old.src;
  if (digest) document.getElementById("trial-new").src = `/media/${digest}`;
  for (const name of ["answer", "example"]) {
    const field = document.getElementById(`trial-${name}`);
    // Never replace text the learner is changing.
    if (field !== document.activeElement && !writingNew) field.value = picture.dataset[name];
    document.getElementById(`trial-${name}-state`).textContent = changed.split(" ").includes(name) ? "changed" : "unchanged";
    const play = document.getElementById(`trial-${name}-play`);
    const sound = picture.dataset[`${name}Audio`];
    play.hidden = !sound;
    play.dataset.sound = sound ? `/media/${sound}` : "";
  }
  dialog.querySelector("[data-trial-action='use']").hidden = !digest || trial === "recording";
  dialog.querySelector("[data-trial-action='drop']").textContent = digest ? "Keep the old card" : trial === "failed" ? "OK" : "Cancel";
}

// The learner's own text for the new version. The card itself stays as it is.
async function saveNewText(card) {
  const picture = card.querySelector("[data-part='picture']");
  if (!picture.dataset.new) return;
  const changes = Object.fromEntries(["answer", "example"].map((name) => [name, document.getElementById(`trial-${name}`).value.trim()])
    .filter(([name, value]) => value !== picture.dataset[name].trim()));
  if (!Object.keys(changes).length) return;
  const {version} = await post(`/cards/${card.dataset.id}/picture/text`, changes);
  Object.assign(picture.dataset, changes, {version});
  board().dataset.busy = "yes";
}

function openReview(card) {
  const problem = document.getElementById("review-problem");
  if (problem && reviewed !== card.id) problem.value = "";
  reviewed = card.id;
  shown = "";
  if (!dialog.open) dialog.showModal();
  document.activeElement?.blur();
  showReview();
}

function step(offset) {
  const cards = [...document.querySelectorAll("#cards .card")];
  if (!cards.length) {
    dialog.close();
    return;
  }
  const index = cards.findIndex((card) => card.id === reviewed);
  openReview(cards[Math.max(0, Math.min(cards.length - 1, index + offset))]);
}

function flip(next) {
  side = next || (side === "back" ? "front" : "back");
  dialog.querySelectorAll("[data-side]").forEach((tab) => tab.setAttribute("aria-pressed", String(tab.dataset.side === side)));
  showReview();
}

async function playAll() {
  for (const button of face.contentDocument.querySelectorAll("[data-play]")) {
    player?.pause();
    player = new Audio(button.dataset.play);
    await player.play();
    await new Promise((done) => { player.onended = done; player.onpause = done; });
  }
}

async function approveAndNext() {
  const card = document.getElementById(reviewed);
  const button = document.getElementById("approve-card");
  if (document.activeElement?.id === "review-prompt") document.activeElement.blur(); // Saves it on this card.
  await describing;
  if (button.disabled || !(await save(card))) return;
  try {
    if (card.querySelector("[data-part='note']").dataset.approved !== "yes") {
      await post(`/cards/${card.dataset.id}/approve`, {revision: card.dataset.revision});
      unticked.delete(card.dataset.id);
    }
  } catch (error) {
    showError(card, error.message);
    await refresh();
    return;
  }
  const cards = [...document.querySelectorAll("#cards .card")];
  const waiting = [...cards.slice(cards.indexOf(card) + 1), ...cards]
    .find((item) => item !== card && item.querySelector("[data-part='note']").dataset.approved !== "yes");
  if (waiting) openReview(waiting); else dialog.close();
  await refresh();
}

async function sendPicture(file) {
  const card = document.getElementById(reviewed);
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, 768 / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  const picture = await new Promise((done) => canvas.toBlob(done, "image/png"));
  await post(`/drafts/${card.dataset.id}/image`, {action: "attach", revision: card.dataset.revision, image: picture});
}

if (dialog) {
  const attempt = async (action) => {
    const card = document.getElementById(reviewed);
    try {
      await describing;
      await writingNew;
      if (await save(card)) await action(card);
      showError(card);
    } catch (error) {
      showError(card, error.message || "That did not work.");
    }
    await refresh();
  };
  dialog.addEventListener("input", (event) => {
    const field = event.target.dataset.field;
    if (field) inputs(document.getElementById(reviewed))[field].value = event.target.value;
  });
  dialog.addEventListener("change", async (event) => {
    if (event.target.id === "picture-file" && event.target.files[0]) {
      const file = event.target.files[0];
      event.target.value = "";
      await attempt(() => sendPicture(file));
    } else if (event.target.id === "review-prompt") {
      const card = document.getElementById(reviewed);
      describing = describe(card).then(() => showError(card), (error) => showError(card, error.message));
      await describing;
      describing = null;
      await refresh();
    } else if (event.target.dataset.newText) {
      const card = document.getElementById(reviewed);
      let failed = "";
      writingNew = saveNewText(card).catch((error) => { failed = error.message; });
      await writingNew;
      writingNew = null;
      showError(card, failed);
      if (failed) document.getElementById("review-note").textContent = failed; else await refresh();
    } else if (event.target.dataset.field) {
      const card = document.getElementById(reviewed);
      card.querySelectorAll("textarea").forEach(grow);
      await save(card);
      showReview();
    }
  });
  dialog.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.dataset.sound) {
      player?.pause();
      player = new Audio(button.dataset.sound);
      player.play().catch(() => {});
    } else if (button.dataset.side) flip(button.dataset.side);
    else if (button.dataset.step) step(Number(button.dataset.step));
    else if (button.id === "approve-card") approveAndNext();
    else if (button.id === "own-picture") document.getElementById("picture-file").click();
    else if (button.id === "no-picture") {
      attempt((card) => post(`/drafts/${card.dataset.id}/image`, {action: "remove", revision: card.dataset.revision}));
    } else if (button.dataset.trialAction) {
      attempt(async (card) => {
        const problem = document.getElementById("review-problem");
        const {version} = card.querySelector("[data-part='picture']").dataset;
        const {revision} = await post(`/cards/${card.dataset.id}/picture/${button.dataset.trialAction}`,
          {revision: card.dataset.revision, version: version || "", problem: problem?.value || ""});
        card.dataset.revision = revision;
        if (problem) problem.value = "";
        board().dataset.busy = "yes";
      });
    } else if (button.dataset.again) {
      attempt(async (card) => {
        const part = button.dataset.again;
        if (part === "answer" || part === "example") again.set(`${card.dataset.id}:${part}`, values(card)[part]);
        await post(`/cards/${card.dataset.id}/again`, {part});
        board().dataset.busy = "yes";
      });
    }
  });
  document.addEventListener("keydown", (event) => {
    if (!dialog.open) return;
    if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      const accept = dialog.querySelector("[data-trial-action='use']");
      if (accept.closest("[hidden]") || accept.hidden) approveAndNext();
      else { document.activeElement?.blur(); accept.click(); }
      return;
    }
    if (event.key === "Enter" && event.target.tagName === "INPUT") event.preventDefault();
    if (event.target.matches("input, textarea")) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") step(event.key === "ArrowLeft" ? -1 : 1);
    else if (event.key === " " && !event.target.matches("button")) { event.preventDefault(); flip(); }
    else if (event.key.toLowerCase() === "p") playAll();
  });
  dialog.addEventListener("close", () => { player?.pause(); shown = ""; });
  face.addEventListener("load", () => {
    face.contentDocument.addEventListener("click", (event) => {
      const button = event.target.closest("[data-play]");
      if (!button) return;
      player?.pause();
      player = new Audio(button.dataset.play);
      player.play().catch(() => {});
    });
  });
}

// Offer to split one pasted line. The learner sees the result before saving.
const text = document.getElementById("text");
const split = document.getElementById("split-text");
if (text && split) {
  const parts = () => {
    const line = text.value.trim();
    if (!line || line.includes("\n")) return [];
    const mark = ["\t", ";", ","].find((item) => line.split(item).length > 2);
    return mark ? line.split(mark).map((item) => item.trim()).filter(Boolean) : [];
  };
  const ask = document.getElementById("ask-words");
  text.addEventListener("input", () => {
    const answer = /\{\s*["“”]\w+["“”]\s*:/.test(text.value);
    ask.hidden = answer || !text.value.trim();
    if (answer) {
      const note = document.getElementById("ai-note");
      note.textContent = "This is an answer from an AI chat. Press Add words to import it.";
      note.hidden = false;
    }
    const count = answer ? 0 : parts().length;
    split.hidden = !count;
    split.textContent = `Split into ${count} words`;
  });
  split.addEventListener("click", () => {
    text.value = parts().join("\n");
    split.hidden = true;
    text.focus();
  });
}

// Recognize common files, so the format rarely needs a manual choice.
document.getElementById("file")?.addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const form = event.target.form;
  const first = (await file.slice(0, 4096).text()).split(/\r?\n/)[0];
  const extension = file.name.split(".").pop().toLowerCase();
  if (extension === "json") return;
  form.elements.mode.value = first.startsWith("#") && /separator|html|columns/i.test(first) ? "anki" :
    extension === "csv" ? "csv" : extension === "tsv" ? "tsv" : "lines";
  if (!["csv", "tsv"].includes(extension)) return;
  const names = first.split(extension === "csv" ? "," : "\t").map((name) => name.trim().replace(/^"|"$/g, "").toLowerCase());
  const word = names.findIndex((name) => ["term", "word", "expression", "vocabulary", "front"].includes(name));
  if (word < 0) return;
  form.elements.header.checked = true;
  form.elements.column_term.value = word + 1;
  const sentence = names.findIndex((name) => ["sentence", "example", "context"].includes(name));
  if (sentence >= 0) form.elements.column_sentence.value = sentence + 1;
});
