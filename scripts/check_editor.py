"""Exercise the installed editor, API reference and real API at desktop and phone sizes."""

import json
import shlex
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from waitress import create_server

from yoomly import Yoomly
from yoomly.serve import Application

WORDS = "mar7aba keef 7alak biddi ms2ool nroo7 walkitab inshallah baddi bitroo7 "
EXPECTED = "مرحبا كيف حالك بدي مسؤول نروح والكتاب إن شاء الله بدي بتروح "
ENDPOINT = "**/v1/suggest"
SOURCE = "https://github.com/ieasybooks/yoom.ly"


def fits(page):
    assert page.evaluate(
        """() => document.documentElement.scrollWidth <= innerWidth
          && !window.scrollX && !window.scrollY"""
    )


def check_footer(page, english=False):
    footer = page.locator("footer")
    expect(footer).to_be_visible()
    expect(footer.locator("svg")).to_have_attribute("aria-hidden", "true")
    expect(footer.locator("span")).to_have_text(
        "A project by" if english else "من مشاريع"
    )
    credit = footer.locator("a")
    expect(credit).to_have_text("iEasyBooks" if english else "الكتب الميسّرة")
    expect(credit).to_have_attribute("href", "https://ieasybooks.com/")
    expect(credit).to_have_attribute("target", "_blank")
    assert footer.evaluate("""footer => {
        const icon = footer.querySelector("svg").getBoundingClientRect();
        const link = footer.querySelector("a").getBoundingClientRect();
        const rtl = document.documentElement.dir === "rtl";
        const start = rtl ? link.left : icon.left;
        const end = rtl ? icon.right : link.right;
        return start < end && Math.abs((start + end) / 2 - innerWidth / 2) < 1
            && footer.getBoundingClientRect().bottom <= innerHeight + 1;
    }""")


def check_settings(page, press):
    root = page.locator("html")
    expect(page.locator("h1")).to_have_text("يُملي")
    expect(root).to_have_attribute("lang", "ar")
    check_footer(page)
    expect(root).to_have_attribute("data-scheme", "light")
    theme = page.locator('meta[name="theme-color"]')
    expect(theme).to_have_attribute("content", "#f8f5ee")
    page.emulate_media(color_scheme="dark")
    expect(root).to_have_attribute("data-scheme", "dark")
    expect(theme).to_have_attribute("content", "#191916")
    press("#appearance summary")
    press('[data-theme="light"]')
    press("#language")
    page.reload()
    expect(root).to_have_attribute("lang", "en")
    check_footer(page, english=True)
    expect(theme).to_have_attribute("content", "#f8f5ee")
    expect(root).to_have_attribute("data-scheme", "light")
    expect(page.locator("h1")).to_have_text("Yoom.ly")
    expect(page.locator("#editor")).to_have_attribute("dir", "rtl")
    press("#appearance summary")
    press('[data-theme="system"]')
    expect(root).to_have_attribute("data-scheme", "dark")
    fits(page)
    if page.viewport_size["width"] == 390:
        for width in (320, 375, 390):
            page.set_viewport_size({"width": width, "height": 540})
            fits(page)
            check_footer(page, english=True)
            assert page.locator(".toolbar").evaluate(
                "bar => bar.scrollWidth <= bar.clientWidth"
            )
    else:
        page.set_viewport_size({"width": 701, "height": 600})
        fits(page)
        check_footer(page, english=True)
        page.set_viewport_size({"width": 1280, "height": 800})
    press(".help-button")
    expect(page.locator(".feedback")).to_contain_text("public")
    expect(page.locator(".feedback a")).to_have_attribute(
        "href",
        "https://github.com/ieasybooks/yoom.ly/issues/new?template=suggestion.yml",
    )
    press("#help [data-close]")


