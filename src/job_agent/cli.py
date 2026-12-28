import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

from job_agent.browser import FixtureGateway, origin
from job_agent.profile import ApplicantProfile
from job_agent.workflow import build_workflow


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare a local synthetic application for review")
    parser.add_argument("profile", type=Path)
    parser.add_argument("url")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    approved_origin = origin(args.url)
    profile = ApplicantProfile.load(args.profile)

    def allow_fixture(route):
        try:
            allowed = origin(route.request.url) == approved_origin and route.request.method == "GET"
        except ValueError:
            allowed = False
        if allowed:
            route.continue_()
        else:
            route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=args.headless)
        context = browser.new_context(service_workers="block")
        context.route("**/*", allow_fixture)
        page = context.new_page()
        page.goto(args.url)
        result = build_workflow(FixtureGateway(page, args.url), profile).invoke({})
        print(json.dumps({"status": result["status"], "missing": result["missing"],
                          "filled": [b.fact_key for b in result["bindings"]]}, indent=2))
        if not args.headless:
            input("Inspect the draft in the browser. Press Enter to close it. ")
        browser.close()


if __name__ == "__main__":
    main()
