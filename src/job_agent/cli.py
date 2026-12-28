import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

from playwright.sync_api import sync_playwright

from job_agent.adapters import AdapterRegistry
from job_agent.browser import origin
from job_agent.profile import ApplicantProfile
from job_agent.storage import ApplicationStore
from job_agent.workflow import build_workflow


def run_browser(profile: ApplicantProfile, url: str, headless: bool,
                record_action: Callable[[str], None] | None = None,
                record_result: Callable[[str, list[str]], None] | None = None,
                document_root: Path | None = None) -> dict:
    approved_origin = origin(url)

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
        browser = playwright.chromium.launch(headless=headless)
        context = browser.new_context(service_workers="block")
        context.route("**/*", allow_fixture)
        page = context.new_page()
        page.goto(url)
        gateway = AdapterRegistry().open(page, url, profile, document_root)
        result = build_workflow(gateway, profile, record_action).invoke({})
        summary = {"status": result["status"], "missing": result["missing"],
                   "filled": [b.fact_key for b in result["bindings"]]}
        if record_result is not None:
            record_result(result["status"], result["missing"])
        print(json.dumps(summary, indent=2))
        if not headless:
            input("Inspect the draft in the browser. Press Enter to close it. ")
        browser.close()
        return summary


def default_database() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return root / "job-agent-harness" / "applications.sqlite3"


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare a local synthetic application for review")
    parser.add_argument("--database", type=Path, default=default_database())
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Run an ephemeral fixture application")
    create = commands.add_parser("create", help="Create a stored application")
    for command in (demo, create):
        command.add_argument("profile", type=Path)
        command.add_argument("url")
    demo.add_argument("--headless", action="store_true")
    demo.add_argument("--document-root", type=Path)
    run = commands.add_parser("run", help="Run an application by ID")
    run.add_argument("application_id")
    run.add_argument("--headless", action="store_true")
    run.add_argument("--document-root", type=Path)
    show = commands.add_parser("show", help="Inspect stored application status")
    show.add_argument("application_id")

    arguments = sys.argv[1:]
    if arguments and not arguments[0].startswith("-") and arguments[0] not in {"demo", "create", "run", "show"}:
        arguments.insert(0, "demo")
    args = parser.parse_args(arguments)
    if args.command == "demo":
        run_browser(ApplicantProfile.load(args.profile), args.url, args.headless,
                    document_root=args.document_root)
        return

    store = ApplicationStore(args.database)
    if args.command == "create":
        origin(args.url)
        print(store.create(ApplicantProfile.load(args.profile), args.url))
    elif args.command == "show":
        print(json.dumps(store.show(args.application_id), indent=2))
    else:
        profile, url = store.begin(args.application_id)
        try:
            run_browser(profile, url, args.headless,
                        lambda fact: store.record_action(args.application_id, fact),
                        lambda status, missing: store.finish(args.application_id, status, missing),
                        document_root=args.document_root)
        except BaseException as error:
            store.fail(args.application_id, type(error).__name__)
            raise


if __name__ == "__main__":
    main()
