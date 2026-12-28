from pathlib import Path

from playwright.sync_api import Page

from job_agent.answers import ApprovedAnswer
from job_agent.browser import FixtureGateway
from job_agent.profile import ApplicantProfile


class AdapterRegistry:
    def __init__(self):
        self.adapters = (FixtureGateway,)

    def open(self, page: Page, url: str, profile: ApplicantProfile,
             document_root: Path | None = None, approved_answers: tuple[ApprovedAnswer, ...] = ()) -> FixtureGateway:
        matches = [adapter for adapter in self.adapters if adapter.matches(url)]
        if len(matches) != 1:
            raise ValueError("No unambiguous supported adapter for this application URL")
        return matches[0](page, url, profile, document_root, approved_answers)
