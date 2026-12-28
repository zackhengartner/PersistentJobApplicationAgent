import json
import subprocess
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from playwright.sync_api import sync_playwright

from job_agent.agents import ConservativeMockAgent, ScriptedAgent
from job_agent.browser import FixtureGateway, StaleObservationError, origin
from job_agent.cli import main
from job_agent.locking import application_lock
from job_agent.manual_submit import manual_handoff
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


@pytest.mark.parametrize("extra_required", [False, True])
def test_multistep_conditional_and_repeated_records(fixture_url, extra_required):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    url = fixture_url.replace("application.html", "multistep.html")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(url)
        if extra_required:
            page.locator("#unknown-group").evaluate("element => element.hidden = false")
        gateway = FixtureGateway(page, url, profile)
        result = build_workflow(gateway, profile).invoke({})
        assert result["status"] == ("WAITING_FOR_INPUT" if extra_required else "READY_FOR_REVIEW")
        assert page.locator("#city").input_value() == "Toledo"
        assert page.locator("#edu1-school").input_value() == "Example University"
        assert page.locator("#edu2-school").input_value() == "Example Community College"
        assert page.locator("#employer").input_value() == "Example Software Company"
        facts = [binding["fact_key"] for binding in result["bindings"]]
        assert "education.edu_1.institution" in facts
        assert "education.edu_2.institution" in facts
        assert gateway.at_review() is not extra_required
        if extra_required:
            assert result["missing"] == ["Additional required question"]
        else:
            assert page.locator("#review-summary").inner_text() == "Draft for Alex Example"
        browser.close()


def test_stale_control_is_reobserved_without_overwriting_prefill(fixture_url):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(fixture_url)
        page.locator("#first").evaluate("""element => element.addEventListener('input', () => {
            document.querySelector('label[for=last]').htmlFor = 'last-new';
            document.querySelector('#last').id = 'last-new';
        }, {once: true})""")
        gateway = FixtureGateway(page, fixture_url, profile)
        result = build_workflow(gateway, profile).invoke({})
        assert result["status"] == "READY_FOR_REVIEW"
        assert result["retries"] == 1
        assert page.locator("#last-new").input_value() == "Example"
        page.goto(fixture_url)
        page.locator("#last").fill("Existing different value")
        with pytest.raises(ValueError, match="conflicts with profile"):
            build_workflow(FixtureGateway(page, fixture_url, profile), profile).invoke({})
        assert page.locator("#last").input_value() == "Existing different value"
        browser.close()


def test_retry_budget_and_unsafe_next_are_bounded(fixture_url, monkeypatch):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(fixture_url)
        gateway = FixtureGateway(page, fixture_url, profile)
        attempts = []

        def stale(binding):
            attempts.append(binding.label)
            raise StaleObservationError("fixture changed")

        monkeypatch.setattr(gateway, "fill", stale)
        with pytest.raises(ValueError, match="retry budget exceeded"):
            build_workflow(gateway, profile).invoke({})
        assert len(attempts) == 3

        url = fixture_url.replace("application.html", "multistep.html")
        page.goto(url)
        page.locator("button[data-harness-next=experience]").evaluate("element => element.type = 'submit'")
        gateway = FixtureGateway(page, url, profile)
        with pytest.raises(ValueError, match="not a safe fixture navigation button"):
            build_workflow(gateway, profile).invoke({})
        assert gateway.current_step() == "personal"
        browser.close()


@pytest.mark.parametrize("kind, reason", [("login", "Manual login required"), ("captcha", "Manual CAPTCHA required"),
                                          ("consent", "Manual consent required")])
def test_handoff_pauses_before_controls_and_rechecks_after_manual_action(fixture_url, kind, reason):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    url = fixture_url.replace("application.html", f"handoff.html?kind={kind}")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(url)
        gateway = FixtureGateway(page, url, profile)
        graph = build_workflow(gateway, profile, checkpointer=InMemorySaver())
        config = {"configurable": {"thread_id": "manual-fixture"}}
        result = graph.invoke({}, config)
        assert result["status"] == "WAITING_FOR_INPUT"
        assert result["manual_handoff"] is True
        assert result["missing"] == [reason]
        assert result["bindings"] == []
        assert page.locator("#first").input_value() == ""
        assert page.locator("#password").input_value() == ""
        assert not page.locator("#consent-check").is_checked()
        if kind == "consent":
            page.locator("#consent-check").check()  # Simulate the human on the owned fixture.
        page.locator(f"#{kind} .manual-continue").click()
        result = graph.invoke(Command(resume={"reobserve": True, "same_session": True}), config)
        assert result["status"] == "READY_FOR_REVIEW"
        assert page.locator("#first").input_value() == "Alex"
        browser.close()


