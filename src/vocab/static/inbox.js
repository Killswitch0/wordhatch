// Shared by the first page and the Library.
async function post(url, data) {
  const body = new FormData();
  body.set("csrf", document.querySelector("[data-csrf]").dataset.csrf);
  for (const [name, value] of Object.entries(data)) for (const item of [value].flat()) body.append(name, item);
  const response = await fetch(url, {method: "POST", body, headers: {Accept: "application/json"}});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Could not save.");
  return result;
}
let toastTimer;
function toast(message, label, action) {
  const place = document.getElementById("toast");
  place.replaceChildren(message);
  if (label) {
    const button = document.createElement("button");
    button.className = "link";
    button.textContent = label;
    button.addEventListener("click", async () => { place.hidden = true; await action(); });
    place.append(button);
  }
  // An open dialog covers the rest of the page.
  (document.querySelector("dialog[open]") || document.querySelector("main")).append(place);
  place.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { place.hidden = true; }, 8000);
}
document.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || !(event.metaKey || event.ctrlKey)) return;
  const target = event.target;
  if (!(target instanceof HTMLTextAreaElement)) return;
  const form = target.form;
  if (!form) return;
  const approve = form.querySelector("#save-card");
  if (target.id === "text" || approve) {
    event.preventDefault();
    form.requestSubmit(approve || undefined);
  }
});
// Chrome presses the first enabled submit button when Enter is hit on a checkbox.
document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.matches(
      "#draft-selection input[type='checkbox'], #delivery-selection input[type='checkbox'], #cards input[type='checkbox']")) event.preventDefault();
});
// Primary row links keep normal Tab/Enter behavior and add list-local shortcuts.
for (const list of document.querySelectorAll("[data-keyboard-list]")) {
  const rows = [...list.querySelectorAll("[data-keyboard-row]")];
  list.addEventListener("keydown", (event) => {
    const index = rows.indexOf(event.target);
    if (index < 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const next = Math.max(0, Math.min(rows.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)));
      rows[next].focus();
    } else if (event.key === " ") {
      const checkbox = rows[index].closest(".entry")?.querySelector("input[name='selected']");
      if (checkbox) {
        event.preventDefault();
        checkbox.click();
      }
    }
  });
  const returned = rows.find((row) => "#" + row.id === window.location.hash);
  if (returned) returned.focus();
}
// Go back to the Library with the same search, filters and page.
const libraryLink = document.querySelector("[data-library]");
if (libraryLink) libraryLink.href = (sessionStorage.getItem("library") || libraryLink.pathname) + libraryLink.hash;
const cardPage = document.querySelector("[data-came-from]");
if (cardPage) {
  const key = "came from " + location.pathname;
  const earlier = document.referrer ? new URL(document.referrer).pathname : "";
  if (earlier === "/registry" || earlier.startsWith("/terms/")) sessionStorage.setItem(key, sessionStorage.getItem("library") || "/registry");
  else if (earlier !== location.pathname) sessionStorage.removeItem(key);
  const back = sessionStorage.getItem(key);
  if (back) {
    const link = document.querySelector("[data-return-to-list]");
    link.href = back + "#term-" + cardPage.dataset.cameFrom;
    link.textContent = "← Library";
    document.getElementById("draft-editor").append(Object.assign(document.createElement("input"),
      {type: "hidden", name: "back", value: back + "#term-" + cardPage.dataset.cameFrom}));
  }
}
const returnToList = document.querySelector("[data-return-to-list]");
if (returnToList) {
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.defaultPrevented || event.isComposing ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
        event.target.matches("input, textarea, select, [contenteditable='true']")) return;
    event.preventDefault();
    returnToList.click();
  });
}
document.getElementById("select-visible")?.addEventListener("click", () => {
  const boxes = [...document.querySelectorAll("#draft-selection input[name='selected']")];
  const checked = boxes.every((box) => box.checked);
  for (const box of boxes) box.checked = !checked;
});
// Copy a complete request for ChatGPT or Claude. Safari allows it only if the clipboard gets a promise right away.
document.addEventListener("click", async (event) => {
  const button = event.target.closest?.("[data-ask-ai]");
  if (!button) return;
  const note = document.getElementById("ai-note");
  const say = (...parts) => { note.replaceChildren(...parts); note.hidden = false; };
  const request = fetch("/ask-ai", {method: "POST", body: new FormData(button.form), headers: {Accept: "application/json"}})
    .then(async (response) => {
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      return result;
    });
  let copied = true;
  try {
    const text = request.then((result) => new Blob([result.text], {type: "text/plain"}));
    await navigator.clipboard.write([new ClipboardItem({"text/plain": text})]);
  } catch {
    copied = false;
  }
  try {
    const {text, count} = await request;
    if (copied) {
      say(`Copied for ${count} word${count === 1 ? "" : "s"}. Paste it into ChatGPT or Claude, then paste its whole answer here in the app.`);
      // On the first page the answer replaces the words. They are inside the request now.
      if (button.id === "ask-words") document.getElementById("text").select();
    } else {
      const area = Object.assign(document.createElement("textarea"), {value: text, readOnly: true, rows: 5});
      say("The browser did not allow copying. Copy this text yourself:", area);
      area.select();
    }
  } catch (error) {
    say(error.message || "That did not work. Reload the page and try again.");
  }
});
document.getElementById("tick-cards")?.addEventListener("click", () => {
  const boxes = [...document.querySelectorAll("#ask-form input[name='card']")];
  const checked = boxes.every((box) => box.checked);
  for (const box of boxes) box.checked = !checked;
});
const captureForm = document.getElementById("capture-form");
if (captureForm) {
  let captureSubmitting = false;
  captureForm.addEventListener("submit", () => { captureSubmitting = true; });
  window.addEventListener("beforeunload", (event) => {
    if (!captureSubmitting && (captureForm.elements.text.value.trim() || captureForm.elements.file.files.length)) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
}
for (const select of document.querySelectorAll("select[name='note_type_id']")) {
  const form = select.form;
  const list = form.querySelector("#target-fields");
  if (!list) continue;
  function updateFieldChoices(changed) {
    const option = select.selectedOptions[0];
    const fields = JSON.parse(option?.dataset.fields || "[]");
    list.replaceChildren(...fields.map((field) => {
      const item = document.createElement("option");
      item.value = field;
      return item;
    }));
    if (changed && option?.dataset.vocabularyField) {
      form.elements.map_term.value = option.dataset.vocabularyField;
      for (const name of ["map_answer", "map_example"]) {
        if (!fields.includes(form.elements[name].value) || form.elements[name].value === form.elements.map_term.value) {
          form.elements[name].value = "";
        }
      }
    }
  }
  updateFieldChoices(false);
  select.addEventListener("change", () => updateFieldChoices(true));
}
const editor = document.getElementById("draft-editor");
if (editor?.querySelector("#save-card")) {
  const status = document.getElementById("edit-status");
  const revision = editor.elements.revision;
  let changes = 0;
  let saved = 0;
  let timer;
  let pending = null;
  let submitting = false;
  let targetIncomplete = false;
  editor.addEventListener("input", () => {
    changes += 1;
    status.textContent = "Unsaved changes";
  });
  async function saveOnce() {
    const generation = changes;
    const body = new FormData(editor);
    body.set("action", "autosave");
    status.textContent = "Saving…";
    try {
        const response = await fetch(editor.getAttribute("action"), {method: "POST", body, headers: {Accept: "application/json"}});
        const result = await response.json();
        if (!response.ok) {
          status.textContent = result.error || "Could not save changes.";
          if (result.saved) status.textContent += " Saved answer: " + result.saved.answer;
          return false;
        }
        revision.value = result.revision;
        saved = generation;
        document.getElementById("preview-term").textContent = body.get("term");
        document.getElementById("preview-answer").textContent = body.get("answer") || "Awaiting answer";
        document.getElementById("preview-example").textContent = body.get("example");
        document.querySelectorAll(".suggestion-form input[name='revision']").forEach((input) => {
          input.value = result.revision;
        });
        targetIncomplete = result.status?.startsWith("Target not complete") || false;
        status.textContent = changes === saved ?
          (targetIncomplete ? result.status : "Saved · revision " + result.revision) : "Unsaved changes";
        return true;
      } catch {
        status.textContent = "Save unavailable. Your edits are still here.";
        return false;
      }
  }
  async function flush() {
    clearTimeout(timer);
    if (!pending) {
      pending = (async () => {
        while (changes !== saved) {
          if (!(await saveOnce())) return false;
        }
        return true;
      })().finally(() => { pending = null; });
    }
    return pending;
  }
  editor.addEventListener("focusout", () => {
    clearTimeout(timer);
    if (!submitting && changes !== saved) timer = setTimeout(flush, 250);
  });
  editor.addEventListener("submit", async (event) => {
    if (submitting) return;
    clearTimeout(timer);
    if (!pending && !(event.submitter?.value === "reject" && changes !== saved)) {
      submitting = true;
      return;
    }
    event.preventDefault();
    if (pending) await pending;
    if (event.submitter?.value === "reject" && changes !== saved && !(await flush())) return;
    submitting = true;
    editor.requestSubmit(event.submitter || undefined);
  });
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.matches(".suggestion-form")) return;
    if (changes === saved && !pending) return;
    event.preventDefault();
    if (await flush()) form.requestSubmit(event.submitter || undefined);
  });
  document.addEventListener("click", async (event) => {
    const link = event.target.closest("a[href]");
    if (!link || (changes === saved && !targetIncomplete) || event.metaKey || event.ctrlKey) return;
    event.preventDefault();
    const ok = await flush();
    if ((ok && !targetIncomplete) || window.confirm("Some edits or target selections remain unsaved. Leave this page?")) {
      submitting = true;
      window.location.assign(link.href);
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (!submitting && (changes !== saved || targetIncomplete)) event.preventDefault();
  });
}
const deliveryProgress = document.getElementById("delivery-progress");
if (deliveryProgress?.dataset.active === "yes") {
  async function pollDelivery() {
    try {
      const response = await fetch("/exports/status", { cache: "no-store" });
      if (!response.ok) throw new Error("Unavailable");
      const state = await response.json();
      deliveryProgress.textContent = state.error ||
        `${state.confirmed} confirmed · ${state.ready} ready · ${state.sending} sending · ${state.blocked} blocked · ${state.uncertain} uncertain · ${state.cancelled} cancelled · ${state.rejected} rejected · ${state.total} selected`;
      if (state.active) setTimeout(pollDelivery, 900);
      else deliveryProgress.textContent += " · Finished. Refresh to review outcomes.";
    } catch {
      deliveryProgress.textContent = "Progress unavailable. Refresh to inspect durable outcomes.";
    }
  }
  setTimeout(pollDelivery, 900);
}
const audioProgress = document.getElementById("audio-progress");
if (audioProgress?.dataset.active === "yes") {
  async function pollAudio() {
    try {
      const response = await fetch("/audio/status", {cache: "no-store"});
      if (!response.ok) throw new Error("Unavailable");
      const state = await response.json();
      audioProgress.textContent = state.completed + " of " + state.total + " recordings done.";
      const failure = state.error || [...(state.results || [])].reverse().find(([, message]) => message !== "Audio ready")?.[1];
      if (failure) audioProgress.textContent += " " + failure;
      if (state.active) setTimeout(pollAudio, 900);
      else {
        if (state.not_tried) audioProgress.textContent += " " + state.not_tried + " not tried.";
        audioProgress.textContent += " Refresh to review audio.";
      }
    } catch {
      audioProgress.textContent = "Audio progress unavailable. Refresh to review completed work.";
    }
  }
  setTimeout(pollAudio, 900);
}
const captureProgress = document.getElementById("capture-progress");
if (captureProgress && ["saved", "processing"].includes(captureProgress.dataset.state)) {
  async function pollCapture() {
    try {
      const response = await fetch("/batches/" + captureProgress.dataset.batch + "/status", {cache: "no-store"});
      if (!response.ok) throw new Error("Unavailable");
      const state = await response.json();
      captureProgress.textContent = state.state + " · " + state.processed + " positions processed";
      if (["saved", "processing"].includes(state.state)) setTimeout(pollCapture, 700);
      else captureProgress.textContent += " · Refresh inbox to review";
    } catch {
      captureProgress.textContent = "Saved. Processing status unavailable.";
    }
  }
  setTimeout(pollCapture, 700);
}
const modelProgress = document.getElementById("model-progress");
if (modelProgress?.dataset.active === "yes") {
  async function pollModel() {
    try {
      const response = await fetch("/suggestions/status", {cache: "no-store"});
      if (!response.ok) throw new Error("Unavailable");
      const state = await response.json();
      modelProgress.textContent = state.message || "Local suggestion unavailable";
      if (state.active) setTimeout(pollModel, 900);
      else modelProgress.textContent += " · Refresh to review.";
    } catch {
      modelProgress.textContent = "Suggestion status unavailable. Refresh to review.";
    }
  }
  setTimeout(pollModel, 900);
}
const imageProgress = document.getElementById("image-progress");
if (imageProgress?.dataset.active === "yes") {
  async function pollImage() {
    try {
      const response = await fetch("/images/status", {cache: "no-store"});
      if (!response.ok) throw new Error("Unavailable");
      const state = await response.json();
      imageProgress.textContent = state.message || "Image generation unavailable";
      if (state.active) setTimeout(pollImage, 900);
      else imageProgress.textContent += " · Refresh to review.";
    } catch {
      imageProgress.textContent = "Image progress unavailable. Refresh to review completed work.";
    }
  }
  setTimeout(pollImage, 900);
}