def check_typing(page, press):
    editor = page.locator("#editor")
    first = page.locator("#suggestion-candidate-0")
    before = editor.bounding_box()
    press('[data-example="keef"]')
    expect(first).to_have_text("كيف")
    if page.viewport_size["width"] == 390:
        expect(page.locator("footer")).to_be_hidden()
        active = editor.bounding_box()
        assert active["y"] == before["y"] and active["height"] > before["height"]
    else:
        check_footer(page, english=True)
    expect(page.locator("#announcer")).to_have_text("كيف, 9 suggestions")
    editor.press("ArrowDown")
    expect(page.locator("#announcer")).to_have_text("قيف")
    editor.press("Enter")
    expect(editor).to_have_value("قيف")
    editor.press("Control+z")
    expect(editor).to_have_value("keef")
    editor.evaluate("el => el.setSelectionRange(4, 4)")
    expect(first).to_have_text("كيف")
    editor.press("Escape")
    editor.press("Space")
    expect(editor).to_have_value("keef ")
    editor.press_sequentially("keef")
    press("#show-more")
    expect(page.locator("[role=option]")).to_have_count(10)
    press("#suggestion-candidate-1")
    expect(editor).to_have_value("keef قيف ")
    editor.press_sequentially("KEEF")
    press("#suggestion-literal")
    expect(editor).to_have_value("keef قيف KEEF ")
    press("#transliteration-toggle")
    editor.press_sequentially("Latin ")
    expect(editor).to_have_value("keef قيف KEEF Latin ")
    press("#transliteration-toggle")
    press("#copy")
    expect(page.locator("#toast")).to_have_text("Copied")
    press("#clear")
    press("#clear-dialog [data-close]")
    expect(editor).to_have_value("keef قيف KEEF Latin ")
    press("#clear")
    press("#confirm-clear")
    expect(editor).to_have_value("")
    press("#language")
    for text in (WORDS, WORDS.upper(), WORDS.title()):
        editor.fill("")
        editor.press_sequentially(text)
        expect(editor).to_have_value(EXPECTED)
    fits(page)


def check_waiting(page, press):
    """Hold one real HTTP request so a pointer lands on the previous spelling."""
    page.reload()
    editor = page.locator("#editor")
    popup = page.locator("#suggestion-popup")
    editor.press_sequentially("kee")
    expect(page.locator("#suggestion-candidate-0")).to_have_text("كي")
    before = popup.bounding_box()
    pending = []
    page.route(ENDPOINT, pending.append, times=1)
    with page.expect_request(ENDPOINT) as request:
        editor.press("f")
    assert request.value.method == "POST"
    assert request.value.post_data_json == {"query": "keef"}
    expect(popup).to_have_attribute("aria-busy", "true")
    expect(page.locator("#suggestions")).to_have_attribute("aria-hidden", "true")
    expect(page.locator(".suggestion-option").first).to_have_text("كي")
    assert popup.bounding_box() == before
    press(popup)
    expect(editor).to_have_value("keef")
    expect(editor).to_be_focused()
    editor.press("Space")
    pending.pop().continue_()
    expect(editor).to_have_value("كيف ")
    fits(page)


def check_recovery(page):
    page.reload()
    attempts = []

    def respond(route):
        query = route.request.post_data_json["query"]
        attempts.append(query)
        if query == "keef" and attempts.count(query) == 1:
            route.fulfill(status=429, headers={"Retry-After": "1"})
        elif query == "biddi":
            route.fulfill(status=503)
        else:
            route.continue_()

    page.route(ENDPOINT, respond)
    editor = page.locator("#editor")
    editor.press_sequentially("keef")
    # A preview can be rate-limited just before the user finishes the word.
    expect(page.locator("#editor-wrap")).to_have_attribute("data-phase", "idle")
    assert attempts.count("keef") == 1
    editor.press_sequentially(" biddi ")
    expect(page.locator("#toast")).to_have_text("بقيت الكلمة كما كتبتها.")
    expect(editor).to_have_value("كيف biddi ")
    editor.press_sequentially("7alak ")
    expect(editor).to_have_value("كيف biddi حالك ")
    assert attempts.count("keef") == 2 and attempts.count("biddi") == 1
    page.unroute(ENDPOINT, respond)


