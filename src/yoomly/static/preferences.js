// Apply the saved appearance before the first stylesheet paints.
(() => {
  "use strict";
  const root = document.documentElement;
  const systemDark = window.matchMedia("(prefers-color-scheme: dark)");

  function load(key, values) {
    try {
      const saved = localStorage.getItem("yoomly." + key);
      if (values.includes(saved)) return saved;
    } catch { /* Storage is optional. */ }
    return values[0];
  }

  function save(key, value) {
    try {
      localStorage.setItem("yoomly." + key, value);
    } catch { /* The current tab still has the selected setting. */ }
  }

  let theme = load("theme", ["system", "light", "dark"]);
  function applyTheme() {
    root.dataset.appearance = theme;
    root.dataset.scheme = theme === "system" ? (systemDark.matches ? "dark" : "light") : theme;
    for (const button of document.querySelectorAll("[data-theme]")) {
      button.setAttribute("aria-pressed", String(button.dataset.theme === theme));
    }
  }
  applyTheme();
  systemDark.addEventListener("change", applyTheme);

  const language = load("language", ["ar", "en"]);
  root.lang = language;
  root.dir = language === "ar" ? "rtl" : "ltr";

  document.addEventListener("DOMContentLoaded", () => {
    const editor = document.getElementById("editor");
    const appearance = document.getElementById("appearance");
    const languageButton = document.getElementById("language");
    const translations = Array.from(document.querySelectorAll("[data-en], [data-label]"), (el) => {
      const isLabel = el.hasAttribute("data-label");
      const arabic = isLabel ? el.getAttribute("aria-label") : el.textContent;
      return (english) => {
        if (isLabel) el.setAttribute("aria-label", english ? el.dataset.label : arabic);
        else el.textContent = english ? el.dataset.en : arabic;
      };
    });

    function setLanguage(lang) {
      const english = lang === "en";
      root.lang = lang;
      root.dir = english ? "ltr" : "rtl";
      document.title = english ? "Yoom.ly — Write Arabic" : "يُملي — اكتب بالعربية";
      languageButton.lang = english ? "ar" : "en";
      editor.placeholder = english ? "Start typing in Latin letters…\u200e" : "ابدأ الكتابة بحروف لاتينية…";
      for (const translate of translations) translate(english);
      document.dispatchEvent(new Event("languagechange"));
    }
    setLanguage(language);
    applyTheme();
    languageButton.addEventListener("click", () => {
      setLanguage(root.lang === "en" ? "ar" : "en");
      save("language", root.lang);
    });

    function closeMenu() {
      appearance.open = false;
      appearance.querySelector("summary").focus();
    }
    for (const button of appearance.querySelectorAll("[data-theme]")) {
      button.addEventListener("click", () => {
        theme = button.dataset.theme;
        applyTheme();
        save("theme", theme);
        closeMenu();
      });
    }
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && appearance.open) closeMenu();
    });
    for (const type of ["pointerdown", "focusin"]) {
      document.addEventListener(type, (event) => {
        if (!appearance.contains(event.target)) appearance.open = false;
      });
    }

    for (const button of document.querySelectorAll("[data-open]")) {
      button.addEventListener("click", () => document.getElementById(button.dataset.open).showModal());
    }
    for (const button of document.querySelectorAll("[data-close]")) {
      button.addEventListener("click", () => button.closest("dialog").close());
    }
    for (const dialog of document.querySelectorAll("dialog")) {
      dialog.addEventListener("click", (event) => {
        if (event.target !== dialog) return;
        const box = dialog.getBoundingClientRect();
        if (event.clientX < box.left || event.clientX > box.right
            || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
      });
    }

    for (const example of document.querySelectorAll("[data-example]")) {
      example.addEventListener("click", () => {
        if (editor.value) return;
        const token = example.dataset.example;
        editor.focus();
        editor.setRangeText(token, 0, 0, "end");
        editor.dispatchEvent(new InputEvent("input", { bubbles: true, data: token, inputType: "insertText" }));
      });
    }
  });
})();
