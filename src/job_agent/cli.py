import argparse
import json
import os
import sys
from collections.abc import Callable
from contextlib import nullcontext
from getpass import getpass
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from playwright.sync_api import sync_playwright

from job_agent.adapters import AdapterRegistry
from job_agent.answers import ApprovedAnswer
from job_agent.browser import origin
from job_agent.locking import application_lock
from job_agent.profile import ApplicantProfile
from job_agent.review import build_review
from job_agent.storage import ApplicationStore
from job_agent.workflow import build_workflow


def run_browser(profile: ApplicantProfile, url: str, headless: bool,
                record_action: Callable[[str, str], None] | None = None,
                record_result: Callable[[str, list[str], dict | None], str] | None = None,
                document_root: Path | None = None,
                checkpoint_path: Path | None = None,
                application_id: str | None = None,
                resume: bool = False,
                recover: bool = False,
                approved_answers: tuple[ApprovedAnswer, ...] = ()) -> dict:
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

    checkpoint_context = SqliteSaver.from_conn_string(str(checkpoint_path)) if checkpoint_path else nullcontext(None)
    with checkpoint_context as checkpointer, sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        context = browser.new_context(service_workers="block")
        context.route("**/*", allow_fixture)
        page = context.new_page()
        page.set_default_timeout(5000)
        page.set_default_navigation_timeout(15000)
        page.goto(url)
        gateway = AdapterRegistry().open(page, url, profile, document_root, approved_answers)
        graph = build_workflow(gateway, profile, record_action, checkpointer)
        config = {"configurable": {"thread_id": application_id}, "recursion_limit": 64} if checkpointer else {"recursion_limit": 64}
        graph_input: dict | Command = {"fields": [], "bindings": [], "missing": [], "status": "RUNNING"} if recover else {}
        if resume and checkpointer:
            snapshot = graph.get_state(config)
            if snapshot.next == ("await_input",):
                graph_input = Command(resume={"reobserve": True})
            elif snapshot.values or snapshot.next:
                raise ValueError("Checkpoint is not waiting at a supported human-input boundary")
        result = graph.invoke(graph_input, config)
        summary = {"status": result["status"], "missing": result["missing"],
                   "filled": [b["fact_key"] for b in result["bindings"]]}
        if record_result is not None:
            review = build_review(profile, url, page.title(), result["bindings"], approved_answers) if result["status"] == "READY_FOR_REVIEW" else None
            summary["status"] = record_result(result["status"], result["missing"], review)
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
    resume = commands.add_parser("resume", help="Reopen a paused application and re-observe its form")
    recover = commands.add_parser("recover", help="Recover an abandoned running application from a fresh browser")
    for command in (run, resume, recover):
        command.add_argument("application_id")
        command.add_argument("--headless", action="store_true")
        command.add_argument("--document-root", type=Path)
    answer = commands.add_parser("answer", help="Answer a supported pending question for one application")
    answer.add_argument("application_id")
    answer.add_argument("request_id")
    answer.add_argument("--value", help="For synthetic tests; omit to enter privately")
    remember = commands.add_parser("remember", help="Approve a specific answered request for reuse at this exact URL")
    remember.add_argument("application_id")
    remember.add_argument("request_id")
    remember.add_argument("--days", type=int, help="Optional approval expiration in days")
    approvals = commands.add_parser("answers", help="List reusable answer approval metadata for one profile")
    approvals.add_argument("profile_id")
    forget = commands.add_parser("forget-answer", help="Revoke a reusable answer approval")
    forget.add_argument("approval_id")
    show = commands.add_parser("show", help="Inspect stored application status")
    show.add_argument("application_id")
    review = commands.add_parser("review", help="Display an application review and its verified factual values")
    review.add_argument("application_id")
    cancel = commands.add_parser("cancel", help="Cancel a paused or prepared application")
    cancel.add_argument("application_id")

    arguments = sys.argv[1:]
    if arguments and not arguments[0].startswith("-") and arguments[0] not in {"demo", "create", "run", "resume", "recover", "answer", "remember", "answers", "forget-answer", "show", "review", "cancel"}:
        arguments.insert(0, "demo")
    args = parser.parse_args(arguments)
    if args.command == "demo":
        run_browser(ApplicantProfile.load(args.profile), args.url, args.headless,
                    document_root=args.document_root)
        return

    args.database = args.database.resolve()
    store = ApplicationStore(args.database)
    if args.command == "create":
        origin(args.url)
        print(store.create(ApplicantProfile.load(args.profile), args.url))
    elif args.command == "show":
        print(json.dumps(store.show(args.application_id), indent=2))
    elif args.command == "review":
        print(json.dumps(store.review(args.application_id), indent=2))
    elif args.command == "cancel":
        store.cancel(args.application_id)
        print("Application cancelled.")
    elif args.command == "answer":
        value = args.value if args.value is not None else getpass("Answer: ")
        store.answer(args.application_id, args.request_id, value)
        print("Answer recorded for this application.")
    elif args.command == "remember":
        print(store.remember(args.application_id, args.request_id, args.days))
    elif args.command == "answers":
        print(json.dumps(store.list_approvals(args.profile_id), indent=2))
    elif args.command == "forget-answer":
        store.revoke_approval(args.approval_id)
        print("Reusable answer approval revoked.")
    else:
        is_resume = args.command == "resume"
        is_recovery = args.command == "recover"
        with application_lock(args.database, args.application_id):
            profile, url = store.begin(args.application_id, resume=is_resume, recover=is_recovery)
            try:
                run_browser(profile, url, args.headless,
                            lambda fact, label: store.record_action(args.application_id, fact, label),
                            lambda status, missing, review: store.finish(args.application_id, status, missing, review),
                            document_root=args.document_root,
                            checkpoint_path=args.database.with_suffix(".checkpoints.sqlite3"),
                            application_id=args.application_id,
                            resume=is_resume, recover=is_recovery,
                            approved_answers=store.approved_answers(args.application_id))
            except BaseException as error:
                store.fail(args.application_id, type(error).__name__)
                raise


if __name__ == "__main__":
    main()
