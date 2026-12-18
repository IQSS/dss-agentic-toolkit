# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright==1.66.0"]
# ///
"""Check rendered illustrations in Chrome under the guide's GitHub Pages path."""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import Page, Response, Route, expect, sync_playwright


SITE = Path(__file__).resolve().parents[1] / "_site"
PROJECT = "dss-agentic-toolkit"
INTERACTIVE_PAGE = Path("index.html")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass  # The check reports failed requests against the page that made them.


def check_interaction(page: Page) -> None:
    tool = page.locator("#scene a.hot[href]").first
    tool.focus(timeout=5000)
    expect(page.locator("#ro-link")).to_have_attribute("href", tool.get_attribute("href"))


def check_page(page: Page, origin: str, path: Path, theme: str) -> None:
    failures: list[str] = []

    def record_error(response: Response) -> None:
        if response.status >= 400 and response.url.startswith(origin + "/"):
            failures.append(f"HTTP {response.status} {urlsplit(response.url).path}")

    page.on("response", record_error)
    page.goto(f"{origin}/{PROJECT}/{path.as_posix()}")
    expect(page.locator(f"body.quarto-{theme}")).to_be_visible()
    page.locator("[loading=lazy]").evaluate_all(
        "elements => elements.forEach(el => el.loading = 'eager')"
    )
    for image in page.locator("main img:visible").all():
        image.scroll_into_view_if_needed()
    page.wait_for_load_state("networkidle")
    if failures:
        raise ValueError(", ".join(failures))
    broken = page.locator("main img:visible").evaluate_all(
        "images => images.filter(img => !img.naturalWidth).map(img => img.currentSrc || img.src)"
    )
    if broken:
        raise ValueError(f"Unreadable images: {', '.join(broken)}")
    if path == INTERACTIVE_PAGE:
        check_interaction(page)


def check_site(origin: str) -> None:
    pages = {Path("index.html"), INTERACTIVE_PAGE}
    pages.update(path.relative_to(SITE) for path in (SITE / "chapters").glob("*.html"))

    def route_request(route: Route) -> None:
        if route.request.url.startswith(origin + "/"):
            route.continue_()
        else:
            route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        for theme in ("light", "dark"):
            with browser.new_context(color_scheme=theme, service_workers="block") as context:
                # Keep the check independent of external sites and analytics.
                context.route("**/*", route_request)
                for path in sorted(pages):
                    with context.new_page() as page:
                        try:
                            check_page(page, origin, path, theme)
                        except Exception as error:
                            raise RuntimeError(f"{path} ({theme}): {error}") from error
            print(f"{theme}: checked {len(pages)} pages", flush=True)
        browser.close()


def main() -> None:
    if not (SITE / "index.html").is_file():
        raise SystemExit("Render the guide before running the browser check.")
    with TemporaryDirectory() as directory:
        # The server root must be empty outside the project directory. A URL
        # beginning with /resources/ should get the same 404 it would on Pages.
        (Path(directory) / PROJECT).symlink_to(SITE, target_is_directory=True)
        handler = partial(QuietHandler, directory=directory)
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                check_site(f"http://127.0.0.1:{server.server_port}")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
