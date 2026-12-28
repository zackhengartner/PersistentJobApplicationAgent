import json
import subprocess
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

import pytest
from langgraph.checkpoint.sqlite import SqliteSaver
from playwright.sync_api import sync_playwright

from job_agent.browser import FixtureGateway, origin
from job_agent.cli import main
from job_agent.locking import application_lock
from job_agent.mapping import Binding
from job_agent.profile import ApplicantProfile
from job_agent.storage import ApplicationStore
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
        result = build_workflow(FixtureGateway(page, fixture_url, profile), profile).invoke({})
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


@pytest.mark.parametrize("approve_root", [False, True])
def test_extended_fixture_upload_and_select(fixture_url, approve_root):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    url = fixture_url.replace("application.html", "extended.html")
    root = Path("tests/fixtures/documents") if approve_root else None
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(url)
        gateway = FixtureGateway(page, url, profile, root)
        forged = FixtureGateway(page, url, profile, root)
        forged.begin_execution()
        with pytest.raises(ValueError, match="verified profile fact"):
            forged.fill(Binding(label="First name", fact_key="personal.first_name", value="Invented"))
        result = build_workflow(gateway, profile).invoke({})
        assert result["status"] == ("READY_FOR_REVIEW" if approve_root else "WAITING_FOR_INPUT")
        assert page.locator("#region").input_value() == "OH"
        assert page.locator("#authorization").input_value() == ""
        assert page.locator("#resume").evaluate("e => e.files.length") == int(approve_root)
        assert page.locator("#submit").is_disabled()
        with pytest.raises(ValueError, match="only during execution"):
            gateway.fill(Binding(label="First name", fact_key="personal.first_name", value="Invented"))
        browser.close()


