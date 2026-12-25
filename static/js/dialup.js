(() => {
  "use strict";
  const root = document.getElementById("dialup");
  if (!root) return;
  const mode = root.querySelector("[data-mode]");
  const colours = root.querySelectorAll("[data-colour]");

  function theme(value, persist = true) {
    if (!mode && !colours.length) return;
    document.documentElement.dataset.theme = value;
    mode?.setAttribute("aria-pressed", String(value === "night"));
    for (const button of colours) {
      button.setAttribute("aria-pressed", String(button.dataset.colour === value));
    }
    if (persist) {
      try { sessionStorage.setItem("dialup.theme", value); } catch { /* optional */ }
    }
  }
  theme(document.documentElement.dataset.theme || "day", false);
  if (mode) {
    mode.hidden = false;
    mode.addEventListener("click", () => theme(document.documentElement.dataset.theme === "night" ? "day" : "night"));
  }
  colours.forEach(button => button.addEventListener("click", () => theme(button.dataset.colour)));

  const play = root.querySelector("[data-play]");
  if (play) {
    const name = play.querySelector("input");
    const result = play.querySelector("[data-result]");
    const greeting = root.querySelector("[data-name]");
    function update(reset = false) {
      if (!name) return;
      const value = reset ? "maker" : name.value.trim() || "maker";
      name.value = value;
      if (greeting) greeting.textContent = value;
      if (result) result.textContent = reset ? "Local preview only" : "Hello, " + value + "!";
    }
    play.querySelector("[data-apply]")?.addEventListener("click", () => update());
    play.querySelector("[data-reset]")?.addEventListener("click", () => { theme("day"); update(true); });
    name?.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing) update();
    });
    play.hidden = false;
  }

  const switches = root.querySelector("[data-switches]");
  if (switches) {
    const choices = switches.querySelectorAll("[data-show]");
    const apps = [...root.querySelectorAll("[data-collection]")];
    // Keep all content readable if the template omits a tab or its panel.
    const targets = new Set(Array.from(choices, choice => choice.dataset.show));
    if (!apps.length || targets.size !== apps.length || apps.some(app => !targets.has(app.id))) return;
    function show(id) {
      choices.forEach(choice => choice.setAttribute("aria-pressed", String(choice.dataset.show === id)));
      apps.forEach(app => { app.hidden = app.id !== id; });
    }
    choices.forEach(choice => choice.addEventListener("click", () => show(choice.dataset.show)));
    apps.forEach(app => {
      const picks = [...app.querySelectorAll("[data-pick]")];
      if (picks.some(pick => !pick.querySelector("[data-next]"))) return;
      picks.forEach((pick, index) => {
        pick.hidden = index !== 0;
        const button = pick.querySelector("[data-next]");
        button.hidden = picks.length < 2;
        button.addEventListener("click", () => {
          const next = picks[(index + 1) % picks.length];
          pick.hidden = true;
          next.hidden = false;
          next.querySelector("[data-next]").focus({ preventScroll: true });
        });
      });
      app.setAttribute("aria-live", "polite");
    });
    show(choices[0].dataset.show);
    switches.hidden = false;
  }
})();