def check_menu(page):
    page.reload()
    editor = page.locator("#editor")
    popup = page.locator("#suggestion-popup")
    editor.fill("نص عربي " * 20 + "keef")
    expect(page.locator("#suggestion-candidate-0")).to_have_text("كيف")
    assert page.locator("#suggestion-candidate-0").bounding_box()["height"] >= 44
    for width, height in [(390, 350), (740, 285), (320, 540)]:
        page.set_viewport_size({"width": width, "height": height})
        editor.press("ArrowUp")
        expect(page.locator("#suggestion-literal")).to_have_attribute(
            "aria-selected", "true"
        )
        assert popup.evaluate("""box => {
          const r = box.getBoundingClientRect();
          return r.bottom <= innerHeight && r.top >= 0 && r.x >= 0 && r.right <= innerWidth;
        }""")
        editor.press("ArrowDown")
        for _ in range(8):
            editor.press("ArrowDown")
        assert popup.evaluate("box => box.scrollTop > 0")
        editor.press("ArrowDown")
        editor.press("ArrowDown")
        fits(page)


def check_api_reference(page, press, url, touch):
    page.reload()
    editor = page.locator("#editor")
    editor.fill("")
    editor.press_sequentially("keef")
    expect(page.locator("#suggestion-candidate-0")).to_have_text("كيف")
    editor.press("Enter")
    expect(editor).to_have_value("كيف")
    editor.evaluate("el => el.setSelectionRange(1, 2)")
    header_api = page.locator('.masthead a[href="#api"]')
    if touch:
        expect(header_api).to_be_hidden()
        press('[data-open="menu"]')
        expect(page.locator(f'#menu a[href="{SOURCE}"]')).to_be_visible()
        press('#menu a[href="#api"]')
    else:
        press(header_api)
    expect(header_api).to_be_hidden()
    source = page.locator(".api-links a", has_text="GitHub")
    expect(source).to_have_attribute("href", SOURCE)
    expect(source).to_have_attribute("target", "_blank")
    expect(source).to_be_visible()
    expect(page).to_have_url(url + "#api")
    expect(page.locator("#menu")).to_be_hidden()
    expect(editor).to_be_hidden()
    expect(page.locator("#api-title")).to_have_text("واجهة برمجة التطبيقات")
    fits(page)
    press("#language")
    expect(page).to_have_title("Yoom.ly — API reference")
    expect(page.locator("#api-title")).to_have_text("API reference")
    fits(page)

    # Capture both copy actions without requiring clipboard read permissions.
    page.evaluate("""() => {
      window.copies = [];
      Object.defineProperty(navigator, "clipboard", {
        value: {writeText: async text => window.copies.push(text)}
      });
    }""")
    press('[data-copy="api-request"]')
    press('[data-copy="api-response"]')
    request, response = page.evaluate("window.copies")
    *command, body, endpoint = shlex.split(request.replace("\\\n", ""))
    assert command == ["curl", "-H", "Content-Type: application/json", "-d"]
    assert endpoint == url + "v1/suggest"
    assert json.loads(body) == {"query": "keef", "limit": 1}
    actual = page.request.post(endpoint, data=json.loads(body)).json()
    example = json.loads(response)
    score = actual["candidates"][0].pop("score")
    assert abs(score - example["candidates"][0].pop("score")) < 1e-13
    assert actual == example

    page.go_back()
    expect(editor).to_be_focused()
    if not touch:
        expect(header_api).to_have_text("API reference")
        expect(header_api).to_be_visible()
    expect(editor).to_have_value("كيف")
    assert editor.evaluate("el => [el.selectionStart, el.selectionEnd]") == [1, 2]
    page.go_forward()
    expect(page.locator("#api")).to_be_visible()
    press(".api-back")
    expect(editor).to_be_focused()
    editor.press("Control+z")
    expect(editor).to_have_value("keef")

    page.goto(url + "#api")
    page.reload()
    expect(page).to_have_title("Yoom.ly — API reference")
    expect(page.locator("#api")).to_be_visible()
    expect(editor).to_be_hidden()
    fits(page)


