// Browser form semantics modeled without a browser or external Node packages.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../src/vocab/static/inbox.js"), "utf8");
const address = "/drafts/1";

function fixture() {
  const handlers = {};
  const documentHandlers = {};
  const nodes = {};
  const requests = [];
  const submissions = [];
  let timer;
  let dispatching = false;
  let lastSubmit;
  let resolvePending;
  const approve = {value: "approve"};

  class HTMLFormElement {}
  class HTMLTextAreaElement {}
  const editor = Object.assign(new HTMLFormElement(), {
    action: {toString: () => "[object RadioNodeList]"},
    elements: {revision: {value: 1}},
    getAttribute: name => name === "action" ? address : null,
    querySelector: selector => selector === "#save-card" ? approve : null,
    matches: () => false,
    addEventListener: (name, callback) => { handlers[name] = callback; },
    requestSubmit: button => {
      // Reentrant submission is ignored by the browser.
      if (!dispatching) lastSubmit = submit(button?.value || "save");
    },
  });
  const document = {
    addEventListener(name, callback) {
      (documentHandlers[name] ||= []).push(callback);
    },
    querySelectorAll: () => [],
    querySelector: () => null,
    getElementById(id) {
      if (id === "draft-editor") return editor;
      if (["edit-status", "preview-term", "preview-answer", "preview-example"].includes(id)) {
        return nodes[id] ||= {textContent: ""};
      }
      return null;
    },
  };
  class FormData {
    constructor() {
      this.values = {term: "fixture", answer: "synthetic answer", example: "", revision: editor.elements.revision.value};
    }
    get(name) { return this.values[name]; }
    set(name, value) { this.values[name] = value; }
  }
  function submit(action) {
    dispatching = true;
    let cancelled = false;
    try {
      const result = handlers.submit({
        submitter: {value: action}, target: editor,
        preventDefault() { cancelled = true; },
      });
      if (!cancelled) submissions.push(action);
      return result;
    } finally {
      dispatching = false;
    }
  }
  vm.runInNewContext(script, {
    document, HTMLFormElement, HTMLTextAreaElement, FormData,
    window: {addEventListener() {}},
    clearTimeout() { timer = undefined; },
    setTimeout(callback) { timer = callback; },
    fetch: async (url, {body}) => {
      requests.push({url, body});
      if (url !== address) throw new Error("Wrong form URL");
      if (resolvePending === false) {
        await new Promise(resolve => { resolvePending = resolve; });
      }
      return {ok: true, json: async () => ({revision: body.get("revision") + 1, status: "Saved"})};
    },
  });
  return {
    documentHandlers, editor, nodes, requests, submissions, submit,
    edit() { handlers.input(); },
    blur() { handlers.focusout(); return timer(); },
    holdSave() { resolvePending = false; },
    releaseSave() { resolvePending(); },
    async keyboardApprove() {
      const target = Object.assign(new HTMLTextAreaElement(), {id: "answer", form: editor, matches: () => false});
      for (const handler of documentHandlers.keydown) {
        handler({key: "Enter", metaKey: true, target, preventDefault() {}});
      }
      await lastSubmit;
    },
  };
}

test("autosave uses the action attribute when buttons shadow form.action", async () => {
  const page = fixture();
  page.edit();
  assert.equal(await page.blur(), true);
  assert.equal(page.requests[0].url, address);
  assert.equal(page.editor.elements.revision.value, 2);
  assert.equal(page.nodes["edit-status"].textContent, "Saved · revision 2");
});

for (const action of ["save", "approve", "approve-next"]) {
  test("first " + action + " click submits without a reentrant request", async () => {
    const page = fixture();
    page.edit();
    await page.submit(action);
    assert.deepEqual(page.submissions, [action]);
  });
}

test("Cmd+Enter submits approval on the first press", async () => {
  const page = fixture();
  await page.keyboardApprove();
  assert.deepEqual(page.submissions, ["approve"]);
});

test("approval waits for an in-flight autosave", async () => {
  const page = fixture();
  page.holdSave();
  page.edit();
  const save = page.blur();
  const approval = page.submit("approve");
  assert.deepEqual(page.submissions, []);
  page.releaseSave();
  await Promise.all([save, approval]);
  assert.deepEqual(page.submissions, ["approve"]);
  assert.equal(page.editor.elements.revision.value, 2);
});

test("reject first saves unsaved text", async () => {
  const page = fixture();
  page.edit();
  await page.submit("reject");
  assert.deepEqual(page.submissions, ["reject"]);
  assert.equal(page.editor.elements.revision.value, 2);
});

test("Enter on a selection checkbox cannot approve or send cards", () => {
  const page = fixture();
  const press = (key, matches) => {
    let prevented = false;
    const target = {matches: selector => matches && /#draft-selection/.test(selector) && /#delivery-selection/.test(selector)};
    for (const handler of page.documentHandlers.keydown) {
      handler({key, target, preventDefault: () => { prevented = true; }});
    }
    return prevented;
  };
  assert.equal(press("Enter", true), true);
  assert.equal(press(" ", true), false);
  assert.equal(press("Enter", false), false);
});
