"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");

const editor = require("../src/yoomly/static/editor.js");


function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, reject, resolve };
}


function nextTurn() {
  return new Promise((resolve) => setImmediate(resolve));
}


function wait(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}


class FakeElement {
  constructor(ownerDocument, id = "") {
    this.ownerDocument = ownerDocument;
    this.id = id;
    this.value = "";
    this.checked = false;
    this.children = [];
    this.dataset = {};
    this.style = {
      setProperty(name, value) { this[name] = value; },
    };
    this.attributes = new Map();
    this.listeners = new Map();
    this.className = "";
    this.classList = {
      add() {},
      remove() {},
    };
    this._textContent = "";
    this._hidden = false;
    this.hiddenHistory = [];
    this.offsetWidth = 180;
    this.offsetHeight = 120;
    this.offsetTop = 0;
    this.offsetLeft = 0;
    this.clientWidth = 640;
    this.clientHeight = 240;
    this.scrollTop = 0;
    this.scrollLeft = 0;
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.selectionDirection = "none";
    this.replacementCount = 0;
  }

  get hidden() {
    return this._hidden;
  }

  set hidden(value) {
    this._hidden = Boolean(value);
    this.hiddenHistory.push(this._hidden);
  }

  get textContent() {
    return this._textContent + this.children.map((child) => child.textContent || "").join("");
  }

  set textContent(value) {
    this._textContent = String(value);
    this.children = [];
  }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  dispatch(type, event = {}) {
    const complete = {
      button: 0,
      cancelable: true,
      code: "",
      data: null,
      inputType: "",
      isComposing: false,
      key: "",
      keyCode: 0,
      preventDefault() {},
      shiftKey: false,
      target: this,
      ...event,
    };
    for (const listener of this.listeners.get(type) || []) listener(complete);
    return complete;
  }

  dispatchEvent(event) {
    this.dispatch(event.type, event);
    return true;
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  removeAttribute(name) {
    this.attributes.delete(name);
    if (name === "id") this.id = "";
    if (name === "data-state") delete this.dataset.state;
  }

  append(...children) {
    this.children.push(...children);
  }

  replaceChildren(...children) {
    this._textContent = "";
    this.children = children.flatMap((child) => (
      child && child.isFragment ? child.children : [child]
    ));
  }

  contains(target) {
    return target === this || this.children.some((child) => (
      child instanceof FakeElement && child.contains(target)
    ));
  }

  closest(selector) {
    if (selector === "[role='option']" && this.getAttribute("role") === "option") {
      return this;
    }
    return null;
  }

  getBoundingClientRect() {
    return { top: 0 };
  }

  scrollIntoView() {}

  focus() {
    this.ownerDocument.activeElement = this;
  }

  select() {
    this.selectionStart = 0;
    this.selectionEnd = this.value.length;
  }

  setSelectionRange(start, end, direction = "none") {
    this.selectionStart = start;
    this.selectionEnd = end;
    this.selectionDirection = direction;
  }

  setRangeText(replacement, start, end) {
    this.replacementCount += 1;
    this.value = this.value.slice(0, start) + replacement + this.value.slice(end);
  }
}


class FakeClock {
  constructor() {
    this.now = 0;
    this.nextId = 1;
    this.timers = new Map();
  }

  setTimeout(callback, delay = 0) {
    const id = this.nextId;
    this.nextId += 1;
    this.timers.set(id, { callback, due: this.now + delay });
    return id;
  }

  clearTimeout(id) {
    this.timers.delete(id);
  }