@pytest.mark.parametrize("mode", ["deterministic", "mock", "malformed", "forged"])
def test_agent_mapping_never_receives_values_or_bypasses_gateway(fixture_url, mode):
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    url = fixture_url.replace("application.html", "ambiguous.html")
    contexts = []

    def proposal(context):
        contexts.append(context.model_dump_json())
        if mode == "malformed":
            return "not JSON"
        return {"schema_version": 1, "observation_id": context.observation_id, "tool_name": "map_fields",
                "arguments": {"bindings": [{"field_id": context.fields[0].field_id, "profile_key": "personal.email"}]}}

    agent = None if mode == "deterministic" else ConservativeMockAgent() if mode == "mock" else ScriptedAgent(proposal)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto(url)
        result = build_workflow(FixtureGateway(page, url, profile), profile, agent=agent).invoke({})
        assert page.locator("#email").input_value() == "alex@example.invalid"
        assert page.locator("#unverified").input_value() == ""
        assert result["status"] == ("READY_FOR_REVIEW" if mode == "mock" else "WAITING_FOR_INPUT")
        assert page.locator("#given").input_value() == ("Alex" if mode == "mock" else "")
        assert result["agent_calls"] == (0 if mode == "deterministic" else 1 if mode == "mock" else 2)
        assert result["agent_errors"] == (2 if mode in {"malformed", "forged"} else 0)
        for serialized in contexts:
            assert "Alex" not in serialized and "alex@example.invalid" not in serialized
            assert "sponsorship" not in serialized
        if mode == "mock":
            assert any(ref["mapping_source"] == "agent" for ref in result["bindings"])
        browser.close()


def test_screening_draft_does_not_autofill(fixture_url, tmp_path, monkeypatch, capsys):
    url = fixture_url.replace("application.html", "screening.html")
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    profile.employment[0].description = "Implemented a synthetic API integration."
    database = tmp_path / "applications.sqlite3"
    store = ApplicationStore(database)
    application_id = store.create(profile, url)
    base = ["job-agent", "--database", str(database)]
    monkeypatch.setattr(sys, "argv", base + ["run", application_id, "--headless"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "WAITING_FOR_INPUT"
    request_id = store.show(application_id)["requests"][0]["request_id"]
    monkeypatch.setattr(sys, "argv", base + ["draft", application_id, request_id, "--fact-ref", "employment.exp_1.description"])
    main()
    assert json.loads(capsys.readouterr().out)["text"] == "Implemented a synthetic API integration."
    monkeypatch.setattr(sys, "argv", base + ["resume", application_id, "--headless"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "WAITING_FOR_INPUT"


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


def test_remembered_answer_review_and_revocation(fixture_url, tmp_path, monkeypatch, capsys):
    database = tmp_path / "applications.sqlite3"
    url = fixture_url.replace("application.html", "missing.html")
    store = ApplicationStore(database)
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    first = store.create(profile, url)
    base = ["job-agent", "--database", str(database)]
    monkeypatch.setattr(sys, "argv", base + ["run", first, "--headless"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "WAITING_FOR_INPUT"
    request_id = store.show(first)["requests"][0]["request_id"]
    store.answer(first, request_id, "+1 555 010 1234")
    approval = store.remember(first, request_id)

    second = store.create(profile, url)
    monkeypatch.setattr(sys, "argv", base + ["run", second, "--headless"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "READY_FOR_REVIEW"
    field = next(field for field in store.review(second)["payload"]["fields"] if field["fact_key"] == "personal.phone")
    assert field["approval_id"] == approval
    assert field["source"] == "approved_answer_memory"
    assert field["value"] == "+1 555 010 1234"
    store.revoke_approval(approval)
    assert store.show(second)["status"] == "NEEDS_REVIEW"
    assert store.review(second)["state"] == "INVALIDATED"
    assert store.approved_answers(store.create(profile, url)) == ()


@pytest.mark.parametrize("operator_action, expected", [("click", "SUBMITTED_CONFIRMED"),
                                                      ("close", "SUBMISSION_UNCERTAIN"),
                                                      ("edit", "SUBMISSION_UNCERTAIN")])
def test_manual_submission_requires_hash_and_visible_fixture_confirmation(fixture_url, tmp_path, monkeypatch, capsys,
                                                                          operator_action, expected):
    database = tmp_path / "applications.sqlite3"
    url = fixture_url.replace("application.html", "manual-submit.html")
    store = ApplicationStore(database)
    profile = ApplicantProfile.load(Path("profiles/example.synthetic.json"))
    application_id = store.create(profile, url)
    monkeypatch.setattr(sys, "argv", ["job-agent", "--database", str(database), "run", application_id, "--headless"])
    main()
    assert json.loads(capsys.readouterr().out)["status"] == "READY_FOR_REVIEW"
    review_hash = store.review(application_id)["payload_hash"]
    with pytest.raises(ValueError, match="hash does not match"):
        manual_handoff(store, application_id, "0" * 64, headless=True, operator=lambda page: None)

    def operator(page):
        assert page.locator("#manual-submit").is_enabled()
        if operator_action == "close":
            page.close()
            return
        if operator_action == "edit":
            page.locator("#first").evaluate("element => element.value = 'Changed after review'")
        page.locator("#manual-submit").click()  # Simulated human click on the controlled fixture only.

    if operator_action == "edit":
        with pytest.raises(ValueError, match="Review mismatch"):
            manual_handoff(store, application_id, review_hash, headless=True, operator=operator)
    else:
        assert manual_handoff(store, application_id, review_hash, headless=True, operator=operator) == expected
    saved = store.show(application_id)
    assert saved["status"] == expected
    if expected == "SUBMITTED_CONFIRMED":
        assert saved["submission"]["receipt"].startswith("synthetic-")
    else:
        assert saved["submission"]["receipt"] is None
    with pytest.raises(ValueError, match="no valid ready review"):
        manual_handoff(store, application_id, review_hash, headless=True, operator=lambda page: None)
