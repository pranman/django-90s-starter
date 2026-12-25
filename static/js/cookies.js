(() => {
  "use strict";
  const dialog = document.getElementById("cookie-dialog");
  const settings = document.querySelector("[data-cookie-settings]");
  if (!dialog || !settings || typeof dialog.showModal !== "function") return;

  const form = dialog.querySelector("form");
  let opener;
  dialog.hidden = false;

  function open(trigger) {
    if (dialog.open) return;
    opener = trigger;
    form.reset();
    dialog.showModal();
    dialog.scrollTop = 0;
  }

  for (const link of document.querySelectorAll("a[href]")) {
    if (link.href !== settings.href) continue;
    link.setAttribute("aria-haspopup", "dialog");
    link.setAttribute("aria-controls", dialog.id);
    link.addEventListener("click", event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      open(link);
    });
  }
  dialog.querySelector(".cookie-close").addEventListener("click", () => dialog.close());
  // Native Escape and the title-bar close button both discard unsaved changes.
  dialog.addEventListener("close", () => {
    form.reset();
    opener?.focus({ preventScroll: true });
  });
  if (dialog.hasAttribute("data-cookie-auto")) {
    open(document.activeElement === document.body ? document.getElementById("main") : document.activeElement);
  }
})();
