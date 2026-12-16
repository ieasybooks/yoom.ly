"""Render the share card and home screen icons from the editor's own fonts and mark."""

from base64 import b64encode
from pathlib import Path

from playwright.sync_api import sync_playwright

STATIC = Path(__file__).resolve().parents[1] / "src/yoomly/static"
MARK = (STATIC / "mark.svg").read_text(encoding="utf-8")
BASE = """
* { margin: 0 }
body .ink { fill: #fff8e8 }
body .dots { fill: #fbb766 }
"""
CARD = """
body { background: radial-gradient(ellipse at 50% 60%, #0c675d, #094c46); color: #fff8e8;
       width: 1200px; height: 630px; position: relative; overflow: hidden }
body::before {
  content: ""; position: absolute; inset: 0;
  background: repeating-linear-gradient(transparent, transparent 87px, #f8ecd619 87px, #f8ecd619 88px);
  mask-image: linear-gradient(90deg, black, transparent 30%, transparent 70%, black);
}
header, main, footer {
  position: absolute; left: 0; right: 0; display: flex; align-items: center; justify-content: center;
}
header { top: 65px; gap: 18px; font: 630 40px Inter; letter-spacing: -2.4px }
header svg { width: 68px; margin-left: -9px }
header span { font: 650 62px/1 Naskh; letter-spacing: 0; transform: translateY(5px) }
header i { width: 1.5px; height: 37px; background: currentColor; opacity: .32; margin: 0 4px }
main { top: 139px; height: 345px; gap: 50px }
main strong { letter-spacing: -5px; font: 540 96px Inter }
main strong span { color: #fbb766 }
main b { font: 570 200px/1 Naskh; position: relative; top: 10px }
main svg {
  width: 150px; stroke: #fbb766; fill: none; stroke-linecap: round; stroke-linejoin: round;
  stroke-width: 7; transform: translateY(12px);
}
footer { font: 42px Plex; bottom: 76px }
footer::after, footer::before {
  content: ""; height: 10px; width: 10px; transform: rotate(45deg); background: #fbb766; margin: 0 26px;
}
</style>
<header>Yoom.ly<i></i><span lang="ar">يُملي</span>MARK</header>
<main>
  <strong>mar<span>7</span>aba</strong>
  <svg viewBox="0 0 174 93"><path d="M8 28 Q64 79 160 21 M120 22 Q145 25 163 18 Q157 34 153 61"/></svg>
  <b dir="rtl" lang="ar">مرحبا</b>
</main>
<footer dir="rtl" lang="ar">اكتب العربية بحروف لاتينية</footer>
"""


def font(family, filename):
    data = b64encode((STATIC / filename).read_bytes()).decode()
    return f"""@font-face {{font-family: {family}; font-weight: 100 900;
              src: url(data:font/woff2;base64,{data})}}"""


def main():
    fonts = (
        font("Inter", "inter.woff2")
        + font("Naskh", "naskh.woff2")
        + font("Plex", "plex-semibold.woff2")
    )
    with sync_playwright() as pw, pw.chromium.launch() as browser:
        page = browser.new_page(
            viewport={"width": 1200, "height": 630}, color_scheme="light"
        )
        page.set_content(
            "<!doctype html><meta charset=utf-8><style>"
            + BASE
            + fonts
            + CARD.replace("MARK", MARK)
        )
        page.evaluate("document.fonts.ready")
        page.screenshot(path=STATIC / "og.png")

        # Apple adds its own corners. Keep the Android maskable glyph inside
        # the circle whose radius is 40% of the icon width.
        for filename, size, scale, rounded in (
            ("icon-192.png", 192, 79, True),
            ("icon-512.png", 512, 79, True),
            ("apple-touch-icon.png", 180, 79, False),
            ("maskable-512.png", 512, 66, False),
        ):
            page.set_viewport_size({"width": size, "height": size})
            page.set_content(f"""<!doctype html><style>{BASE}
                div {{height: 100vh; display: grid; place-items: center;
                      background: #0b6057; border-radius: {22 if rounded else 0}%}}
                svg {{width: {scale}%}}
                </style><div>{MARK}</div>""")
            page.screenshot(path=STATIC / filename, omit_background=rounded)


if __name__ == "__main__":
    main()
