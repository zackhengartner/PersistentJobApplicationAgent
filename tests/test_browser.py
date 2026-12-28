from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from playwright.sync_api import sync_playwright

from job_agent.browser import FixtureGateway, origin
from job_agent.profile import ApplicantProfile
from job_agent.workflow import build_workflow


@pytest.fixture
def fixture_url():
    handler = partial(SimpleHTTPRequestHandler, directory=str(Path("tests/fixtures").resolve()))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/application.html"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("missing_required", [False, True])
def test_fixture_reaches_review_or_waits(fixture_url, missing_required):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(fixture_url)
        if missing_required:
            page.locator("#phone").evaluate("element => element.required = true")
        result = build_workflow(FixtureGateway(page, fixture_url), profile).invoke({})
        assert result["status"] == ("WAITING_FOR_INPUT" if missing_required else "READY_FOR_REVIEW")
        assert page.locator("#first").input_value() == "Alex"
        assert page.locator("#email").input_value() == "alex@example.invalid"
        assert page.locator("#phone").input_value() == ""
        assert page.locator("#submit").is_disabled()
        assert page.url == fixture_url
        browser.close()


def test_non_fixture_origin_rejected():
    with pytest.raises(ValueError):
        origin("https://example.com/application")
