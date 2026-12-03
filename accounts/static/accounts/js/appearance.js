/* Klosa appearance preferences. Load this in <head> of base.html so every page honours them before it paints.
   Stored in this phone's browser only (localStorage). Settings > Appearance reads and writes it. */
(() => {
  const KEY = "klosa_appearance";
  const root = document.documentElement;

  const read = () => { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } };
  const apply = (p) => {
    root.classList.toggle("klosa-calm", !!p.calm);
    root.setAttribute("data-theme", p.theme === "light" ? "light" : "dark");
  };

  // "Reduce motion": one rule that quiets every animation and transition on every page.
  if (!document.getElementById("klosa-appearance-css")) {
    const css = document.createElement("style");
    css.id = "klosa-appearance-css";
    css.textContent =
      "html.klosa-calm *,html.klosa-calm *::before,html.klosa-calm *::after{" +
      "animation-duration:.001ms!important;animation-delay:0s!important;animation-iteration-count:1!important;" +
      "transition-duration:.001ms!important;transition-delay:0s!important;scroll-behavior:auto!important}";
    (document.head || root).appendChild(css);
  }

  window.KlosaAppearance = {
    get: read,
    set(patch) {
      const next = Object.assign(read(), patch);
      try { localStorage.setItem(KEY, JSON.stringify(next)); } catch (e) {}
      apply(next);
      return next;
    },
    reset() { try { localStorage.removeItem(KEY); } catch (e) {} apply({}); },
  };
  apply(read());
})();