  tick(milliseconds) {
    const target = this.now + milliseconds;
    while (true) {
      const ready = [...this.timers]
        .filter(([, timer]) => timer.due <= target)
        .sort((left, right) => left[1].due - right[1].due || left[0] - right[0]);
      if (ready.length === 0) break;
      const [id, timer] = ready[0];
      this.timers.delete(id);
      this.now = timer.due;
      timer.callback();
    }
    this.now = target;
  }
}


function createEditorHarness({ clock = null } = {}) {
  const elements = new Map();
  const documentListeners = new Map();
  const doc = {
    activeElement: null,
    addEventListener(type, listener) {
      const listeners = documentListeners.get(type) || [];
      listeners.push(listener);
      documentListeners.set(type, listeners);
    },
    createDocumentFragment() {
      return { children: [], isFragment: true, append(...children) { this.children.push(...children); } };
    },
    createElement() {
      return new FakeElement(doc);
    },
    createTextNode(text) {
      return { textContent: String(text) };
    },
    getElementById(id) {
      return elements.get(id) || null;
    },
  };
  const win = {
    AbortController,
    Element: FakeElement,
    Event: class {
      constructor(type, options = {}) { this.type = type; Object.assign(this, options); }
    },
    InputEvent: class {
      constructor(type, options = {}) { this.type = type; Object.assign(this, options); }
    },
    addEventListener() {},
    clearTimeout: clock ? clock.clearTimeout.bind(clock) : clearTimeout,
    getComputedStyle() {
      return { lineHeight: "34" };
    },
    innerHeight: 800,
    navigator: {},
    performance: clock ? { now: () => clock.now } : performance,
    queueMicrotask,
    requestAnimationFrame(callback) {
      queueMicrotask(callback);
    },
    setTimeout: clock ? clock.setTimeout.bind(clock) : setTimeout,
  };
  doc.defaultView = win;

  for (const id of [
    "editor", "editor-wrap", "caret-mirror", "suggestion-popup",
    "suggestions", "show-more", "status", "transliteration-toggle",
    "copy", "toast", "announcer",
  ]) {
    elements.set(id, new FakeElement(doc, id));
  }
  const editorElement = elements.get("editor");
  const popup = elements.get("suggestion-popup");
  elements.get("transliteration-toggle").checked = true;
  popup.hidden = true;
  doc.activeElement = editorElement;

  const requests = [];
  const fetch = (url, options = {}) => {
    if (url === "/health") {
      return Promise.resolve({ ok: true });
    }
    const completion = deferred();
    requests.push({ completion, options, url });
    return completion.promise;
  };
  const api = editor.mountEditor(doc, { fetch });
  return { api, doc, editorElement, elements, popup, requests };
}


function suggestionResponse(query, word) {
  return {
    ok: true,
    async json() {
      return {
        query,
        visible_count: 1,
        candidates: [{ word, score: 1, source: "retrieved" }],
      };
    },
  };
}


// Apply native textarea insertion only when neither event was cancelled.
async function typeText(harness, text, { mobile = false, delay = 60 } = {}) {
  const field = harness.editorElement;
  for (const key of text) {
    let prevented = false;
    const preventDefault = () => { prevented = true; };
    if (!mobile) {
      field.dispatch("keydown", { key, code: key === " " ? "Space" : "", preventDefault });
    }
    const edit = { inputType: "insertText", data: key, preventDefault };
    if (!prevented) field.dispatch("beforeinput", edit);
    if (!prevented) {
      const start = field.selectionStart;
      field.value = field.value.slice(0, start) + key + field.value.slice(field.selectionEnd);
      field.setSelectionRange(start + key.length, start + key.length);
      field.dispatch("input", edit);
    }
    await nextTurn();
    harness.clock.tick(delay);
    await nextTurn();
  }
}


function typingHarness() {
  const clock = new FakeClock();
  const harness = createEditorHarness({ clock });
  return {
    ...harness,
    clock,
    async answer(index, query, word) {
      const request = harness.requests[index];
      assert.equal(request?.url, "/v1/suggest");
      assert.equal(request.options.method, "POST");
      assert.equal(request.options.credentials, "omit");
      assert.deepEqual(request.options.headers, { "Content-Type": "application/json" });
      assert.deepEqual(JSON.parse(request.options.body), { query });
      request.completion.resolve(suggestionResponse(query, word));
      await nextTurn();
    },
  };
}


test("fast Space preserves every finished word while the first response is slow", async () => {
  const h = typingHarness();
  const field = h.editorElement;
  await typeText(h, "mar7aba keef 7alak ");
  assert.equal(field.value, "mar7aba keef 7alak ");
  assert.equal(h.requests.length, 1);
  await h.answer(0, "mar7aba", "مرحبا");
  assert.equal(field.value, "مرحبا keef 7alak ");
  await h.answer(1, "keef", "كيف");
  await h.answer(2, "7alak", "حالك");
  assert.equal(field.value, "مرحبا كيف حالك ");
  assert.equal(field.selectionStart, field.value.length);
  assert.equal(field.selectionEnd, field.value.length);
  assert.equal(h.requests.length, 3);
  assert.equal(h.popup.hidden, true);
});


test("mobile Space reuses the active fetch and preserves the next token's preview", async () => {
  const h = typingHarness();
  await typeText(h, "mar7aba");
  h.clock.tick(100);
  await nextTurn();
  assert.equal(h.requests.length, 1);
  await typeText(h, "\u00a0keef", { mobile: true });
  h.clock.tick(100);
  await nextTurn();
  await h.answer(0, "mar7aba", "مرحبا");
  assert.equal(h.editorElement.value, "مرحبا\u00a0keef");
  await h.answer(1, "keef", "كيف");
  assert.equal(h.popup.hidden, false);
  await typeText(h, " ", { mobile: true });
  assert.equal(h.editorElement.value, "مرحبا\u00a0كيف ");
  assert.equal(h.requests.length, 2);
});


test("a stale prefix cannot win or displace two identical finished words", async () => {
  const h = typingHarness();
  await typeText(h, "ma");
  h.clock.tick(100);
  await nextTurn();
  await typeText(h, "r7aba mar7aba ");
  await h.answer(0, "ma", "ما");
  assert.equal(h.editorElement.value, "mar7aba mar7aba ");
  await h.answer(1, "mar7aba", "مرحبا");
  assert.equal(h.editorElement.value, "مرحبا مرحبا ");
  assert.equal(h.requests.length, 2);
});


test("editing a queued word cancels it without losing the intact one before it", async () => {
  const h = typingHarness();
  await typeText(h, "mar7aba keef ");
  h.editorElement.value = "mar7aba kef ";
  h.editorElement.setSelectionRange(10, 10);
  h.editorElement.dispatch("input", { inputType: "deleteContentBackward" });
  await nextTurn();
  await h.answer(0, "mar7aba", "مرحبا");
  assert.equal(h.editorElement.value, "مرحبا kef ");
  assert.equal(h.editorElement.selectionStart, 8);
  assert.equal(h.requests.length, 1);
});


test("an explicit literal preference survives replacement earlier in the sentence", async () => {
  const h = typingHarness();
  await typeText(h, "mar7aba NASA");
  h.editorElement.dispatch("keydown", { key: "Escape" });
  await h.answer(0, "mar7aba", "مرحبا");
  await typeText(h, " ");
  assert.equal(h.editorElement.value, "مرحبا NASA ");
  assert.equal(h.requests.length, 1);
});


test("failed or empty responses preserve Latin and let the next word complete", async () => {
  const h = typingHarness();
  await typeText(h, "a b keef ");
  h.requests[0].completion.reject(new Error("offline"));
  await nextTurn();
  h.requests[1].completion.resolve({
    ok: true,
    async json() {
      return { query: "b", visible_count: 0, candidates: [] };
    },
  });
  await nextTurn();
  await h.answer(2, "keef", "كيف");
  assert.equal(h.editorElement.value, "a b كيف ");
});


test("a stalled request cannot leave a backlog of expired words", async () => {
  const h = typingHarness();
  await typeText(h, "mar7aba keef ");
  h.clock.tick(editor.REQUEST_TIMEOUT_MS);
  assert.equal(h.requests[0].options.signal.aborted, true);
  await h.answer(0, "mar7aba", "مرحبا");
  assert.equal(h.editorElement.value, "mar7aba keef ");
  assert.equal(h.requests.length, 1);
  assert.equal(h.elements.get("toast").dataset.state, "error");
  await typeText(h, "7alak ");
  await h.answer(1, "7alak", "حالك");
  assert.equal(h.editorElement.value, "mar7aba keef حالك ");
});


test("cancellation and corrections prevent stale replacement even if fetch ignores abort", async () => {
  for (const cancel of [
    (h) => h.api.close(),
    (h) => h.editorElement.dispatch("blur"),
    (h) => h.editorElement.dispatch("compositionstart"),
    (h) => h.editorElement.dispatch("keydown", { key: "Escape" }),
    (h) => h.editorElement.dispatch("input", { inputType: "historyUndo" }),
    (h) => h.editorElement.setSelectionRange(1, 2),
    (h) => { h.editorElement.value = "HELLO "; },
    (h) => {
      const toggle = h.elements.get("transliteration-toggle");
      toggle.checked = false;
      toggle.dispatch("change");
    },
  ]) {
    const h = typingHarness();
    await typeText(h, "mar7aba ");
    cancel(h);
    const value = h.editorElement.value;
    await h.answer(0, "mar7aba", "مرحبا");
    assert.equal(h.editorElement.value, value, String(cancel));
    assert.equal(h.editorElement.replacementCount, 0);
  }
});


test("tokenAtSelection captures the complete token around the caret", () => {
  assert.deepEqual(
    editor.tokenAtSelection("قبل MARHABA بعد", 8, 8),
    { raw: "MARHABA", normalized: "marhaba", start: 4, end: 11 },
  );
  assert.deepEqual(
    editor.tokenAtSelection("ms’ool", 3, 3),
    { raw: "ms’ool", normalized: "ms'ool", start: 0, end: 6 },
  );
  assert.equal(editor.tokenAtSelection("one two", 1, 2), null);
});


test("sameTokenRange distinguishes identical tokens at different offsets", () => {
  const first = editor.tokenAtSelection("test test", 2, 2);
  const second = editor.tokenAtSelection("test test", 7, 7);

  assert.equal(editor.sameTokenRange(first, first), true);
  assert.equal(editor.sameTokenRange(first, second), false);
});


test("replaceToken replaces the whole range and avoids duplicate separators", () => {
  const value = "hello MARHABA world";
  const context = editor.tokenAtSelection(value, 10, 10);
  assert.deepEqual(
    editor.replaceToken(value, context, "مرحبا", " "),
    {
      value: "hello مرحبا world",
      replacement: "مرحبا",
      caret: 11,
    },
  );

  const finalValue = "say NASA";
  const literal = editor.tokenAtSelection(finalValue, finalValue.length, finalValue.length);
  assert.equal(
    editor.replaceToken(finalValue, literal, literal.raw, " ").value,
    "say NASA ",
  );
});


test("selection navigation wraps and visibility expands deterministically", () => {
  assert.equal(editor.nextSelection(0, -1, 4), 3);
  assert.equal(editor.nextSelection(3, 1, 4), 0);
  assert.equal(editor.visibleLength(9, 3, false), 3);
  assert.equal(editor.visibleLength(9, 3, true), 9);
  assert.throws(() => editor.nextSelection(0, 2, 4), /invalid selection/);
});


test("parseSuggestionResponse validates and freezes the wire payload", () => {
  const payload = {
    query: "marhaba",
    visible_count: 1,
    candidates: [
      { word: "مرحبا", score: 5.5, source: "retrieved" },
      { word: "مرحبة", score: 1.0, source: "generated" },
    ],
  };
  const parsed = editor.parseSuggestionResponse(payload, "marhaba");

  assert.equal(parsed.visibleCount, 1);
  assert.equal(parsed.candidates[0].word, "مرحبا");
  assert.equal(Object.isFrozen(parsed), true);
  assert.equal(Object.isFrozen(parsed.candidates), true);
  assert.equal(Object.isFrozen(parsed.candidates[0]), true);

  assert.throws(
    () => editor.parseSuggestionResponse({ ...payload, query: "other" }, "marhaba"),
    /does not match/,
  );
  assert.throws(
    () => editor.parseSuggestionResponse({ ...payload, visible_count: 3 }, "marhaba"),
    /visible_count/,
  );
  assert.throws(
    () => editor.parseSuggestionResponse({
      ...payload,
      candidates: [{ word: "x", score: Number.NaN, source: "retrieved" }],
    }, "marhaba"),
    /candidate is invalid/,
  );
  assert.throws(
    () => editor.parseSuggestionResponse({
      ...payload,
      candidates: [{ word: "x", score: 1, source: "unknown" }],
    }, "marhaba"),
    /candidate is invalid/,
  );
});


test("Retry-After keeps the server's deadline in seconds or as an HTTP date", () => {
  assert.equal(editor.retryDelay("2"), 2000);
  assert.equal(editor.retryDelay("0"), 0);
  assert.equal(editor.retryDelay("Sun, 06 Nov 1994 08:49:37 GMT"), 0);
  assert.equal(editor.retryDelay(null), 1000);
  assert.equal(editor.retryDelay("nonsense"), 1000);
  assert.equal(editor.retryDelay("12"), 12000);
});


test("putBounded refreshes entries and evicts the oldest key", () => {
  const cache = new Map();
  editor.putBounded(cache, "a", 1, 2);
  editor.putBounded(cache, "b", 2, 2);
  editor.putBounded(cache, "a", 3, 2);
  editor.putBounded(cache, "c", 4, 2);

  assert.deepEqual([...cache], [["a", 3], ["c", 4]]);
});


test("latest request queue never overlaps slow fetches and keeps only newest work", async () => {
  const requests = [];
  let activeFetches = 0;
  let maximumActiveFetches = 0;
  const queue = editor.createLatestRequestQueue(async (query, signal) => {
    const completion = deferred();
    activeFetches += 1;
    maximumActiveFetches = Math.max(maximumActiveFetches, activeFetches);
    requests.push({ completion, query, signal });
    try {
      return await completion.promise;
    } finally {
      activeFetches -= 1;
    }
  });

  queue.submit("a");
  await nextTurn();
  queue.submit("al");
  queue.submit("ala");
  queue.submit("alah");

  assert.deepEqual(requests.map(({ query }) => query), ["a"]);
  assert.equal(requests[0].signal.aborted, false);
  assert.equal(maximumActiveFetches, 1);

  requests[0].completion.resolve();
  await nextTurn();
  assert.deepEqual(requests.map(({ query }) => query), ["a", "alah"]);
  assert.equal(maximumActiveFetches, 1);

  requests[1].completion.resolve();
  await queue.whenIdle();
  assert.equal(activeFetches, 0);
  assert.equal(maximumActiveFetches, 1);
});


test("completed stale fetches remain cacheable while only the latest result activates", async () => {
  const requests = [];
  const cache = new Map();
  const activated = [];
  let currentQuery = "a";
  const queue = editor.createLatestRequestQueue(async (query) => {
    const completion = deferred();
    requests.push({ completion, query });
    const result = await completion.promise;
    cache.set(query, result);
    if (query === currentQuery) activated.push(query);
  });

  queue.submit("a");
  await nextTurn();
  currentQuery = "al";
  queue.submit("al");
  currentQuery = "alahl";
  queue.submit("alahl");

  requests[0].completion.resolve("ا");
  await nextTurn();
  assert.equal(cache.get("a"), "ا");
  assert.deepEqual(activated, []);
  assert.deepEqual(requests.map(({ query }) => query), ["a", "alahl"]);

  requests[1].completion.resolve("الأهل");
  await queue.whenIdle();
  assert.equal(cache.get("alahl"), "الأهل");
  assert.deepEqual(activated, ["alahl"]);
});


test("clearing pending work does not abort the active fetch", async () => {
  const requests = [];
  const queue = editor.createLatestRequestQueue(async (query, signal) => {
    const completion = deferred();
    requests.push({ completion, query, signal });
    await completion.promise;
  });

  queue.submit("a");
  await nextTurn();
  queue.submit("obsolete");
  queue.clearPending();

  assert.equal(requests[0].signal.aborted, false);
  requests[0].completion.resolve();
  await queue.whenIdle();
  assert.deepEqual(requests.map(({ query }) => query), ["a"]);
});


test("cancelling aborts the active fetch and never drains queued work", async () => {
  const requests = [];
  const queue = editor.createLatestRequestQueue((query, signal) => {
    const completion = deferred();
    requests.push({ completion, query, signal });
    signal.addEventListener("abort", () => {
      const error = new Error("aborted");
      error.name = "AbortError";
      completion.reject(error);
    }, { once: true });
    return completion.promise;
  });

  queue.submit("active");
  await nextTurn();
  queue.submit("must-not-run");
  queue.cancel();
  await queue.whenIdle();

  assert.equal(requests[0].signal.aborted, true);
  assert.deepEqual(requests.map(({ query }) => query), ["active"]);
});


test("100 ms trailing debounce collapses a 59 ms typing burst to the final token", async () => {
  const clock = new FakeClock();
  const harness = createEditorHarness({ clock });
  const prefixes = ["a", "al", "ala", "alah", "alahl"];

  for (const [index, prefix] of prefixes.entries()) {
    harness.editorElement.value = prefix;
    harness.editorElement.setSelectionRange(prefix.length, prefix.length);
    harness.api.sync();
    await nextTurn();
    if (index < prefixes.length - 1) clock.tick(59);
  }

  assert.equal(harness.requests.length, 0);
  clock.tick(editor.DEBOUNCE_MS - 1);
  await nextTurn();
  assert.equal(harness.requests.length, 0);

  clock.tick(1);
  await nextTurn();
  assert.equal(harness.requests.length, 1);
  assert.equal(harness.requests[0].url, "/v1/suggest");
  assert.deepEqual(JSON.parse(harness.requests[0].options.body), { query: "alahl" });
  harness.requests[0].completion.resolve(suggestionResponse("alahl", "الأهل"));
  await nextTurn();
});


test("an opened popup stays inert and visible until the latest result replaces it", async () => {
  const harness = createEditorHarness();
  const suggestions = harness.elements.get("suggestions");

  harness.editorElement.value = "a";
  harness.editorElement.setSelectionRange(1, 1);
  harness.api.sync();
  await nextTurn();
  await wait(editor.DEBOUNCE_MS + 10);
  assert.equal(harness.requests.length, 1);
  harness.requests[0].completion.resolve(suggestionResponse("a", "ا"));
  await nextTurn();

  assert.equal(harness.popup.hidden, false);
  assert.match(suggestions.textContent, /ا/);
  assert.equal(harness.popup.getAttribute("aria-busy"), null);

  harness.popup.hiddenHistory = [];
  harness.editorElement.value = "al";
  harness.editorElement.setSelectionRange(2, 2);
  harness.api.sync();
  await nextTurn();

  assert.equal(harness.popup.hidden, false);
  assert.equal(harness.popup.getAttribute("aria-busy"), "true");
  assert.equal(suggestions.getAttribute("aria-busy"), "true");
  assert.equal(harness.editorElement.getAttribute("aria-activedescendant"), null);
  assert.equal(suggestions.children.length, 1);
  assert.equal(suggestions.children[0].className, "suggestion-loading");
  assert.doesNotMatch(suggestions.textContent, /ا/);
  assert.equal(harness.popup.hiddenHistory.includes(true), false);

  let spacePrevented = false;
  harness.editorElement.dispatch("keydown", {
    key: " ",
    code: "Space",
    preventDefault() { spacePrevented = true; },
  });
  let enterPrevented = false;
  harness.editorElement.dispatch("keydown", {
    key: "Enter",
    preventDefault() { enterPrevented = true; },
  });
  suggestions.dispatch("click", { target: suggestions.children[0] });
  assert.equal(spacePrevented, false);
  assert.equal(enterPrevented, false);
  assert.equal(harness.editorElement.replacementCount, 0);

  await wait(editor.DEBOUNCE_MS + 10);
  assert.equal(harness.requests.length, 2);
  harness.requests[1].completion.resolve(suggestionResponse("al", "ال"));
  await nextTurn();

  assert.equal(harness.popup.hidden, false);
  assert.equal(harness.popup.getAttribute("aria-busy"), null);
  assert.equal(suggestions.getAttribute("aria-busy"), null);
  assert.match(suggestions.textContent, /ال/);
  assert.equal(harness.popup.hiddenHistory.includes(true), false);

  harness.popup.hiddenHistory = [];
  harness.editorElement.value = "a";
  harness.editorElement.setSelectionRange(1, 1);
  harness.api.sync();
  await nextTurn();
  assert.equal(harness.requests.length, 2);
  assert.equal(harness.popup.hidden, false);
  assert.equal(harness.popup.getAttribute("aria-busy"), null);
  assert.match(suggestions.textContent, /ا/);
  assert.equal(harness.popup.hiddenHistory.includes(true), false);

  harness.editorElement.value = "";
  harness.editorElement.setSelectionRange(0, 0);
  harness.api.sync();
  await nextTurn();
  assert.equal(harness.popup.hidden, true);
  assert.equal(harness.popup.getAttribute("aria-busy"), null);
});


async function openPrefix() {
  const h = typingHarness();
  await typeText(h, "ma", { delay: 0 });
  h.clock.tick(editor.DEBOUNCE_MS);
  await nextTurn();
  const body = await suggestionResponse("ma", "ما").json();
  body.candidates.push({ word: "مع", score: -6, source: "retrieved" });
  h.requests[0].completion.resolve({ ok: true, json: async () => body });
  await nextTurn();
  return h;
}


test("typing retains the rendered rows without exposing any stale action", async () => {
  const h = await openPrefix();
  const list = h.elements.get("suggestions");
  const more = h.elements.get("show-more");
  const status = h.elements.get("status");
  const timing = status.textContent;
  const rows = [...list.children];
  assert.equal(more.hidden, false);

  await typeText(h, "r", { delay: editor.DEBOUNCE_MS });
  assert.equal(list.children[0], rows[0]);
  assert.equal(list.children[1], rows[1]);
  assert.equal(list.textContent, "ماma");
  assert.equal(status.textContent, timing);
  assert.equal(h.popup.getAttribute("aria-busy"), "true");
  assert.equal(h.editorElement.getAttribute("aria-activedescendant"), null);
  for (const element of [list, more]) {
    assert.equal(element.inert, true);
    assert.equal(element.getAttribute("aria-hidden"), "true");
  }
  for (const row of rows) {
    assert.equal(row.getAttribute("role"), null);
    assert.equal(row.id, "");
    list.dispatch("click", { target: row });
  }
  more.dispatch("click");
  for (const key of ["ArrowDown", " ", "Enter"]) {
    h.editorElement.dispatch("keydown", { key, preventDefault: assert.fail });
  }
  h.editorElement.dispatch("beforeinput", {
    inputType: "insertText", data: " ", preventDefault: assert.fail,
  });
  assert.equal(h.editorElement.value, "mar");
  assert.equal(list.children[0], rows[0]);

  await h.answer(1, "mar", "مر");
  h.clock.tick(1000);
  assert.equal(list.textContent, "مرmar");
  assert.equal(h.popup.getAttribute("aria-busy"), null);
  assert.equal(h.editorElement.getAttribute("aria-activedescendant"), "suggestion-candidate-0");
  assert.equal(list.children[0].getAttribute("role"), "option");
  for (const element of [list, more]) {
    assert.equal(element.inert, false);
    assert.equal(element.getAttribute("aria-hidden"), null);
  }
  list.dispatch("click", { target: rows[0] });
  assert.equal(h.editorElement.value, "mar");
  list.dispatch("click", { target: list.children[0] });
  assert.equal(h.editorElement.value, "مر ");
});


test("further typing and stale replies cannot extend the half-second hold", async () => {
  const h = await openPrefix();
  const list = h.elements.get("suggestions");
  const firstRow = list.children[0];
  await typeText(h, "r7", { delay: 150 });
  await h.answer(1, "mar", "مر");
  h.clock.tick(199);
  assert.equal(list.children[0], firstRow);
  assert.equal(list.inert, true);
  h.clock.tick(1);
  assert.equal(list.textContent, "…");
  assert.equal(h.elements.get("show-more").hidden, true);
  assert.equal(h.popup.getAttribute("aria-busy"), "true");
  await h.answer(2, "mar7", "مرح");
  assert.equal(list.textContent, "مرحmar7");
  assert.equal(list.inert, false);
  assert.equal(h.popup.getAttribute("aria-busy"), null);
});


test("a touch starting during a refresh cannot click the option that arrives under it", async () => {
  const h = await openPrefix();
  await typeText(h, "r", { delay: 120 });
  let prevented = false;
  h.popup.dispatch("touchstart", { preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  h.popup.dispatch("touchstart", { cancelable: false, preventDefault: assert.fail });
  await h.answer(1, "mar", "مر");
  h.popup.dispatch("touchstart", { preventDefault: assert.fail });
  const list = h.elements.get("suggestions");
  list.dispatch("click", { target: list.children[0] });
  assert.equal(h.editorElement.value, "مر ");
});


test("Space during a refresh only converts the new spelling, unless Esc keeps it Latin", async () => {
  for (const escape of [false, true]) {
    const h = await openPrefix();
    await typeText(h, "r7aba", { delay: 45 });
    if (escape) h.editorElement.dispatch("keydown", { key: "Escape" });
    await typeText(h, " ", { mobile: true });
    assert.equal(h.editorElement.value, "mar7aba ");
    if (escape) assert.equal(h.requests.length, 1);
    else await h.answer(1, "mar7aba", "مرحبا");
    h.clock.tick(1000);
    assert.equal(h.editorElement.value, escape ? "mar7aba " : "مرحبا ");
    assert.equal(h.popup.hidden, true);
    assert.equal(h.elements.get("suggestions").textContent, "");
    assert.equal(h.elements.get("status").textContent, "جاهز");
  }
});


test("a cached correction cancels the hold and restores Show more immediately", async () => {
  const h = await openPrefix();
  const field = h.editorElement;
  await typeText(h, "r", { delay: 120 });
  field.value = "ma";
  field.setSelectionRange(2, 2);
  field.dispatch("input", { inputType: "deleteContentBackward" });
  await nextTurn();
  const more = h.elements.get("show-more");
  assert.equal(more.inert, false);
  more.dispatch("click");
  await h.answer(1, "mar", "مر");
  h.clock.tick(1000);
  assert.equal(h.elements.get("suggestions").textContent, "مامعma");
  assert.equal(h.elements.get("status").textContent, "جاهز");
});


test("a different word, composition or failure immediately clears held rows", async () => {
  for (const action of ["replace", "compose", "fail", "disable", "blur"]) {
    const h = await openPrefix();
    await typeText(h, "r", { delay: 120 });
    const list = h.elements.get("suggestions");
    assert.equal(list.inert, true);
    if (action === "replace") {
      h.editorElement.setSelectionRange(0, 3);
      await typeText(h, "k");
    } else if (action === "compose") {
      h.editorElement.dispatch("compositionstart");
    } else if (action === "fail") {
      h.requests[1].completion.reject(new Error("offline"));
    } else if (action === "disable") {
      const toggle = h.elements.get("transliteration-toggle");
      toggle.checked = false;
      toggle.dispatch("change");
    } else {
      h.editorElement.dispatch("blur");
      h.clock.tick(0);
    }
    await nextTurn();
    assert.doesNotMatch(list.textContent, /ما/);
    assert.equal(h.popup.hidden, action !== "replace");
    const status = h.elements.get("status").textContent;
    h.clock.tick(1000);
    assert.equal(h.elements.get("status").textContent, status);
    assert.equal(list.inert, false);
  }
});


test("a taller result stays beside the same line and fits the available space", async () => {
  const h = typingHarness();
  h.doc.defaultView.innerHeight = 480;
  h.editorElement.offsetLeft = 410;
  h.editorElement.offsetTop = 160;
  await typeText(h, "m", { delay: 120 });
  await h.answer(0, "m", "م");
  const { top, left } = h.popup.style;
  assert.equal(top, "198px");
  h.editorElement.offsetLeft -= 15;
  await typeText(h, "a", { delay: 120 });
  h.popup.offsetHeight = 340;
  await h.answer(1, "ma", "ما");
  assert.equal(h.popup.style["--available-height"], "274px");
  assert.equal(h.popup.style.top, top);
  assert.equal(h.popup.style.left, left);
  h.editorElement.offsetTop += 34;
  h.editorElement.dispatch("scroll");
  assert.notEqual(h.popup.style.left, left);
  assert.equal(h.popup.style.top, "232px");
});


test("a taller loading indicator above the caret stays clear of the current line", async () => {
  const h = typingHarness();
  h.doc.defaultView.innerHeight = 330;
  h.editorElement.offsetTop = 200;
  const list = h.elements.get("suggestions");
  // A single Latin option is shorter than the loading placeholder.
  Object.defineProperty(h.popup, "offsetHeight", {
    get() { return list.children[0]?.className === "suggestion-loading" ? 70 : 58; },
  });
  await typeText(h, "zq", { delay: 0 });
  h.clock.tick(editor.DEBOUNCE_MS);
  await nextTurn();
  h.requests[0].completion.resolve({
    ok: true,
    async json() {
      return { query: "zq", visible_count: 0, candidates: [] };
    },
  });
  await nextTurn();
  assert.equal(h.popup.style.top, "138px");
  await typeText(h, "x", { delay: 500 });
  assert.equal(list.textContent, "…");
  assert.equal(h.popup.style.top, "126px");
});


test("a keyboard composing one letter at a time keeps same-word suggestions inert", async () => {
  const h = await openPrefix();
  const field = h.editorElement;
  const list = h.elements.get("suggestions");
  const first = list.children[0];
  h.popup.hiddenHistory = [];
  field.dispatch("compositionstart");
  assert.equal(list.inert, true);
  assert.equal(first.getAttribute("role"), null);
  assert.equal(field.getAttribute("aria-activedescendant"), null);
  field.value = "mar";
  field.setSelectionRange(3, 3);
  field.dispatch("input", { inputType: "insertCompositionText", data: "r", isComposing: true });
  h.api.sync();
  await nextTurn();
  h.clock.tick(150);
  list.dispatch("click", { target: first });
  assert.equal(h.requests.length, 1);
  assert.equal(field.value, "mar");
  assert.equal(list.children[0], first);
  field.dispatch("compositionend", { data: "r" });
  await nextTurn();
  h.clock.tick(editor.DEBOUNCE_MS);
  await nextTurn();
  assert.equal(list.children[0], first);
  assert.equal(list.inert, true);
  await h.answer(1, "mar", "مر");
  assert.equal(h.popup.hiddenHistory.includes(true), false);
  assert.equal(list.inert, false);
  assert.equal(list.children[0].textContent, "مر");
  await typeText(h, " ");
  assert.equal(field.value, "مر ");
});


test("rapidly composed letters share the first edit's hold deadline", async () => {
  const h = await openPrefix();
  const field = h.editorElement;
  const list = h.elements.get("suggestions");
  const first = list.children[0];
  h.popup.hiddenHistory = [];
  for (const ch of "r7aba") {
    field.dispatch("compositionstart");
    field.value += ch;
    field.setSelectionRange(field.value.length, field.value.length);
    field.dispatch("input", { inputType: "insertCompositionText", data: ch, isComposing: true });
    field.dispatch("compositionend", { data: ch });
    await nextTurn();
    h.clock.tick(80);
    assert.equal(list.children[0], first);
    assert.equal(list.inert, true);
  }
  assert.equal(h.popup.hiddenHistory.includes(true), false);
  h.clock.tick(99);
  await nextTurn();
  assert.equal(list.children[0], first);
  h.clock.tick(1);
  assert.equal(list.textContent, "…");
  await h.answer(1, "mar7aba", "مرحبا");
  assert.equal(list.children[0].textContent, "مرحبا");
});


test("the inactive list follows a composed word when an earlier conversion shifts it", async () => {
  const h = await openPrefix();
  const field = h.editorElement;
  field.setSelectionRange(0, field.value.length);
  await typeText(h, "keef ma", { delay: 0 });
  const first = h.elements.get("suggestions").children[0];
  h.popup.hiddenHistory = [];
  for (const ch of "r7") {
    field.dispatch("compositionstart");
    field.value += ch;
    field.setSelectionRange(field.value.length, field.value.length);
    field.dispatch("input", { inputType: "insertCompositionText", data: ch, isComposing: true });
    field.dispatch("compositionend", { data: ch });
    await nextTurn();
    if (ch === "r") await h.answer(1, "keef", "كيف");
    assert.equal(h.elements.get("suggestions").children[0], first);
  }
  assert.equal(field.value, "كيف mar7");
  assert.equal(h.popup.hiddenHistory.includes(true), false);
  await typeText(h, " ");
  await h.answer(2, "mar7", "مرح");
  assert.equal(field.value, "كيف مرح ");
});


test("a long composition closes the held rows and waits for the final token", async () => {
  const h = await openPrefix();
  const field = h.editorElement;
  field.dispatch("compositionstart");
  h.clock.tick(499);
  assert.equal(h.popup.hidden, false);
  h.clock.tick(1);
  assert.equal(h.popup.hidden, true);
  assert.equal(field.getAttribute("aria-expanded"), "false");
  assert.equal(h.elements.get("suggestions").textContent, "");
  assert.equal(h.requests.length, 1);
  field.value = "mar7aba ";
  field.setSelectionRange(8, 8);
  field.dispatch("compositionend", { data: field.value });
  await nextTurn();
  await h.answer(1, "mar7aba", "مرحبا");
  assert.equal(field.value, "مرحبا ");
});


test("unrelated composition edits and selections immediately drop the old menu", async () => {
  for (const action of ["selection", "move", "replace", "separator"]) {
    const h = await openPrefix();
    const field = h.editorElement;
    if (action === "selection") field.setSelectionRange(0, 2);
    field.dispatch("compositionstart");
    if (action === "move") {
      field.setSelectionRange(0, 0);
      h.api.sync();
    } else if (action !== "selection") {
      field.value = action === "replace" ? "ke" : "ma ";
      field.setSelectionRange(field.value.length, field.value.length);
      field.dispatch("input", { inputType: "insertCompositionText", isComposing: true });
    }
    await nextTurn();
    assert.equal(h.popup.hidden, true, action);
    assert.equal(field.replacementCount, 0);
  }
});


test("a new composition defers earlier words without mutating the live IME range", async () => {
  for (const duringComposition of [true, false]) {
    const h = typingHarness();
    const field = h.editorElement;
    await typeText(h, "mar7aba ", { mobile: true });
    field.dispatch("compositionstart");
    field.value += "keef";
    field.setSelectionRange(field.value.length, field.value.length);
    field.dispatch("input", {
      inputType: "insertCompositionText", data: "keef", isComposing: true,
    });
    if (duringComposition) await h.answer(0, "mar7aba", "مرحبا");
    assert.equal(field.value, "mar7aba keef");
    assert.equal(field.replacementCount, 0);
    assert.equal(h.requests[0].options.signal.aborted, false);
    field.dispatch("compositionend", { data: "keef" });
    await nextTurn();
    await typeText(h, " ", { mobile: true });
    if (!duringComposition) await h.answer(0, "mar7aba", "مرحبا");
    await h.answer(1, "keef", "كيف");
    assert.equal(field.value, "مرحبا كيف ");
    assert.equal(field.selectionStart, field.value.length);
    assert.equal(h.requests.length, 2);
  }
});


test("composing over a queued word cancels its replacement", async () => {
  const h = typingHarness();
  await typeText(h, "mar7aba ");
  const field = h.editorElement;
  field.setSelectionRange(0, 7);
  field.dispatch("compositionstart");
  field.value = "مرحبا ";
  field.setSelectionRange(5, 5);
  await h.answer(0, "mar7aba", "مرحبة");
  field.dispatch("compositionend", { data: "مرحبا" });
  await nextTurn();
  assert.equal(field.value, "مرحبا ");
  assert.equal(field.replacementCount, 0);
});


test("a ready reply can wait through a long composition but still expires at 30 seconds", async () => {
  for (const [pause, expected] of [[9000, "مرحبا keef"], [30000, "mar7aba keef"]]) {
    const h = typingHarness();
    const field = h.editorElement;
    await typeText(h, "mar7aba ", { mobile: true, delay: 0 });
    field.dispatch("compositionstart");
    field.value += "keef";
    field.setSelectionRange(field.value.length, field.value.length);
    await h.answer(0, "mar7aba", "مرحبا");
    h.clock.tick(pause);
    assert.equal(field.value, "mar7aba keef");
    field.dispatch("compositionend", { data: "keef" });
    await nextTurn();
    assert.equal(field.value, expected);
    assert.equal(field.selectionStart, expected.length);
    assert.equal(h.requests.length, 1);
  }
});


test("correction and Space in one task use the edited word", async () => {
  for (const direction of ["deleteContentBackward", "deleteContentForward"]) {
    const h = typingHarness();
    const field = h.editorElement;
    await typeText(h, "keeff");
    field.value = "keef";
    field.setSelectionRange(4, 4);
    field.dispatch("input", { inputType: direction });
    field.value += " ";
    field.setSelectionRange(5, 5);
    field.dispatch("input", { inputType: "insertText", data: " " });
    await nextTurn();
    await h.answer(0, "keef", "كيف");
    assert.equal(field.value, "كيف ");
  }
});


test("show more keeps focus and preserves a pending earlier word", async () => {
  const h = typingHarness();
  const field = h.editorElement;
  await typeText(h, "walkitab");
  h.clock.tick(100);
  await nextTurn();
  const body = await suggestionResponse("walkitab", "والكتاب").json();
  body.candidates.push({ word: "والكاتب", score: -6, source: "retrieved" });
  h.requests[0].completion.resolve({ ok: true, json: async () => body });
  await nextTurn();
  field.setSelectionRange(0, field.value.length);
  await typeText(h, "mar7aba walkitab");
  const more = h.elements.get("show-more");
  assert.equal(more.hidden, false);
  let prevented = false;
  more.dispatch("mousedown", { preventDefault() { prevented = true; } });
  if (!prevented) field.dispatch("blur");
  more.dispatch("click");
  assert.equal(more.hidden, true);
  await h.answer(1, "mar7aba", "مرحبا");
  assert.equal(field.value, "مرحبا walkitab");
  const list = h.elements.get("suggestions");
  list.dispatch("click", { target: list.children[1] });
  assert.equal(field.value, "مرحبا والكاتب ");
});


test("a final letter and Space in one task use the full token, never a stale prefix", async () => {
  const h = typingHarness();
  await typeText(h, "mar7ab");
  const field = h.editorElement;
  for (const data of ["a", " "]) {
    field.value += data;
    field.setSelectionRange(field.value.length, field.value.length);
    field.dispatch("input", { inputType: "insertText", data });
  }
  await nextTurn();
  await h.answer(0, "mar7aba", "مرحبا");
  assert.equal(field.value, "مرحبا ");
});


for (const [mode, composition] of [
  ["non-cancelable Space", null],
  ["a separate Space composition", " "],
  ["repeating the whole word with Space", "mar7aba "],
]) {
  test(`${mode} honors the selected suggestion and literal option`, async () => {
    for (const [moves, expected] of [[0, "مرحبا "], [1, "مرحبة "], [2, "mar7aba "]]) {
      const h = typingHarness();
      const field = h.editorElement;
      await typeText(h, "mar7aba");
      h.clock.tick(100);
      await nextTurn();
      const body = await suggestionResponse("mar7aba", "مرحبا").json();
      body.candidates.push({ word: "مرحبة", score: 0, source: "retrieved" });
      h.requests[0].completion.resolve({ ok: true, json: async () => body });
      await nextTurn();
      for (let i = 0; i < moves; i++) field.dispatch("keydown", { key: "ArrowDown" });
      const edit = {
        inputType: composition ? "insertCompositionText" : "insertText",
        data: composition || " ",
        cancelable: false,
      };
      if (composition) field.dispatch("compositionstart");
      field.dispatch("beforeinput", edit);
      field.value += " ";
      field.setSelectionRange(8, 8);
      if (composition) field.dispatch("compositionend", { data: composition });
      field.dispatch("input", edit);
      await nextTurn();
      assert.equal(field.value, expected);
      assert.equal(h.requests.length, 1);
    }
  });
}


test("pressing a suggestion keeps focus until the click commits it", async () => {
  const h = typingHarness();
  await typeText(h, "inshallah");
  h.clock.tick(100);
  await nextTurn();
  await h.answer(0, "inshallah", "إن شاء الله");
  const list = h.elements.get("suggestions");
  const target = list.children[0];
  let prevented = false;
  list.dispatch("mousedown", { target, preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  list.dispatch("click", { target });
  await nextTurn();
  assert.equal(h.editorElement.value, "إن شاء الله ");
  assert.equal(h.editorElement.replacementCount, 1);
});


test("a slow queue keeps converting while individual requests make progress", async () => {
  const h = typingHarness();
  await typeText(h, "mar7aba keef 7alak ");
  for (const [i, query, word] of [[0, "mar7aba", "مرحبا"], [1, "keef", "كيف"], [2, "7alak", "حالك"]]) {
    h.clock.tick(3000);
    await h.answer(i, query, word);
  }
  assert.equal(h.editorElement.value, "مرحبا كيف حالك ");
});


test("composition can commit Space either with the word or immediately after it", async () => {
  for (const combined of [true, false]) {
    const h = typingHarness();
    const field = h.editorElement;
    field.dispatch("compositionstart");
    field.value = combined ? "keef " : "keef";
    field.setSelectionRange(field.value.length, field.value.length);
    field.dispatch("compositionend", { data: field.value });
    if (!combined) {
      field.value += " ";
      field.setSelectionRange(5, 5);
      field.dispatch("input", { inputType: "insertText", data: " " });
    }
    await nextTurn();
    await h.answer(0, "keef", "كيف");
    assert.equal(field.value, "كيف ");
    assert.equal(field.replacementCount, 1);
  }
});


test("a mid-word split must not promote a partial word from the same task", async () => {
  const h = typingHarness();
  const field = h.editorElement;
  field.value = "mar7aba";
  field.setSelectionRange(3, 3);
  field.dispatch("input", { inputType: "insertText", data: "r" });
  field.value = "mar 7aba";
  field.setSelectionRange(4, 4);
  field.dispatch("input", { inputType: "insertText", data: " " });
  await nextTurn();
  assert.equal(h.requests.length, 0);
  assert.equal(field.value, "mar 7aba");
});


test("steady progress cannot keep rewriting text that is 30 seconds old", async () => {
  const h = typingHarness();
  await typeText(h, "a b c d e f g ", { delay: 0 });
  for (const [i, query] of Array.from("abcdef").entries()) {
    h.clock.tick(5000);
    await h.answer(i, query, "ع");
  }
  assert.equal(h.editorElement.value, "ع ع ع ع ع f g ");
  assert.equal(h.requests.length, 6);
});


test("duplicate IME notifications cannot queue a finished range twice", async () => {
  const h = typingHarness();
  const field = h.editorElement;
  field.dispatch("compositionstart");
  field.value = "mar7aba ";
  field.setSelectionRange(8, 8);
  field.dispatch("compositionend", { data: field.value });
  field.dispatch("input", { inputType: "insertText", data: " " });
  await nextTurn();
  await h.answer(0, "mar7aba", "مرحبا");
  assert.equal(field.replacementCount, 1);
  assert.equal(field.value, "مرحبا ");
});


test("native edits cover both immediate and delayed choices with one input per replacement", async () => {
  const h = typingHarness();
  const field = h.editorElement;
  const events = [];
  const edits = [];
  field.addEventListener("input", (event) => {
    if (event.data?.includes("مرحبا")) events.push(event.data);
  });
  h.doc.execCommand = (name, ui, text) => {
    assert.equal(name, "insertText");
    assert.equal(ui, false);
    edits.push(field.value.slice(field.selectionStart, field.selectionEnd));
    field.setRangeText(text, field.selectionStart, field.selectionEnd);
    field.dispatch("input", { inputType: "insertText", data: text });
    return false; // Some browsers report failure even when they applied the edit.
  };
  await typeText(h, "mar7aba mar");
  await h.answer(0, "mar7aba", "مرحبا");
  await typeText(h, "7aba ");
  assert.deepEqual(edits, ["mar7aba", "mar7aba"]);
  assert.deepEqual(events, ["مرحبا", "مرحبا "]);
  assert.equal(field.value, "مرحبا مرحبا ");
  assert.equal(field.selectionStart, field.value.length);
  assert.equal(field.replacementCount, 2);
  assert.equal(h.requests.length, 1);
});


test("a rejected native edit falls back without duplicating or losing surrounding text", async () => {
  for (const rejected of [() => false, () => { throw new Error("unsupported"); }]) {
    const h = typingHarness();
    h.doc.execCommand = rejected;
    await typeText(h, "keef next");
    await h.answer(0, "keef", "كيف");
    assert.equal(h.editorElement.value, "كيف next");
    assert.equal(h.editorElement.selectionStart, h.editorElement.value.length);
    assert.equal(h.editorElement.replacementCount, 1);
  }
});


test("delayed Space reuses existing separators only while still beside them", async () => {
  for (const suffix of [" بعد", "، بعد", "\nبعد"]) {
    const h = typingHarness();
    const field = h.editorElement;
    field.value = "قبل " + suffix;
    field.setSelectionRange(4, 4);
    await typeText(h, "keef ");
    await h.answer(0, "keef", "كيف");
    assert.equal(field.value, "قبل كيف" + suffix);
    assert.equal(field.selectionStart, "قبل كيف".length);
  }

  const h = typingHarness();
  const field = h.editorElement;
  field.value = "قبل  بعد";
  field.setSelectionRange(4, 4);
  await typeText(h, "keef 7alak ");
  await h.answer(0, "keef", "كيف");
  assert.equal(field.value, "قبل كيف 7alak  بعد");
  await h.answer(1, "7alak", "حالك");
  assert.equal(field.value, "قبل كيف حالك بعد");
  assert.equal(field.selectionStart, "قبل كيف حالك".length);
});


test("a second Space typed deliberately during lookup survives", async () => {
  const h = typingHarness();
  await typeText(h, "keef  ");
  await h.answer(0, "keef", "كيف");
  assert.equal(h.editorElement.value, "كيف  ");
  assert.equal(h.editorElement.selectionStart, "كيف  ".length);
});


function limited(seconds = 1) {
  return {
    ok: false,
    status: 429,
    headers: { get: (name) => name === "Retry-After" ? String(seconds) : null },
  };
}


test("only a finished word retries and waits for Retry-After", async () => {
  const h = typingHarness();
  await typeText(h, "keef", { delay: 0 });
  h.clock.tick(100);
  await nextTurn();
  await typeText(h, " ", { delay: 0 });
  h.requests[0].completion.resolve(limited(2));
  await nextTurn();
  await typeText(h, "7alak ", { delay: 0 });
  h.clock.tick(1999);
  await nextTurn();
  assert.equal(h.requests.length, 1);
  h.clock.tick(1);
  await nextTurn();
  await h.answer(1, "keef", "كيف");
  await h.answer(2, "7alak", "حالك");
  assert.equal(h.editorElement.value, "كيف حالك ");
  assert.equal(h.requests.length, 3);
});


test("a second 429 keeps the original and the next word can still convert", async () => {
  const h = typingHarness();
  await typeText(h, "keef 7alak ");
  for (let i = 0; i < 2; i += 1) {
    h.requests[i].completion.resolve(limited());
    await nextTurn();
    h.clock.tick(1000);
    await nextTurn();
  }
  assert.equal(h.requests.length, 3);
  assert.equal(h.elements.get("toast").dataset.state, "error");
  await h.answer(2, "7alak", "حالك");
  assert.equal(h.editorElement.value, "keef حالك ");
});


test("retry never follows an edit, blur, Escape, or disabled conversion", async () => {
  for (const cancel of [
    (h) => {
      h.editorElement.value = "kief ";
      h.editorElement.dispatch("input", { inputType: "insertReplacementText" });
    },
    (h) => h.editorElement.dispatch("blur"),
    (h) => h.editorElement.dispatch("keydown", { key: "Escape" }),
    (h) => {
      const toggle = h.elements.get("transliteration-toggle");
      toggle.checked = false;
      toggle.dispatch("change");
    },
  ]) {
    const h = typingHarness();
    await typeText(h, "keef ");
    h.requests[0].completion.resolve(limited());
    await nextTurn();
    cancel(h);
    const expected = h.editorElement.value;
    h.clock.tick(1500);
    await nextTurn();
    assert.equal(h.requests.length, 1);
    assert.equal(h.editorElement.value, expected);
  }
});


test("a long retry delay cannot outlive the request timeout", async () => {
  const h = typingHarness();
  await typeText(h, "keef ");
  h.requests[0].completion.resolve(limited(12));
  await nextTurn();
  h.clock.tick(12000);
  await nextTurn();
  assert.equal(h.editorElement.value, "keef ");
  assert.equal(h.requests.length, 1);
  assert.equal(h.elements.get("toast").dataset.state, "error");
});


test("a rate-limited preview waits for Space and reuses the original deadline", async () => {
  for (const mobile of [false, true]) {
    const h = typingHarness();
    await typeText(h, "keef", { delay: 0 });
    h.clock.tick(100);
    await nextTurn();
    h.requests[0].completion.resolve(limited());
    await nextTurn();
    assert.equal(h.popup.hidden, true);
    assert.notEqual(h.elements.get("status").dataset.state, "error");
    h.clock.tick(40);
    await typeText(h, " 7alak ", { mobile, delay: 0 });
    h.clock.tick(959);
    await nextTurn();
    assert.equal(h.requests.length, 1);
    h.clock.tick(1);
    await nextTurn();
    await h.answer(1, "keef", "كيف");
    await h.answer(2, "7alak", "حالك");
    assert.equal(h.editorElement.value, "كيف حالك ");
    assert.equal(h.requests.length, 3);
  }
});


test("a long preview delay is never shortened to retry before the server allows", async () => {
  const h = typingHarness();
  await typeText(h, "keef");
  h.clock.tick(100);
  await nextTurn();
  h.requests[0].completion.resolve(limited(12));
  await nextTurn();
  h.clock.tick(5000);
  await typeText(h, " ", { delay: 0 });
  h.clock.tick(6999);
  await nextTurn();
  assert.equal(h.requests.length, 1);
  h.clock.tick(1);
  await nextTurn();
  await h.answer(1, "keef", "كيف");
  assert.equal(h.editorElement.value, "كيف ");
});


test("a preview 429 gets no automatic retry and at most one attempt after Space", async () => {
  const h = typingHarness();
  await typeText(h, "keef");
  h.clock.tick(100);
  await nextTurn();
  h.requests[0].completion.resolve(limited());
  await nextTurn();
  h.clock.tick(1100);
  await nextTurn();
  assert.equal(h.requests.length, 1);
  assert.equal(h.editorElement.value, "keef");
  await typeText(h, " ", { delay: 0 });
  assert.equal(h.requests.length, 2);
  h.requests[1].completion.resolve(limited());
  await nextTurn();
  h.clock.tick(1500);
  await nextTurn();
  assert.equal(h.requests.length, 2);
  assert.equal(h.elements.get("toast").dataset.state, "error");
  assert.equal(h.editorElement.value, "keef ");
});


test("correcting a rate-limited word immediately releases the next lookup", async () => {
  const h = typingHarness();
  await typeText(h, "keef ");
  h.requests[0].completion.resolve(limited(3));
  await nextTurn();
  const field = h.editorElement;
  field.value = "kief ";
  field.dispatch("input", { inputType: "insertReplacementText" });
  await typeText(h, "7alak ", { delay: 0 });
  await h.answer(1, "7alak", "حالك");
  h.clock.tick(3000);
  await nextTurn();
  assert.equal(h.requests.length, 2);
  assert.equal(field.value, "kief حالك ");
});


test("Escape after a rate-limited preview still preserves the Latin spelling", async () => {
  const h = typingHarness();
  await typeText(h, "keef");
  h.clock.tick(100);
  await nextTurn();
  h.requests[0].completion.resolve(limited());
  await nextTurn();
  h.editorElement.dispatch("keydown", { key: "Escape" });
  await typeText(h, " ");
  h.clock.tick(2000);
  await nextTurn();
  assert.equal(h.requests.length, 1);
  assert.equal(h.editorElement.value, "keef ");
});


test("only a settled suggestion is announced with its count", async () => {
  const h = await openPrefix();
  const live = h.elements.get("announcer");
  h.clock.tick(499);
  await nextTurn();
  assert.equal(live.textContent, "");
  h.clock.tick(1);
  await nextTurn();
  assert.equal(live.textContent, "ما، عدد الاقتراحات 2");
  await typeText(h, "r", { delay: 120 });
  await h.answer(1, "mar", "مر");
  await typeText(h, "7", { delay: 120 });
  h.clock.tick(500);
  await nextTurn();
  assert.equal(live.textContent, "");
});


test("arrow selection is immediate and cancels the first-choice announcement", async () => {
  const h = await openPrefix();
  const live = h.elements.get("announcer");
  h.editorElement.dispatch("keydown", { key: "ArrowDown" });
  await nextTurn();
  assert.equal(live.textContent, "مع");
  h.clock.tick(600);
  await nextTurn();
  assert.equal(live.textContent, "مع");
  h.api.close();
  h.clock.tick(600);
  await nextTurn();
  assert.equal(live.textContent, "");
});


test("a composition that starts mid-word dismisses even before any input", async () => {
  const h = typingHarness();
  await typeText(h, "keef");
  h.editorElement.setSelectionRange(2, 2);
  h.api.sync();
  await nextTurn();
  h.clock.tick(100);
  await nextTurn();
  await h.answer(0, "keef", "كيف");
  assert.equal(h.popup.hidden, false);
  h.editorElement.dispatch("compositionstart");
  assert.equal(h.popup.hidden, true);
});
