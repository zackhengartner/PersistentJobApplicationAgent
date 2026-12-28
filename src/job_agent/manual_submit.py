from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Page, sync_playwright

from job_agent.adapters import AdapterRegistry
from job_agent.browser import restrict_fixture_requests
from job_agent.locking import application_lock
from job_agent.review import build_review
from job_agent.storage import ApplicationStore
from job_agent.workflow import build_workflow


def manual_handoff(store: ApplicationStore, application_id: str, review_hash: str,
                   document_root: Path | None = None, *, headless: bool = False,
                   operator: Callable[[Page], None] | None = None) -> str:
    if headless and operator is None:
        raise ValueError("Manual handoff requires a visible human-operated browser")
    with application_lock(store.path, application_id):
        profile, url = store.manual_context(application_id, review_hash)
        if urlsplit(url).path != "/manual-submit.html":
            raise ValueError("Manual submission is limited to the controlled confirmation fixture")
        answers = store.approved_answers(application_id)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=headless)
            context = browser.new_context(service_workers="block")
            restrict_fixture_requests(context, url)
            page = context.new_page()
            page.set_default_timeout(5000)
            page.set_default_navigation_timeout(15000)
            page.goto(url)
            gateway = AdapterRegistry().open(page, url, profile, document_root, answers)
            result = build_workflow(gateway, profile).invoke({}, {"recursion_limit": 64})
            if result["status"] != "READY_FOR_REVIEW" or not gateway.manual_submission_available():
                raise ValueError("Fresh browser draft has not reached the controlled review screen")
            refs = result["bindings"]
            review = build_review(profile, url, page.title(), refs, answers)
            store.start_manual_handoff(application_id, review_hash, review)
            receipt = None
            try:
                gateway.enable_manual_fixture_handoff()
                if operator is None:
                    input("Inspect the verified synthetic draft and click Submit manually if you choose. Press Enter to check the result: ")
                else:
                    operator(page)
                if not page.is_closed() and page.url == url:
                    observed = gateway.confirmation_signal()
                    if observed:
                        gateway.verify_review_snapshot(refs)
                        receipt = observed
            except BaseException:
                store.finish_manual_handoff(application_id, None)
                raise
            else:
                return store.finish_manual_handoff(application_id, receipt)
            finally:
                if browser.is_connected():
                    browser.close()
