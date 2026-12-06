const button = document.querySelector("#search-open");
const mac = navigator.platform.startsWith("Mac");
button.querySelector("kbd").textContent = mac ? "⌘ K" : "Ctrl K";
button.setAttribute("aria-keyshortcuts", mac ? "Meta+K" : "Control+K");

window.addEventListener("keydown", (event) => {
  // An old copy of app.js can handle the key first.
  if (
    !event.defaultPrevented &&
    (event.metaKey || event.ctrlKey) &&
    (event.key.toLowerCase() === "k" || (!event.altKey && !event.shiftKey && event.code === "KeyK"))
  ) {
    event.preventDefault();
    button.click();
  }
});
