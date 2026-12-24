// Keep the button saying exactly what it will do.
const form = document.getElementById("confirm-send");
const button = document.getElementById("confirm-button");
const label = () => {
  const cards = button.dataset.cards;
  const existing = form.elements.destination.value === "existing";
  const deck = form.elements.deck_id.selectedOptions[0];
  document.getElementById("new-deck").hidden = existing;
  document.getElementById("existing-deck").hidden = !existing;
  button.textContent = !existing ? `Create “${form.elements.deck_name.value.trim()}” and add ${cards}` :
    deck?.value ? `Add ${cards} to existing deck “${deck.dataset.name}”` : `Add ${cards}`;
  button.disabled = existing ? !deck?.value || !form.elements.confirm_existing.checked : !form.elements.deck_name.value.trim();
};
form.addEventListener("input", (event) => {
  // A tick belongs to one deck. Another deck needs its own.
  if (event.target.name === "deck_id") form.elements.confirm_existing.checked = false;
  label();
});
form.addEventListener("submit", () => {
  button.disabled = true;
  sessionStorage.removeItem("chosen-words"); // The words ticked in the Library are on their way.
});
window.addEventListener("pageshow", label);