def test_cli_stores_browser_result(fixture_url, tmp_path, monkeypatch, capsys):
    database = tmp_path / "applications.sqlite3"
    base = ["job-agent", "--database", str(database)]
    monkeypatch.setattr(sys, "argv", base + ["create", "profiles/example.synthetic.json", fixture_url])
    main()
    application_id = capsys.readouterr().out.strip()

    monkeypatch.setattr(sys, "argv", base + ["run", application_id, "--headless"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "READY_FOR_REVIEW"

    monkeypatch.setattr(sys, "argv", base + ["show", application_id])
    main()
    stored = json.loads(capsys.readouterr().out)
    assert stored["status"] == "READY_FOR_REVIEW"
    assert [action["fact_key"] for action in stored["actions"]] == [
        "personal.first_name", "personal.last_name", "personal.email"
    ]


def test_resume_after_process_restart(fixture_url, tmp_path):
    database = tmp_path / "applications.sqlite3"
    url = fixture_url.replace("application.html", "missing.html")
    base = [sys.executable, "-m", "job_agent.cli", "--database", str(database)]

    def command(*args):
        result = subprocess.run(base + list(args), text=True, capture_output=True, check=True, timeout=45)
        return result.stdout.strip()

    application_id = command("create", "profiles/example.synthetic.json", url)
    other_id = command("create", "profiles/example.synthetic.json", url)
    initial = json.loads(command("run", application_id, "--headless"))
    assert initial["status"] == "WAITING_FOR_INPUT"
    stored = json.loads(command("show", application_id))
    request_id = stored["requests"][0]["request_id"]
    assert stored["thread_id"] == application_id
    with SqliteSaver.from_conn_string(str(database.with_suffix(".checkpoints.sqlite3"))) as saver:
        checkpoint = saver.get_tuple({"configurable": {"thread_id": application_id}})
        assert checkpoint is not None
        assert not any("value" in ref for ref in checkpoint.checkpoint["channel_values"]["bindings"])

    phone = "+1 555 010 1234"
    with pytest.raises(subprocess.CalledProcessError):
        command("answer", other_id, request_id, "--value", phone)
    command("answer", application_id, request_id, "--value", phone)
    command("answer", application_id, request_id, "--value", phone)
    with pytest.raises(subprocess.CalledProcessError):
        command("answer", application_id, request_id, "--value", "+1 555 010 5678")

    resumed = json.loads(command("resume", application_id, "--headless"))
    assert resumed["status"] == "READY_FOR_REVIEW"
    assert "personal.phone" in resumed["filled"]
    saved = json.loads(command("show", application_id))
    assert saved["requests"][0]["status"] == "RESOLVED"
    assert saved["thread_id"] == application_id
    assert phone not in json.dumps(saved)
    review = json.loads(command("review", application_id))
    assert review["state"] == "READY"
    phone_field = next(field for field in review["payload"]["fields"] if field["fact_key"] == "personal.phone")
    assert phone_field["value"] == phone
    assert phone_field["source"] == "application_answer"
    assert json.loads(command("show", other_id))["status"] == "CREATED"


def test_recover_abandoned_run_with_existing_checkpoint(fixture_url, tmp_path, monkeypatch, capsys):
    database = tmp_path / "applications.sqlite3"
    url = fixture_url.replace("application.html", "missing.html")
    store = ApplicationStore(database)
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    application_id = store.create(profile, url)
    base = ["job-agent", "--database", str(database)]
    monkeypatch.setattr(sys, "argv", base + ["run", application_id, "--headless"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "WAITING_FOR_INPUT"
    request = store.show(application_id)["requests"][0]
    store.answer(application_id, request["request_id"], "+1 555 010 1234")

    # An abruptly stopped execution can leave a running record and an older checkpoint.
    store.begin(application_id, resume=True)
    store.record_action(application_id, "personal.first_name", "First name")
    with application_lock(database, application_id):
        result = subprocess.run([sys.executable, "-m", "job_agent.cli", "--database", str(database),
                                 "recover", application_id, "--headless"], text=True, capture_output=True, timeout=45)
        assert result.returncode != 0
        assert "Another worker" in result.stderr

    monkeypatch.setattr(sys, "argv", base + ["recover", application_id, "--headless"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "READY_FOR_REVIEW"
    stored = store.show(application_id)
    assert [run["status"] for run in stored["runs"]] == ["WAITING_FOR_INPUT", "INTERRUPTED", "READY_FOR_REVIEW"]
    assert stored["thread_id"] == application_id
    assert len({action["run_id"] for action in stored["actions"]}) == 3


def test_recover_after_abrupt_worker_termination(tmp_path, monkeypatch, capsys):
    request_started = Event()
    release_response = Event()

    class DelayedHandler(SimpleHTTPRequestHandler):
        def do_GET(self):
            request_started.set()
            release_response.wait(30)
            super().do_GET()

    handler = partial(DelayedHandler, directory=str(Path("tests/fixtures").resolve()))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    database = tmp_path / "applications.sqlite3"
    store = ApplicationStore(database)
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    url = f"http://127.0.0.1:{server.server_port}/application.html"
    application_id = store.create(profile, url)
    worker = subprocess.Popen([sys.executable, "-m", "job_agent.cli", "--database", str(database),
                               "run", application_id, "--headless"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert request_started.wait(30), "Worker did not reach the fixture server"
        assert store.show(application_id)["status"] == "RUNNING"
        worker.kill()
        worker.wait(timeout=15)
        release_response.set()

        monkeypatch.setattr(sys, "argv", ["job-agent", "--database", str(database), "recover", application_id, "--headless"])
        main()
        assert json.loads(capsys.readouterr().out)["status"] == "READY_FOR_REVIEW"
        assert [run["status"] for run in store.show(application_id)["runs"]] == ["INTERRUPTED", "READY_FOR_REVIEW"]
    finally:
        release_response.set()
        if worker.poll() is None:
            worker.kill()
            worker.wait(timeout=15)
        server.shutdown()
        server.server_close()
        thread.join()
