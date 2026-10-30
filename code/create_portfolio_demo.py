from __future__ import annotations

import http.server
import socket
import tempfile
import threading
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from config import REPO_ROOT


SITE_DIR = REPO_ROOT / "portfolio-site" / "dist"
OUTPUT = REPO_ROOT / "docs" / "ghosttrace-demo.gif"
POSTER = REPO_ROOT / "docs" / "ghosttrace-demo-poster.png"


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _capture(page, path: Path, selector: str | None = None) -> None:
    if selector:
        page.eval_on_selector(selector, "element => window.scrollTo(0, element.offsetTop)")
    page.wait_for_timeout(250)
    page.screenshot(path=str(path), full_page=False)


def build(output: Path = OUTPUT, poster: Path = POSTER) -> dict[str, int]:
    if not SITE_DIR.is_dir():
        raise FileNotFoundError("portfolio site has not been generated")
    port = _free_port()
    handler = lambda *args, **kwargs: QuietHandler(*args, directory=str(SITE_DIR), **kwargs)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="ghosttrace-demo-") as temporary:
            temp = Path(temporary)
            paths = [temp / f"frame-{index:02}.png" for index in range(8)]
            with sync_playwright() as playwright:
                edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
                launch = {"headless": True}
                if edge.exists():
                    launch["executable_path"] = str(edge)
                browser = playwright.chromium.launch(**launch)
                page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
                page.emulate_media(reduced_motion="reduce")
                page.goto(f"http://127.0.0.1:{port}", wait_until="networkidle")
                _capture(page, paths[0])
                _capture(page, paths[1], "#investigate")
                poster.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(poster), full_page=False)
                for frame, case_id in zip(paths[2:5], ("case_104", "case_103", "case_533")):
                    page.locator(f'[data-case="{case_id}"]').click()
                    _capture(page, frame, "#investigate")
                _capture(page, paths[5], "#architecture")
                _capture(page, paths[6], "#operators")
                _capture(page, paths[7], "#evaluation")
                browser.close()

            frames: list[Image.Image] = []
            for path in paths:
                image = Image.open(path).convert("RGB")
                image.thumbnail((960, 600), Image.Resampling.LANCZOS)
                frames.append(image.convert("P", palette=Image.Palette.ADAPTIVE, colors=128))
            output.parent.mkdir(parents=True, exist_ok=True)
            frames[0].save(
                output,
                save_all=True,
                append_images=frames[1:],
                duration=[1500, 1700, 1400, 1400, 1400, 1500, 1500, 1900],
                loop=0,
                optimize=True,
                disposal=2,
            )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    return {"frames": 8, "bytes": output.stat().st_size}


if __name__ == "__main__":
    result = build()
    print(f"Built {OUTPUT} with {result['frames']} frames ({result['bytes']} bytes)")
