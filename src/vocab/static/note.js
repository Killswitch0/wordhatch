// Listen before updating the note, and send the change once.
let sound = null;
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-play]");
  if (!button) return;
  sound?.pause();
  sound = new Audio(button.dataset.play);
  sound.play().catch(() => {});
});
if (document.querySelector("[data-wait]")) setTimeout(() => location.replace(location.pathname), 1500);
document.getElementById("note-form")?.addEventListener("submit", (event) => {
  event.target.querySelector("button").disabled = true;
});
