"""Run the original keyboard controller against a deterministic browser fixture."""

from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "editor"


def respond(route):
    url = urlparse(route.request.url)
    if url.path == "/health":
        route.fulfill(json={"ok": True})
    elif url.path == "/api":
        query = parse_qs(url.query)["query"][0]
        word = {"mar7aba": "مرحبا", "keef": "كيف", "7alak": "حالك"}.get(query, "قديم")
        route.fulfill(
            json={
                "query": query,
                "elapsed_ms": 1,
                "queue_ms": 0,
                "compute_ms": 1,
                "visible_count": 1,
                "candidates": [{"word": word, "score": 1, "source": "retrieved"}],
            }
        )
    else:
        route.fulfill(path=FIXTURE / (Path(url.path).name or "index.html"))


def main():
    with sync_playwright() as pw:
        for kind in (pw.chromium, pw.firefox, pw.webkit):
            browser = kind.launch()
            for width, height in [(1280, 800), (390, 540)]:
                page = browser.new_page(viewport={"width": width, "height": height})
                errors = []
                page.on("pageerror", errors.append)
                page.route("**/*", respond)
                page.goto("https://editor.test/")
                editor = page.locator("#editor")
                editor.press_sequentially("mar7aba keef 7alak ")
                expect(editor).to_have_value("مرحبا كيف حالك ")
                editor.press_sequentially("keef")
                expect(page.locator("#suggestions")).to_contain_text("كيف")
                editor.press("Escape")
                editor.press("Space")
                expect(editor).to_have_value("مرحبا كيف حالك keef ")
                assert not errors, errors
                page.close()
                print(kind.name, width, "passed")
            browser.close()


if __name__ == "__main__":
    main()
