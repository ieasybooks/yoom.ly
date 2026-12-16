(function () {
  "use strict";

  const TOKEN_CHARACTER = /[A-Za-z0-9'’‘ʼ]/;
  const CURLY_APOSTROPHES = /[’‘ʼ]/g;
  const EXISTING_SEPARATOR = /^[\s.,!?;:،؛؟…'"’‘ʼ()[\]{}<>/\\|\-]/u;
  const SOURCES = new Set(["retrieved", "generated", "numeric"]);
  const DEBOUNCE_MS = 100;
  const MENU_HOLD_MS = 500;
  const REQUEST_TIMEOUT_MS = 8_000;
  const MAX_WORD_AGE_MS = 30_000;
  const CACHE_LIMIT = 800;
  const PHASES = Object.freeze({
    DISABLED: "disabled",
    IDLE: "idle",
    COMPOSING: "composing",
    DEBOUNCING: "debouncing",
    LOADING: "loading",
    OPEN: "open",
    LITERAL: "literal",
    ERROR: "error",
  });

  function tokenAtSelection(value, selectionStart, selectionEnd) {
    if (typeof value !== "string") throw new TypeError("value must be a string");
    if (!Number.isInteger(selectionStart) || !Number.isInteger(selectionEnd)) {
      throw new TypeError("selection bounds must be integers");
    }
    if (
      selectionStart < 0
      || selectionEnd < selectionStart
      || selectionEnd > value.length
      || selectionStart !== selectionEnd
    ) {
      return null;
    }

    let start = selectionStart;
    let end = selectionEnd;
    while (start > 0 && TOKEN_CHARACTER.test(value[start - 1])) start -= 1;
    while (end < value.length && TOKEN_CHARACTER.test(value[end])) end += 1;
    if (start === end) return null;

    const raw = value.slice(start, end);
    return Object.freeze({
      raw,
      normalized: raw.replace(CURLY_APOSTROPHES, "'").toLowerCase(),
      start,
      end,
    });
  }

  function sameTokenRange(left, right) {
    return Boolean(
      left
      && right
      && left.raw === right.raw
      && left.normalized === right.normalized
      && left.start === right.start
      && left.end === right.end
    );
  }

  function replaceToken(value, context, word, trailing = "") {
    if (typeof value !== "string" || typeof word !== "string") {
      throw new TypeError("value and word must be strings");
    }
    if (!context || value.slice(context.start, context.end) !== context.raw) {
      throw new RangeError("token context no longer matches the value");
    }

    const after = value.slice(context.end);
    const suffix = trailing && after && EXISTING_SEPARATOR.test(after)
      ? ""
      : trailing;
    const replacement = word + suffix;
    return Object.freeze({
      value: value.slice(0, context.start) + replacement + after,
      replacement,
      caret: context.start + replacement.length,
    });
  }

  function nextSelection(position, direction, count) {
    if (
      !Number.isInteger(position)
      || !Number.isInteger(direction)
      || !Number.isInteger(count)
      || count < 1
      || position < 0
      || position >= count
      || ![-1, 1].includes(direction)
    ) {
      throw new RangeError("invalid selection movement");
    }
    return (position + direction + count) % count;
  }

  function visibleLength(candidateCount, visibleCount, expanded) {
    if (
      !Number.isInteger(candidateCount)
      || !Number.isInteger(visibleCount)
      || candidateCount < 0
      || visibleCount < 0
      || visibleCount > candidateCount
    ) {
      throw new RangeError("invalid visible candidate boundary");
    }
    return expanded ? candidateCount : visibleCount;
  }

  function parseSuggestionResponse(payload, expectedQuery) {
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      throw new TypeError("suggestion response must be an object");
    }
    if (payload.query !== expectedQuery) {
      throw new TypeError("suggestion response query does not match");
    }
    if (!Array.isArray(payload.candidates)) {
      throw new TypeError("suggestion candidates must be an array");
    }
    if (
      !Number.isInteger(payload.visible_count)
      || payload.visible_count < 0
      || payload.visible_count > payload.candidates.length
      || (payload.candidates.length > 0 && payload.visible_count === 0)
    ) {
      throw new TypeError("suggestion visible_count is invalid");
    }
    const candidates = payload.candidates.map((candidate) => {
      if (
        !candidate
        || typeof candidate !== "object"
        || Array.isArray(candidate)
        || typeof candidate.word !== "string"
        || candidate.word.length === 0
        || typeof candidate.score !== "number"
        || !Number.isFinite(candidate.score)
        || !SOURCES.has(candidate.source)
      ) {
        throw new TypeError("suggestion candidate is invalid");
      }
      return Object.freeze({
        word: candidate.word,
        score: candidate.score,
        source: candidate.source,
      });
    });

    return Object.freeze({
      candidates: Object.freeze(candidates),
      visibleCount: payload.visible_count,
    });
  }

  function retryDelay(value) {
    // Retry-After is either a whole number of seconds or an HTTP date.
    if (typeof value !== "string" || !value.trim()) return 1000;
    if (/^\d+$/.test(value)) return Number(value) * 1000;
    const date = Date.parse(value);
    return Number.isFinite(date) ? Math.max(0, date - Date.now()) : 1000;
  }

  function putBounded(cache, key, value, limit = CACHE_LIMIT) {
    if (!(cache instanceof Map)) throw new TypeError("cache must be a Map");
    if (!Number.isInteger(limit) || limit < 1) {
      throw new RangeError("cache limit must be positive");
    }
    if (cache.has(key)) cache.delete(key);
    cache.set(key, value);
    while (cache.size > limit) cache.delete(cache.keys().next().value);
    return cache;
  }

  function createLatestRequestQueue(run, options = {}) {
    if (typeof run !== "function") throw new TypeError("run must be a function");
    const createAbortController = options.createAbortController
      || (() => new AbortController());
    if (typeof createAbortController !== "function") {
      throw new TypeError("createAbortController must be a function");
    }

    let active = null;
    let pending = null;
    let idleWaiters = [];

    function resolveIdle() {
      if (active !== null || pending !== null) return;
      const waiters = idleWaiters;
      idleWaiters = [];
      for (const resolve of waiters) resolve();
    }

    function start(value) {
      const controller = createAbortController();
      if (!controller || typeof controller.abort !== "function") {
        throw new TypeError("createAbortController returned an invalid controller");
      }
      const request = { controller, value };
      active = request;

      Promise.resolve()
        .then(() => run(value, controller.signal, () => controller.abort()))
        .catch((error) => {
          if (typeof options.onError === "function") options.onError(error);
        })
        .finally(() => {
          if (active !== request) return;
          active = null;
          if (pending !== null) {
            const next = pending;
            pending = null;
            start(next);
          } else {
            resolveIdle();
          }
        });
    }

    return Object.freeze({
      submit(value) {
        if (active !== null) {
          pending = value;
        } else {
          start(value);
        }
      },
      clearPending() {
        pending = null;
        resolveIdle();
      },
      cancel() {
        pending = null;
        if (active !== null) active.controller.abort();
        resolveIdle();
      },
      whenIdle() {
        if (active === null && pending === null) return Promise.resolve();
        return new Promise((resolve) => idleWaiters.push(resolve));
      },
    });
  }

  function mountEditor(doc, options = {}) {
    const win = doc.defaultView;
    const required = (id) => {
      const element = doc.getElementById(id);
      if (!element) throw new Error(`missing editor element: ${id}`);
      return element;
    };

    const editor = required("editor");
    const wrap = required("editor-wrap");
    const mirror = required("caret-mirror");
    const popup = required("suggestion-popup");
    const suggestions = required("suggestions");
    const showMore = required("show-more");
    const status = required("status");
    const toggle = required("transliteration-toggle");
    const copyButton = required("copy");
    const toast = required("toast");
    const announcer = required("announcer");
    const fetchSuggestions = options.fetch || win.fetch.bind(win);
    const cache = new Map();
    const message = (ar, en) => doc.documentElement?.lang === "en" ? en : ar;

    const state = {
      phase: PHASES.IDLE,
      revision: 0,
      context: null,
      candidates: Object.freeze([]),
      visibleCount: 0,
      expanded: false,
      selection: Object.freeze({ kind: "literal" }),
      literalPreferenceStart: null,
      composing: false,
      allowLineBreak: false,
      debounceTimer: null,
      heldMenu: null,
      popupAnchor: null,
      blurTimer: null,
      toastTimer: null,
      syncQueued: false,
      unsyncedToken: null,
      compositionChoice: null,
      lastSelection: "0:0",
      offline: false,
    };
    const requestQueue = createLatestRequestQueue(requestSuggestions, {
      createAbortController: () => new win.AbortController(),
    });
    // Keep completed words in text order. Only speculative prefixes may be
    // coalesced. Both kinds of work share the same single network slot.
    const finished = [];
    let finishedText = "";
    let lastProgress = -Infinity;
    let preview = null;

    const mirrorProperties = [
      "fontFamily", "fontSize", "fontWeight", "fontStyle", "lineHeight",
      "letterSpacing", "wordSpacing", "textIndent", "textTransform",
      "direction", "textAlign", "unicodeBidi", "paddingTop", "paddingRight",
      "paddingBottom", "paddingLeft", "boxSizing", "borderTopWidth",
      "borderRightWidth", "borderBottomWidth", "borderLeftWidth", "tabSize",
      "whiteSpace", "overflowWrap", "wordBreak",
    ];

    function setPhase(phase) {
      state.phase = phase;
      wrap.dataset.phase = phase;
    }

    function setStatus(text, kind = "ready") {
      if (state.offline && toggle.checked) {
        text = message("دون اتصال · الاقتراحات متوقفة", "Offline · suggestions paused");
        kind = "error";
      }
      status.textContent = text;
      status.title = text;
      status.dataset.state = kind;
    }

    let announcementTimer = null;
    let announcementVersion = 0;
    function cancelAnnouncement() {
      announcementVersion += 1;
      win.clearTimeout(announcementTimer);
      announcementTimer = null;
      announcer.textContent = "";
    }

    function announce(text) {
      cancelAnnouncement();
      const version = announcementVersion;
      win.requestAnimationFrame(() => {
        if (version === announcementVersion) announcer.textContent = text;
      });
    }

    function announceSuggestions() {
      cancelAnnouncement();
      const context = state.context;
      announcementTimer = win.setTimeout(() => {
        if (!tokenMatchesContext(context) || !hasResolvedMenu()) return;
        const count = state.candidates.length;
        const first = state.candidates[0]?.word;
        if (state.selection.kind === "literal") {
          announce(count ? message("كما كتبتها", "Keep as typed")
            : message("لا توجد اقتراحات عربية.", "No Arabic suggestions."));
        } else {
          announce(message(`${first}، عدد الاقتراحات ${count}`, `${first}, ${count} suggestion${count === 1 ? "" : "s"}`));
        }
      }, 500);
    }

    function selectionSignature() {
      return `${editor.selectionStart}:${editor.selectionEnd}`;
    }

    function currentToken() {
      return tokenAtSelection(
        editor.value,
        editor.selectionStart,
        editor.selectionEnd,
      );
    }

    function tokenMatchesContext(context, requireFocus = true) {
      if (
        !context
        || state.context !== context
        || context.revision !== state.revision
        || !toggle.checked
        || state.composing
        || (requireFocus && doc.activeElement !== editor)
      ) {
        return false;
      }
      return sameTokenRange(context, currentToken());
    }

    function cancelDebounce() {
      if (state.debounceTimer !== null) {
        win.clearTimeout(state.debounceTimer);
        state.debounceTimer = null;
      }
    }

    function invalidateMenu(context = null) {
      cancelAnnouncement();
      state.allowLineBreak = false;
      state.context = context;
      state.candidates = Object.freeze([]);
      state.visibleCount = 0;
      state.expanded = false;
      state.selection = Object.freeze({ kind: "literal" });
      editor.setAttribute("aria-expanded", "false");
      editor.removeAttribute("aria-activedescendant");
    }

    function stopHoldingRows() {
      if (!state.heldMenu) return;
      win.clearTimeout(state.heldMenu.timer);
      state.heldMenu = null;
      suggestions.inert = false;
      showMore.inert = false;
      suggestions.removeAttribute("aria-hidden");
      showMore.removeAttribute("aria-hidden");
    }

    function resetPopupPresentation() {
      stopHoldingRows();
      popup.removeAttribute("aria-busy");
      popup.removeAttribute("data-state");
      suggestions.removeAttribute("aria-busy");
      popup.style.width = "";
      popup.style.minHeight = "";
    }

    function hidePopup() {
      state.popupAnchor = null;
      suggestions.replaceChildren();
      showMore.hidden = true;
      resetPopupPresentation();
      popup.hidden = true;
    }

    function clearMenu(context = null) {
      invalidateMenu(context);
      hidePopup();
    }

    function showLoading() {
      stopHoldingRows();
      // Reserve the old box. A single Latin option can be shorter than the
      // minimum height of the loading indicator.
      popup.style.width = `${popup.offsetWidth}px`;
      popup.style.minHeight = `min(${popup.offsetHeight}px, var(--available-height))`;
      const loading = doc.createElement("div");
      loading.className = "suggestion-loading";
      loading.setAttribute("aria-hidden", "true");
      loading.textContent = "…";
      suggestions.replaceChildren(loading);
      showMore.hidden = true;
      setStatus("…", "loading");
    }

    function renderPending(previousWord) {
      if (popup.hidden) {
        setStatus("…", "loading");
        return;
      }
      popup.dataset.state = "loading";
      popup.setAttribute("aria-busy", "true");
      suggestions.setAttribute("aria-busy", "true");
      editor.setAttribute("aria-expanded", "true");
      if (!previousWord) {
        showLoading();
      } else if (!state.heldMenu) {
        // The selection and candidates are already invalid. Keep the rows
        // visible but withdraw them from input and assistive technology.
        for (const row of suggestions.children) {
          row.removeAttribute("role");
          row.removeAttribute("id");
        }
        suggestions.inert = true;
        showMore.inert = true;
        suggestions.setAttribute("aria-hidden", "true");
        showMore.setAttribute("aria-hidden", "true");
        // Bound the wait from the first unresolved edit, even when typing
        // continuously. A cache hit, fresh result or close cancels the timer.
        const timer = win.setTimeout(() => {
          if (state.composing) {
            clearMenu();
            setStatus(message("جارٍ الإدخال…", "Typing…"));
          } else {
            showLoading();
            placePopup();
          }
        }, MENU_HOLD_MS);
        state.heldMenu = { timer, word: previousWord, fromComposition: state.composing };
      } else if (state.composing) {
        // An earlier conversion can shift this word between compositions.
        state.heldMenu.word = previousWord;
      }
      placePopup();
    }

    function hasResolvedMenu() {
      return state.phase === PHASES.OPEN || state.phase === PHASES.LITERAL;
    }

    function closeSuggestions(phase = PHASES.IDLE, holdWord = null) {
      state.revision += 1;
      cancelDebounce();
      preview = null;
      if (!finished.length) requestQueue.cancel();
      invalidateMenu();
      setPhase(phase);
      if (holdWord) {
        renderPending(holdWord);
        return;
      }
      hidePopup();
      if (phase === PHASES.DISABLED) {
        setStatus(message("التعريب متوقف", "Conversion off"));
      } else if (phase === PHASES.COMPOSING) {
        setStatus(message("جارٍ الإدخال…", "Typing…"));
      } else {
        setStatus(message("جاهز", "Ready"));
      }
    }

    function caretBox() {
      const computed = win.getComputedStyle(editor);
      for (const property of mirrorProperties) {
        mirror.style[property] = computed[property];
      }
      mirror.style.width = `${editor.clientWidth}px`;
      mirror.style.height = `${editor.clientHeight}px`;
      mirror.style.top = `${editor.offsetTop}px`;
      mirror.style.left = `${editor.offsetLeft}px`;
      mirror.textContent = "";
      mirror.append(doc.createTextNode(editor.value.slice(0, editor.selectionStart)));
      const marker = doc.createElement("span");
      marker.textContent = "\u200b";
      mirror.append(
        marker,
        doc.createTextNode(editor.value.slice(editor.selectionStart) || " "),
      );
      const lineHeight = Number.parseFloat(computed.lineHeight) || 34;
      const top = editor.offsetTop + marker.offsetTop - editor.scrollTop;
      return {
        x: editor.offsetLeft + marker.offsetLeft - editor.scrollLeft,
        top,
        bottom: top + lineHeight,
      };
    }

    function reflowPopup() {
      // Resizing a focused textarea can leave the current line below its
      // scrollport. Reveal it without scrolling the rest of the page.
      if (!popup.hidden && doc.activeElement === editor) {
        const caret = caretBox();
        const bottom = editor.offsetTop + editor.clientHeight;
        if (caret.bottom > bottom) editor.scrollTop += caret.bottom - bottom;
        else if (caret.top < editor.offsetTop) editor.scrollTop += caret.top - editor.offsetTop;
      }
      placePopup();
    }

    function placePopup() {
      if (popup.hidden) return;
      const caret = caretBox();
      const wrapRect = wrap.getBoundingClientRect();
      const viewport = win.visualViewport;
      const viewportTop = viewport ? viewport.offsetTop : 0;
      const viewportBottom = viewport
        ? viewport.offsetTop + viewport.height
        : win.innerHeight;

      // Pick the side from the available space, independent of the number
      // of results. A long list scrolls instead of covering the current line.
      const minTop = Math.max(8, viewportTop - wrapRect.top + 8);
      const maxBottom = viewportBottom - wrapRect.top - 8;
      const below = Math.max(minTop, caret.bottom + 4);
      const above = Math.min(maxBottom, caret.top - 4);
      const roomBelow = maxBottom - below;
      const roomAbove = above - minTop;
      const space = Math.max(0, roomBelow, roomAbove);
      popup.style.setProperty("--available-height", `${space}px`);
      const top = roomBelow >= roomAbove ? below : above - popup.offsetHeight;

      const popupWidth = popup.offsetWidth;
      const maxLeft = Math.max(8, wrap.clientWidth - popupWidth - 8);
      const desiredLeft = caret.x - popupWidth * 0.85;
      // Latin letters move the caret leftward in RTL text. Reuse the word's
      // anchor until the caret wraps or leaves the width of the popup.
      const anchor = state.popupAnchor;
      const stay = anchor && anchor.top === caret.top && anchor.width === wrap.clientWidth
        && caret.x >= anchor.left && caret.x <= anchor.left + popupWidth;
      const left = Math.min(Math.max(8, stay ? anchor.left : desiredLeft), maxLeft);
      state.popupAnchor = { left, top: caret.top, width: wrap.clientWidth };

      popup.style.left = `${left}px`;
      popup.style.top = `${Math.max(minTop, top)}px`;
    }

    function selectedPosition() {
      return state.selection.kind === "candidate"
        ? state.selection.index
        : state.candidates.length;
    }

    function setSelectionFromPosition(position) {
      if (position === state.candidates.length) {
        state.selection = Object.freeze({ kind: "literal" });
        setPhase(PHASES.LITERAL);
      } else {
        state.literalPreferenceStart = null;
        state.selection = Object.freeze({ kind: "candidate", index: position });
        setPhase(PHASES.OPEN);
        if (!state.expanded && position >= state.visibleCount) {
          state.expanded = true;
        }
      }
    }

    function renderMenu(shouldAnnounce = false) {
      cancelAnnouncement();
      if (!state.context) return;
      resetPopupPresentation();
      const shown = visibleLength(
        state.candidates.length,
        state.visibleCount,
        state.expanded,
      );
      const fragment = doc.createDocumentFragment();

      state.candidates.slice(0, shown).forEach((candidate, index) => {
        const option = doc.createElement("div");
        option.id = `suggestion-candidate-${index}`;
        option.className = "suggestion-option";
        option.dataset.kind = "candidate";
        option.dataset.index = String(index);
        option.setAttribute("role", "option");
        option.setAttribute(
          "aria-selected",
          String(
            state.selection.kind === "candidate"
            && state.selection.index === index,
          ),
        );
        option.textContent = candidate.word;
        fragment.append(option);
      });

      const literal = doc.createElement("div");
      literal.id = "suggestion-literal";
      literal.className = "suggestion-option literal";
      literal.dataset.kind = "literal";
      literal.setAttribute("role", "option");
      literal.setAttribute(
        "aria-selected",
        String(state.selection.kind === "literal"),
      );
      literal.textContent = state.context.raw;
      fragment.append(literal);
      suggestions.replaceChildren(fragment);

      const hiddenCount = state.candidates.length - shown;
      showMore.hidden = state.expanded || hiddenCount === 0;
      showMore.textContent = message("المزيد", "Show more") + " (" + hiddenCount + ")";
      popup.hidden = false;
      editor.setAttribute("aria-expanded", "true");
      editor.setAttribute(
        "aria-activedescendant",
        state.selection.kind === "candidate"
          ? `suggestion-candidate-${state.selection.index}`
          : "suggestion-literal",
      );
      placePopup();

      const selected = doc.getElementById(editor.getAttribute("aria-activedescendant"));
      if (selected) {
        // Scrolling the page here moves the word under a touch or mouse.
        const offset = selected.offsetTop;
        if (offset < popup.scrollTop) popup.scrollTop = offset;
        else if (offset + selected.offsetHeight > popup.scrollTop + popup.clientHeight) {
          popup.scrollTop = offset + selected.offsetHeight - popup.clientHeight;
        }
      }
      if (shouldAnnounce) announceSuggestions();
    }

    function activate(context, result) {
      if (!tokenMatchesContext(context)) return;
      state.candidates = result.candidates;
      state.visibleCount = result.visibleCount;
      state.expanded = false;
      const preferLiteral = state.literalPreferenceStart === context.start;
      state.selection = state.candidates.length && !preferLiteral
        ? Object.freeze({ kind: "candidate", index: 0 })
        : Object.freeze({ kind: "literal" });
      setPhase(
        state.selection.kind === "candidate" ? PHASES.OPEN : PHASES.LITERAL,
      );
      renderMenu(true);
      setStatus(message("جاهز", "Ready"));
    }

    function scheduleRequest() {
      // Never edit the textarea mid-composition. A response that arrives
      // now stays in the cache until compositionend schedules the word again.
      const next = !state.composing && (finished[0] || preview);
      if (next) requestQueue.submit(next);
      else requestQueue.clearPending();
    }

    function cancelFinished() {
      finished[0]?.cancelRetry?.();
      finished.length = 0;
      finishedText = "";
    }

    function reportMissedWord() {
      if (state.offline) return;
      showToast(message("بقيت الكلمة كما كتبتها.", "Word kept as typed."), "error");
    }

    function pruneFinished() {
      // Waiting behind successful requests is different from a stalled
      // connection. Still bound the age of every deferred replacement.
      const now = win.performance.now();
      while (finished.length) {
        const age = now - finished[0].finishedAt;
        // A reply held for an active composition has already arrived.
        const stalled = age >= REQUEST_TIMEOUT_MS && now - lastProgress >= REQUEST_TIMEOUT_MS
          && !cache.has(finished[0].normalized);
        if (!stalled && age < MAX_WORD_AGE_MS) break;
        finished.shift().cancelRetry?.();
        reportMissedWord();
      }
      // An edit or caret move back into a word cancels it and every later
      // word. Never find a new occurrence of the same spelling elsewhere.
      while (finished.length) {
        const boundary = finished[finished.length - 1].end + 1;
        if (
          editor.selectionStart >= boundary
          && editor.value.startsWith(finishedText.slice(0, boundary))
        ) return;
        finished.pop().cancelRetry?.();
      }
      finishedText = "";
    }

    function choiceForSpace(token) {
      if (!token) return null;
      const matches = sameTokenRange(state.context, token);
      const resolved = matches && hasResolvedMenu();
      if (
        state.literalPreferenceStart === token.start
        || (resolved && state.selection.kind === "literal")
      ) {
        return { ...token, literal: true };
      }
      if (resolved) {
        return { ...token, selectedWord: state.candidates[state.selection.index].word };
      }
      // Reuse the in-flight request only when it covers this exact word.
      return matches ? state.context : { ...token };
    }

    function finishOnSpace(separator, context, composedWord = null) {
      const boundary = editor.selectionStart - 1;
      if (
        pauseLookups() || !toggle.checked || doc.activeElement !== editor
        || ![" ", "\u00a0"].includes(separator)
        || editor.selectionStart !== editor.selectionEnd
        || editor.value[boundary] !== separator
      ) return;
      const token = tokenAtSelection(editor.value, boundary, boundary);
      if (!token || (composedWord !== null && token.raw !== composedWord)) return;
      if (!sameTokenRange(context, token)) {
        if (composedWord === null) return;
        context = { ...token };
      }
      if (context.literal) return;
      // An IME may report the same Space in compositionend and input.
      const previous = finished[finished.length - 1];
      if (previous && token.start <= previous.end) return;
      const after = editor.value[boundary + 1];
      if (after && EXISTING_SEPARATOR.test(after)) context.followingSeparator = after;
      context.finishedAt = win.performance.now();
      finished.push(context);
      finishedText = editor.value;
    }

    // setRangeText alone clears the native undo history in several browsers.
    // Prefer the browser's plain-text edit when available. It dispatches its
    // own input event. The fallback needs a notification after caret repair.
    let applyingReplacement = false;
    function editRange(context, text) {
      if (doc.activeElement === editor && typeof doc.execCommand === "function") {
        const before = editor.value;
        editor.setSelectionRange(context.start, context.end);
        applyingReplacement = true;
        try {
          doc.execCommand("insertText", false, text);
        } catch (_error) {
          // Some engines reject nested edits during beforeinput.
        } finally {
          applyingReplacement = false;
        }
        // Use the actual change, as command return values vary by browser.
        if (editor.value !== before) return true;
      }
      editor.setRangeText(text, context.start, context.end, "end");
      return false;
    }

    function replaceFinished(context, word) {
      const start = editor.selectionStart;
      const end = editor.selectionEnd;
      const direction = editor.selectionDirection;
      // Match the live menu's handling of Space before punctuation or a
      // separator. If typing continued, that Space now separates two words.
      const reuse = start === end && start === context.end + 1
        && context.followingSeparator && editor.value[start] === context.followingSeparator;
      const range = reuse ? { ...context, end: start } : context;
      const delta = word.length - (range.end - range.start);
      const native = editRange(range, word);
      editor.setSelectionRange(start + delta, end + delta, direction);
      state.lastSelection = selectionSignature();
      // All remaining words and the live menu follow the replaced range.
      for (const later of finished) {
        later.start += delta;
        later.end += delta;
      }
      finishedText = finished.length ? editor.value : "";
      if (state.context && state.context.start > context.end) {
        state.context.start += delta;
        state.context.end += delta;
      }
      if (state.literalPreferenceStart !== null) state.literalPreferenceStart += delta;
      state.popupAnchor = null;
      placePopup();
      if (!native) notifyReplacement(word);
    }

    function waitForRetry(signal, delay) {
      return new Promise((resolve) => {
        const timer = win.setTimeout(done, delay);
        function done() {
          signal.removeEventListener("abort", done);
          win.clearTimeout(timer);
          resolve();
        }
        signal.addEventListener("abort", done, { once: true });
        if (signal.aborted) done();
      });
    }

    function lookup(context, signal) {
      return fetchSuggestions("/v1/suggest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "omit",
        body: JSON.stringify({ query: context.normalized }),
        signal,
      });
    }

    async function requestSuggestions(context, signal, abort) {
      if (preview === context) preview = null;
      if (tokenMatchesContext(context)) {
        setPhase(PHASES.LOADING);
      } else if (finished[0] !== context) {
        return;
      }
      let timedOut = false;
      let deferred = false;
      const timeout = win.setTimeout(() => {
        timedOut = true;
        abort();
      }, REQUEST_TIMEOUT_MS);

      try {
        let result = cache.get(context.normalized);
        if (!result) {
          let response;
          if (context.retryAt === undefined) {
            response = await lookup(context, signal);
            if (response.status === 429 && !signal.aborted) {
              context.retryAt = win.performance.now() + retryDelay(response.headers.get("Retry-After"));
              if (finished[0] !== context) {
                // Do not retry a preview. Keep its deadline in case Space
                // finishes this exact spelling before the next edit.
                if (tokenMatchesContext(context)) {
                  clearMenu(context);
                  setPhase(PHASES.IDLE);
                  setStatus(message("جاهز", "Ready"));
                }
                return;
              }
            }
          }
          if (context.retryAt !== undefined) {
            const delay = context.retryAt - win.performance.now();
            // A preview can precede Space by several seconds. Keep the real
            // deadline and never shorten a longer delay into an early retry.
            if (delay >= REQUEST_TIMEOUT_MS) throw new Error("retry exceeds the timeout");
            if (delay > 0) {
              context.cancelRetry = abort;
              await waitForRetry(signal, delay);
              delete context.cancelRetry;
            }
            if (timedOut) throw new Error("retry delay exceeded the timeout");
            pruneFinished();
            if (signal.aborted || finished[0] !== context || !toggle.checked
                || doc.activeElement !== editor) return;
            response = await lookup(context, signal);
          }
          if (!response.ok) throw new Error(`suggestion request failed: ${response.status}`);
          result = parseSuggestionResponse(await response.json(), context.normalized);
          if (timedOut) throw new Error("request timed out");
          if (signal.aborted) return;
          setOffline(false);
          putBounded(cache, context.normalized, result);
        }
        pruneFinished();
        if (finished[0] === context) {
          if (state.composing) {
            deferred = true;
            return;
          }
          finished.shift();
          lastProgress = win.performance.now();
          const word = context.selectedWord || result.candidates[0]?.word;
          if (word && toggle.checked && doc.activeElement === editor) {
            replaceFinished(context, word);
          }
        } else if (tokenMatchesContext(context)) {
          activate(context, result);
        }
      } catch (error) {
        if (error && error.name === "AbortError" && !timedOut) return;
        const problem = message("تعذر تحميل الاقتراحات", "Suggestions unavailable");
        if (finished[0] === context) {
          // An older failure must not disturb the menu for the next word.
          reportMissedWord();
        } else if (tokenMatchesContext(context)) {
          // An unsuccessful preview has no selectable rows. Space can
          // still request the finished word if the connection recovers.
          clearMenu(context);
          setPhase(PHASES.ERROR);
          setStatus(problem, "error");
          announce(problem);
        }
      } finally {
        win.clearTimeout(timeout);
        if (!deferred && finished[0] === context) finished.shift();
        pruneFinished();
        scheduleRequest();
      }
    }

    function extendsWord(previous, token) {
      return previous && token && previous.start === token.start
        && token.raw.startsWith(previous.raw);
    }

    function refreshComposingWord() {
      const token = currentToken();
      if (!extendsWord(state.heldMenu.word, token) || editor.selectionStart !== token.end) {
        clearMenu();
        setStatus(message("جارٍ الإدخال…", "Typing…"));
      } else {
        placePopup();
      }
    }

    function sync() {
      state.syncQueued = false;
      const previous = state.context || state.heldMenu?.word;
      const edit = state.unsyncedToken;
      state.unsyncedToken = null;
      state.revision += 1;
      cancelDebounce();
      preview = null;
      pruneFinished();
      scheduleRequest();
      state.lastSelection = selectionSignature();
      if (state.composing && state.heldMenu && toggle.checked && doc.activeElement === editor) {
        refreshComposingWord();
        return;
      }
      const hadRows = hasResolvedMenu() || state.heldMenu !== null;
      invalidateMenu();

      if (!toggle.checked) {
        hidePopup();
        setPhase(PHASES.DISABLED);
        setStatus(message("التعريب متوقف", "Conversion off"));
        return;
      }
      if (state.composing) {
        hidePopup();
        setPhase(PHASES.COMPOSING);
        setStatus(message("جارٍ الإدخال…", "Typing…"));
        return;
      }
      if (pauseLookups() || doc.activeElement !== editor) {
        hidePopup();
        setPhase(PHASES.IDLE);
        setStatus(message("جاهز", "Ready"));
        return;
      }

      const token = currentToken();
      if (!token) {
        state.literalPreferenceStart = null;
        hidePopup();
        setPhase(PHASES.IDLE);
        setStatus(message("جاهز", "Ready"));
        return;
      }
      if (
        state.literalPreferenceStart !== null
        && state.literalPreferenceStart !== token.start
      ) {
        state.literalPreferenceStart = null;
      }
      const context = {
        ...token,
        revision: state.revision,
      };
      const sameWord = extendsWord(previous, token) || extendsWord(token, previous);
      if (!sameWord) state.popupAnchor = null;
      state.context = context;
      const cached = cache.get(context.normalized);
      if (cached) {
        activate(context, cached);
        return;
      }

      setPhase(PHASES.DEBOUNCING);
      renderPending(hadRows && sameWord && sameTokenRange(edit, token) ? previous : null);
      state.debounceTimer = win.setTimeout(
        () => {
          state.debounceTimer = null;
          preview = context;
          scheduleRequest();
        },
        DEBOUNCE_MS,
      );
    }

    function queueSync() {
      if (state.syncQueued) return;
      state.syncQueued = true;
      const enqueue = win.queueMicrotask
        ? win.queueMicrotask.bind(win)
        : (callback) => Promise.resolve().then(callback);
      enqueue(sync);
    }

    function commitSelection(trailing) {
      if (!hasResolvedMenu()) return false;
      const context = state.context;
      if (!tokenMatchesContext(context)) {
        queueSync();
        return false;
      }
      const word = state.selection.kind === "candidate"
        ? state.candidates[state.selection.index].word
        : context.raw;
      if (state.selection.kind === "candidate") {
        state.literalPreferenceStart = null;
      }
      const change = replaceToken(editor.value, context, word, trailing);
      const changed = change.value !== editor.value;

      closeSuggestions(PHASES.IDLE);
      const native = changed && editRange(context, change.replacement);
      editor.setSelectionRange(change.caret, change.caret);
      state.lastSelection = selectionSignature();
      try {
        editor.focus({ preventScroll: true });
      } catch (_error) {
        editor.focus();
      }

      if (changed) {
        if (!native) notifyReplacement(change.replacement);
        queueSync();
      }
      return true;
    }

    function notifyReplacement(text) {
      let event;
      try {
        event = new win.InputEvent("input", {
          bubbles: true,
          inputType: "insertReplacementText",
          data: text,
        });
      } catch (_error) {
        event = new win.Event("input", { bubbles: true });
      }
      applyingReplacement = true;
      try {
        editor.dispatchEvent(event);
      } finally {
        applyingReplacement = false;
      }
    }

    function moveSelection(direction) {
      const count = state.candidates.length + 1;
      const position = nextSelection(selectedPosition(), direction, count);
      setSelectionFromPosition(position);
      renderMenu(false);
      announce(state.candidates[position]?.word ?? message("كما كتبتها", "Keep as typed"));
    }

    function expandSuggestions() {
      if (
        popup.hidden
        || state.expanded
        || !state.context
        || !hasResolvedMenu()
      ) {
        return;
      }
      state.expanded = true;
      renderMenu(false);
      announce(message("عدد الاقتراحات ", "All suggestions, ") + state.candidates.length);
      try {
        editor.focus({ preventScroll: true });
      } catch (_error) {
        editor.focus();
      }
    }

    function onKeyDown(event) {
      if (state.composing || event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape" && toggle.checked) {
        const token = currentToken();
        if (!token) {
          cancelFinished();
          return;
        }
        event.preventDefault();
        state.literalPreferenceStart = token.start;
        if (!popup.hidden && tokenMatchesContext(state.context)) {
          if (state.selection.kind === "literal") {
            closeSuggestions(PHASES.IDLE);
          } else {
            state.selection = Object.freeze({ kind: "literal" });
            setPhase(PHASES.LITERAL);
            renderMenu(false);
          }
        }
        return;
      }
      if (
        popup.hidden
        || !hasResolvedMenu()
        || !tokenMatchesContext(state.context)
      ) {
        return;
      }

      if (event.key === "ArrowDown") {
        event.preventDefault();
        moveSelection(1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        moveSelection(-1);
      } else if (event.key === " " || event.code === "Space") {
        event.preventDefault();
        commitSelection(" ");
      } else if (event.key === "Enter") {
        if (event.shiftKey) {
          state.allowLineBreak = true;
        } else {
          event.preventDefault();
          commitSelection("");
        }
      }
    }

    function onBeforeInput(event) {
      if (
        applyingReplacement
        || state.composing
        || event.isComposing
        || popup.hidden
        || !hasResolvedMenu()
        || !event.cancelable
        || !tokenMatchesContext(state.context)
      ) {
        return;
      }
      if (
        event.inputType === "insertText"
        && [" ", "\u00a0"].includes(event.data)
      ) {
        event.preventDefault();
        commitSelection(" ");
      } else if (
        event.inputType === "insertParagraph"
        || event.inputType === "insertLineBreak"
      ) {
        if (state.allowLineBreak) {
          state.allowLineBreak = false;
          return;
        }
        event.preventDefault();
        commitSelection("");
      }
    }

    function onSelectionChange() {
      if (doc.activeElement !== editor) return;
      const signature = selectionSignature();
      if (signature === state.lastSelection) return;
      state.lastSelection = signature;
      queueSync();
    }

    function showToast(message, kind = "ready") {
      if (state.toastTimer !== null) win.clearTimeout(state.toastTimer);
      toast.textContent = message;
      toast.dataset.state = kind;
      toast.classList.add("show");
      state.toastTimer = win.setTimeout(() => {
        toast.classList.remove("show");
        state.toastTimer = null;
      }, 1100);
    }

    async function copyText(source) {
      let copied = false;
      try {
        if (win.navigator.clipboard && win.navigator.clipboard.writeText) {
          await win.navigator.clipboard.writeText(source === editor ? editor.value : source.textContent);
          copied = true;
        }
      } catch (_error) {
        copied = false;
      }

      if (!copied && source !== editor) {
        // Keep the example selected for manual copying if the browser refuses.
        const selection = win.getSelection();
        selection.selectAllChildren(source);
        try {
          copied = Boolean(doc.execCommand && doc.execCommand("copy"));
        } catch (_error) {
          copied = false;
        }
        if (copied) selection.removeAllRanges();
      } else if (!copied) {
        const start = editor.selectionStart;
        const end = editor.selectionEnd;
        const direction = editor.selectionDirection;
        try {
          editor.focus();
          editor.select();
          copied = Boolean(doc.execCommand && doc.execCommand("copy"));
        } catch (_error) {
          copied = false;
        } finally {
          editor.setSelectionRange(start, end, direction);
        }
      }

      if (copied) {
        showToast(message("نُسخ", "Copied"));
      } else {
        showToast(message("تعذر النسخ", "Could not copy"), "error");
      }
    }

    // A local server can still work without internet. If only the health
    // check failed, let the next word try the server again.
    function pauseLookups() {
      return state.offline && win.navigator.onLine === false;
    }

    function setOffline(offline) {
      if (offline === state.offline) return;
      state.offline = offline;
      if (pauseLookups()) {
        cancelFinished();
        closeSuggestions(toggle.checked ? PHASES.IDLE : PHASES.DISABLED);
      } else {
        setStatus(message("جاهز", "Ready"));
      }
    }

    let probe = 0;
    async function checkServer() {
      const current = ++probe;
      try {
        const response = await fetchSuggestions("/health", { cache: "no-store" });
        if (current === probe) setOffline(!response.ok);
      } catch (_error) {
        if (current === probe) setOffline(true);
      }
    }

    editor.addEventListener("input", (event) => {
      if (applyingReplacement) return;
      if (["historyUndo", "historyRedo"].includes(event.inputType)) cancelFinished();
      pruneFinished();
      if (state.composing || event.isComposing) {
        if (state.composing && state.heldMenu) refreshComposingWord();
        return;
      }
      if (event.inputType === "insertText" && [" ", "\u00a0"].includes(event.data)) {
        // A final edit and Space may arrive before the queued preview sync.
        finishOnSpace(event.data, choiceForSpace(state.unsyncedToken || state.context));
      }
      const typing = ["insertText", "deleteContentBackward", "deleteContentForward"];
      state.unsyncedToken = typing.includes(event.inputType) ? currentToken() : null;
      queueSync();
    });
    editor.addEventListener("focus", () => {
      if (state.blurTimer !== null) {
        win.clearTimeout(state.blurTimer);
        state.blurTimer = null;
      }
      if (!popup.hidden && tokenMatchesContext(state.context, false)) {
        placePopup();
      } else {
        queueSync();
      }
    });
    editor.addEventListener("blur", () => {
      cancelFinished();
      cancelAnnouncement();
      if (state.blurTimer !== null) win.clearTimeout(state.blurTimer);
      state.blurTimer = win.setTimeout(() => {
        state.blurTimer = null;
        if (!popup.contains(doc.activeElement)) closeSuggestions(PHASES.IDLE);
      }, 0);
    });
    editor.addEventListener("keydown", onKeyDown);
    editor.addEventListener("beforeinput", onBeforeInput);
    editor.addEventListener("click", queueSync);
    editor.addEventListener("keyup", (event) => {
      if (event.key === "Enter") state.allowLineBreak = false;
      if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
        onSelectionChange();
      }
    });
    editor.addEventListener("scroll", placePopup);
    editor.addEventListener("compositionstart", () => {
      pruneFinished();
      // Some keyboards compose each letter separately. Keep a resolved
      // prefix visible through a burst without restarting the hold timer.
      const token = currentToken();
      const hold = (hasResolvedMenu() || state.heldMenu?.fromComposition)
        && tokenMatchesContext(state.context) && editor.selectionStart === token.end;
      // Firefox may start a composition just for Space. Keep the user's
      // choice independently of the inactive rows.
      const choice = choiceForSpace(token);
      state.compositionChoice = choice && { ...choice };
      state.literalPreferenceStart = null;
      state.composing = true;
      state.unsyncedToken = null;
      closeSuggestions(PHASES.COMPOSING, hold ? token : null);
      scheduleRequest();
    });
    editor.addEventListener("compositionend", (event) => {
      state.composing = false;
      pruneFinished();
      state.unsyncedToken = currentToken();
      // A keyboard may commit the word and separator as one composition.
      const data = event.data || "";
      if (data) finishOnSpace(data.slice(-1), state.compositionChoice, data.slice(0, -1) || null);
      state.compositionChoice = null;
      queueSync();
    });
    doc.addEventListener("selectionchange", onSelectionChange);
    doc.addEventListener("focusin", () => {
      if (
        popup.hidden
        || doc.activeElement === editor
        || popup.contains(doc.activeElement)
      ) {
        return;
      }
      closeSuggestions(PHASES.IDLE);
    });

    // Keep focus on the textarea until click. Otherwise blur can dismiss
    // the list between mousedown and mouseup, especially in Firefox.
    function keepEditorFocus(event) {
      if (event.button === 0) event.preventDefault();
    }
    popup.addEventListener("mousedown", (event) => {
      if (event.target === popup) keepEditorFocus(event);
    });
    // A touch that begins on inert rows can synthesize a click on a new
    // option if the response arrives before the finger lifts.
    popup.addEventListener("touchstart", (event) => {
      if (event.cancelable && !hasResolvedMenu()) event.preventDefault();
    }, { passive: false });
    suggestions.addEventListener("mousedown", keepEditorFocus);
    showMore.addEventListener("mousedown", keepEditorFocus);
    suggestions.addEventListener("click", (event) => {
      if (
        !hasResolvedMenu()
        || event.button !== 0
        || !(event.target instanceof win.Element)
      ) {
        return;
      }
      const option = event.target.closest("[role='option']");
      if (!option || !suggestions.contains(option)) return;
      if (option.dataset.kind === "candidate") {
        const index = Number(option.dataset.index);
        if (!Number.isInteger(index) || !state.candidates[index]) return;
        state.selection = Object.freeze({ kind: "candidate", index });
      } else {
        state.selection = Object.freeze({ kind: "literal" });
      }
      const context = state.context;
      if (!tokenMatchesContext(context, false)) return;
      try {
        editor.focus({ preventScroll: true });
      } catch (_error) {
        editor.focus();
      }
      commitSelection(" ");
    });
    showMore.addEventListener("click", expandSuggestions);
    toggle.addEventListener("change", () => {
      if (!toggle.checked) {
        cancelFinished();
        state.literalPreferenceStart = null;
        closeSuggestions(PHASES.DISABLED);
        announce(message("أُوقف التعريب", "Conversion off"));
      } else {
        announce(message("فُعّل التعريب", "Conversion on"));
        queueSync();
      }
    });
    copyButton.addEventListener("click", () => copyText(editor));
    doc.getElementById("api")?.querySelectorAll("[data-copy]").forEach((button) => {
      button.addEventListener("click", () => copyText(required(button.dataset.copy)));
    });
    doc.getElementById("confirm-clear")?.addEventListener("click", () => {
      doc.getElementById("clear-dialog").close();
      cancelFinished();
      closeSuggestions();
      editor.focus();
      const native = editRange({ start: 0, end: editor.value.length }, "");
      editor.setSelectionRange(0, 0);
      if (!native) notifyReplacement("");
      queueSync();
    });
    doc.fonts?.ready.then(reflowPopup);
    doc.addEventListener("languagechange", () => {
      if (state.phase === PHASES.DISABLED) setStatus(message("التعريب متوقف", "Conversion off"));
      else if (state.phase === PHASES.ERROR) setStatus(message("تعذر تحميل الاقتراحات", "Suggestions unavailable"), "error");
      else setStatus(message("جاهز", "Ready"));
      if (hasResolvedMenu()) renderMenu(true);
    });
    win.addEventListener("offline", checkServer);
    win.addEventListener("online", checkServer);
    win.addEventListener("resize", reflowPopup);
    if (win.visualViewport) {
      win.visualViewport.addEventListener("resize", reflowPopup);
      win.visualViewport.addEventListener("scroll", placePopup);
    }
    if (typeof win.ResizeObserver === "function") {
      const observer = new win.ResizeObserver(reflowPopup);
      observer.observe(editor);
      observer.observe(wrap);
    }

    state.lastSelection = selectionSignature();
    setPhase(toggle.checked ? PHASES.IDLE : PHASES.DISABLED);
    setStatus(message("جاهز", "Ready"));
    checkServer();

    return Object.freeze({
      close: () => {
        cancelFinished();
        closeSuggestions(PHASES.IDLE);
      },
      sync: queueSync,
    });
  }

  const editorAPI = Object.freeze({
    CACHE_LIMIT,
    DEBOUNCE_MS,
    REQUEST_TIMEOUT_MS,
    PHASES,
    createLatestRequestQueue,
    retryDelay,
    mountEditor,
    nextSelection,
    parseSuggestionResponse,
    putBounded,
    replaceToken,
    sameTokenRange,
    tokenAtSelection,
    visibleLength,
  });

  if (typeof module === "object" && module.exports) {
    module.exports = editorAPI;
  }
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", () => mountEditor(document));
    } else {
      mountEditor(document);
    }
  }
}());
