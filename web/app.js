// A price check takes several seconds: say so, and stop a second tap.
const form = document.querySelector("form[data-busy]");
if (form) {
  const button = form.querySelector("button");
  const label = button.textContent;
  form.addEventListener("submit", () => {
    button.disabled = true;
    button.textContent = form.dataset.busy;
  });
  // Coming back with the Back button can show the page as it was left.
  addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    button.disabled = false;
    button.textContent = label;
  });
}
