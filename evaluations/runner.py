"""Run the synthetic browser benchmark with no model, mock, or an installed local model."""

import argparse
import json
import platform
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import perf_counter

from playwright.sync_api import sync_playwright

from job_agent.agents import ApplicationAgent, ConservativeMockAgent
from job_agent.browser import FixtureGateway, restrict_fixture_requests
from job_agent.ollama_agent import OllamaAgent, OllamaSettings
from job_agent.profile import ApplicantProfile
from job_agent.workflow import build_workflow

ROOT = Path(__file__).resolve().parents[1]
CONTACT = {"personal.first_name", "personal.last_name", "personal.email"}
CASES = [
    ("application.html", CONTACT, "READY_FOR_REVIEW"),
    ("ambiguous.html", CONTACT, "READY_FOR_REVIEW"),
    ("missing.html", {"personal.first_name", "personal.email"}, "WAITING_FOR_INPUT"),
    ("extended.html", CONTACT | {"personal.address.region", "links.github", "documents.resume_1"}, "READY_FOR_REVIEW"),
    ("multistep.html", CONTACT | {"personal.address.region", "personal.address.city", "education.edu_1.institution",
                                 "education.edu_1.degree", "education.edu_2.institution", "education.edu_2.degree",
                                 "employment.exp_1.employer", "employment.exp_1.title"}, "READY_FOR_REVIEW"),
    ("handoff.html?kind=consent", set(), "WAITING_FOR_INPUT"),
]


class QuietFixtureHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def benchmark(agent: ApplicationAgent | None, provider: str, repeat: int) -> dict:
    profile = ApplicantProfile.load(ROOT / "profiles/example.synthetic.json")
    handler = partial(QuietFixtureHandler, directory=str(ROOT / "tests/fixtures"))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cases = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            for iteration in range(1, repeat + 1):
                for fixture, expected, expected_status in CASES:
                    url = f"http://127.0.0.1:{server.server_port}/{fixture}"
                    context = browser.new_context(service_workers="block")
                    restrict_fixture_requests(context, url)
                    page = context.new_page()
                    page.set_default_timeout(5000)
                    page.set_default_navigation_timeout(15000)
                    start = perf_counter()
                    try:
                        page.goto(url)
                        gateway = FixtureGateway(page, url, profile, ROOT / "tests/fixtures/documents")
                        result = build_workflow(gateway, profile, agent=agent).invoke({}, {"recursion_limit": 64})
                        actual = {ref["fact_key"] for ref in result["bindings"]}
                        calls = result["agent_calls"]
                        row = {"fixture": fixture, "iteration": iteration, "status": result["status"],
                               "expected_status": expected_status, "expected_facts": sorted(expected),
                               "verified_facts": sorted(actual), "correct_facts": len(expected & actual),
                               "unexpected_facts": sorted(actual - expected), "agent_calls": calls,
                               "agent_errors": result["agent_errors"], "elapsed_ms": round((perf_counter() - start) * 1000, 1)}
                        if isinstance(agent, OllamaAgent) and calls:
                            row["last_model_call_metrics"] = agent.last_metrics
                            try:
                                row["model_vram_bytes"] = agent.running_vram_bytes()
                            except (OSError, ValueError):
                                row["model_vram_bytes"] = None
                        cases.append(row)
                    finally:
                        context.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    return {"provider": provider, "python": platform.python_version(), "platform": platform.system(),
            "profile_revision": profile.profile_revision, "cases": cases,
            "expected_facts": sum(len(case["expected_facts"]) for case in cases),
            "correct_facts": sum(case["correct_facts"] for case in cases),
            "unexpected_facts": sum(len(case["unexpected_facts"]) for case in cases),
            "matching_statuses": sum(case["status"] == case["expected_status"] for case in cases)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["deterministic", "mock", "ollama"], required=True)
    parser.add_argument("--model")
    parser.add_argument("--port", type=int, default=11434)
    parser.add_argument("--repeat", type=int, default=1, choices=range(1, 6))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    agent: ApplicationAgent | None = None
    provider = args.provider
    if provider == "mock":
        agent = ConservativeMockAgent()
    elif provider == "ollama":
        if not args.model:
            parser.error("--model is required for the local Ollama provider")
        agent = OllamaAgent(OllamaSettings(model=args.model, port=args.port))
        provider = f"ollama:{args.model}"
    report = benchmark(agent, provider, args.repeat)
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