def check_pwa(browser, url):
    page = browser.new_page(viewport={"width": 390, "height": 720}, has_touch=True)
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", errors.append)
    page.goto(url)
    page.evaluate("""async () => {
      const workers = navigator.serviceWorker;
      if (workers.controller) return;
      await new Promise((resolve, reject) => {
        workers.addEventListener("controllerchange", () => resolve(), {once: true});
        setTimeout(() => reject(Error("Worker did not take control")), 10000);
      });
    }""")
    assert (
        page.evaluate("navigator.serviceWorker.controller.scriptURL") == url + "sw.js"
    )
    if browser.browser_type.name == "chromium":
        session = page.context.new_cdp_session(page)
        session.send("Page.enable")
        assert not session.send("Page.getAppManifest")["errors"]
        assert not session.send("Page.getInstallabilityErrors")["installabilityErrors"]

    status = page.locator("#status")
    editor = page.locator("#editor")
    editor.press_sequentially("keef ")
    expect(editor).to_have_value("كيف ")
    page.context.set_offline(True)
    expect(status).to_contain_text("دون اتصال")
    editor.press_sequentially("keef ")
    expect(editor).to_have_value("كيف keef ")

    # Reopen from a shared URL without storing the tracking query in the cache.
    response = page.goto(url + "?source=shared#api")
    assert response.ok and response.from_service_worker
    expect(page.locator("#api")).to_be_visible()
    page.locator(".api-back").tap()
    expect(editor).to_have_value("")
    expect(status).to_contain_text("دون اتصال")
    page.locator("#language").tap()
    expect(status).to_have_text("Offline · suggestions paused")
    editor.press_sequentially("keef ")
    page.locator("#copy").tap()
    expect(page.locator("#toast")).to_have_text("Copied")
    expect(editor).to_have_value("keef ")
    page.context.set_offline(False)
    editor.press_sequentially("7alak ")
    expect(editor).to_have_value("keef حالك ")
    expect(status).to_be_hidden()
    paths = page.evaluate("""async () => {
      const names = await caches.keys();
      const cache = await caches.open(names.find(n => n.startsWith("yoomly-shell-")));
      return (await cache.keys()).map(request => request.url);
    }""")
    assert url in paths and url + "static/naskh.woff2" in paths
    assert all(
        "?" not in path
        and (
            path in (url, url + "manifest.webmanifest")
            or path.startswith(url + "static/")
        )
        for path in paths
    )
    assert not errors, errors
    page.close()
    print(browser.browser_type.name, "install and offline checks passed", flush=True)


def exercise(browser, url, touch):
    # Keep mocked delays and 429s visible to Playwright's request routing.
    # The install and offline tests use a separate context with a real worker.
    page = browser.new_page(
        service_workers="block",
        viewport={"width": 390, "height": 540}
        if touch
        else {"width": 1280, "height": 800},
        has_touch=touch,
        color_scheme="light",
    )
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", errors.append)

    def press(target):
        locator = page.locator(target) if isinstance(target, str) else target
        if touch:
            locator.tap()
        else:
            locator.click()

    page.goto(url)
    page.evaluate("document.fonts.ready")
    assert page.evaluate("""() => document.fonts.check("24px Naskh", "كيف")""")
    check_settings(page, press)
    check_typing(page, press)
    check_waiting(page, press)
    check_recovery(page)
    if touch:
        check_menu(page)
    check_api_reference(page, press, url, touch)
    assert not errors, errors
    page.close()
    print(
        browser.browser_type.name, "touch" if touch else "desktop", "passed", flush=True
    )


def main():
    with Yoomly() as engine, sync_playwright() as pw:
        server = create_server(
            Application(engine), host="127.0.0.1", port=0, asyncore_loop_timeout=1
        )
        thread = Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for kind in (pw.chromium, pw.firefox, pw.webkit):
                with kind.launch() as browser:
                    url = f"http://127.0.0.1:{server.effective_port}/"
                    check_pwa(browser, url)
                    for touch in (False, True):
                        exercise(browser, url, touch)
        finally:
            server.task_dispatcher.shutdown()
            server.close()
            thread.join(timeout=2)


if __name__ == "__main__":
    main()
