// Follow the profile that is open in Anki, so the counts belong to it.
const list = () => document.getElementById("decks");
let profile = null;
async function show() {
  const response = await fetch("/decks");
  if (!response.ok) return;
  const page = new DOMParser().parseFromString(await response.text(), "text/html");
  if (page.getElementById("decks").outerHTML !== list().outerHTML) list().replaceWith(page.getElementById("decks"));
}
async function follow() {
  if (!document.hidden) {
    try {
      const now = JSON.stringify(await post("/anki/profile", {}));
      if (now !== profile || list().dataset.busy === "yes") await show();
      profile = now;
    } catch {
      // The app may be restarting. The next look follows soon.
    }
  }
  setTimeout(follow, list().dataset.busy === "yes" ? 1000 : 5000);
}
follow();
