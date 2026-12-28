# Persistent Job Application Agent

Local-first application harness. The initial implementation operates on a synthetic loopback form with verified profile facts and stops at a review or missing-input status.

## Development demo

Requires Python 3.12 and uv. From the repository root:

```powershell
uv sync
uv run playwright install chromium
uv run python -m http.server 8765 --bind 127.0.0.1 --directory tests/fixtures
```

In a second terminal:

```powershell
uv run job-agent profiles/example.synthetic.json http://127.0.0.1:8765/application.html
uv run pytest
```

Development checks:

```powershell
uv run ruff check src tests evaluations
uv run mypy src/job_agent
uv run pytest
```

## Agent providers and benchmarks

The default remains deterministic. The optional mock provider demonstrates alternate field-label resolution through the same policy gateway:

```powershell
uv run job-agent demo profiles/example.synthetic.json http://127.0.0.1:8765/ambiguous.html --mock-agent
```

For an already installed local Ollama server and explicit model tag:

```powershell
uv run job-agent demo profiles/example.synthetic.json http://127.0.0.1:8765/ambiguous.html --ollama-model qwen3:4b
```

The provider receives field labels and permitted fact references. It does not receive the actual applicant profile values. `--model-context`, `--model-max-tokens`, `--model-timeout`, and `--ollama-port` configure bounded local inference.

To run the six-fixture headless benchmark:

```powershell
uv run python evaluations/runner.py --provider deterministic --output evaluations/reports/deterministic.json
uv run python evaluations/runner.py --provider mock --output evaluations/reports/mock.json
uv run python evaluations/runner.py --provider ollama --model qwen3:4b --output evaluations/reports/qwen3-4b.json
```

See [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md) for the versioned proposal contract and a custom Python agent example.

If a pending screening question asks for relevant experience, preview a factual extract from selected verified employment or project descriptions:

```powershell
uv run job-agent draft $application REQUEST_ID --fact-ref employment.exp_1.description
```

The preview records its source references and hash. It abstains if the question is unsupported or the selected profile description is absent. The draft remains a separate local preview requiring human review and does not automatically fill the screening form.

The draft is filled using exact verified labels. Unknown required fields cause `WAITING_FOR_INPUT`. The CLI prints fact references and stops at review. Real ATS adapters are planned.

To exercise a select, URL input, and synthetic PDF upload, run:

```powershell
uv run job-agent demo profiles/example.synthetic.json http://127.0.0.1:8765/extended.html --document-root tests/fixtures/documents
```

Document uploads require an explicit local root and an exact SHA-256 hash in the profile. The executor checks the PDF bytes before upload and verifies the selected file hash afterward. Multiple candidate resumes, absent approval, or missing hashes leave a required file field awaiting input.

The multi-step fixture includes a conditional city field, repeated education records with distinct IDs, employment fields, and a separate final review screen:

```powershell
uv run job-agent demo profiles/example.synthetic.json http://127.0.0.1:8765/multistep.html
```

The workflow re-observes each step and newly revealed control. It advances only through explicit fixture navigation buttons after required fields are verified. Stale observations may be retried twice; the workflow also caps observation rounds and attempted field actions.

## Stored applications

With the fixture server still running, create an application record and copy the printed ID:

```powershell
$application = uv run job-agent create profiles/example.synthetic.json http://127.0.0.1:8765/application.html
uv run job-agent run $application
uv run job-agent show $application
```

Profiles, application status, verified action references and missing-input requests are stored in a local SQLite database under `%LOCALAPPDATA%/job-agent-harness/` (or the user's local share directory on other platforms). Override the location using `job-agent --database PATH` before the subcommand. Existing profile revisions are immutable. LangGraph checkpoints use a separate SQLite file alongside the application database, with the same application ID as the checkpoint thread.

## Pause and resume

The third synthetic fixture requires a phone number. Start it with the same local server:

```powershell
$application = uv run job-agent create profiles/example.synthetic.json http://127.0.0.1:8765/missing.html
uv run job-agent run $application
uv run job-agent show $application
```

Copy the pending phone request ID from `show`. Enter the answer when prompted, then resume:

```powershell
uv run job-agent answer $application REQUEST_ID
uv run job-agent resume $application
uv run job-agent show $application
```

The answer is approved for this application only and leaves the canonical profile revision intact. The resumed workflow reopens the original URL, observes the current form and reconciles a fresh draft. An unknown screening question still requires manual handling.

To explicitly allow that answered request to be reused for another application at the exact same URL and profile revision, approve it separately:

```powershell
$approval = uv run job-agent remember $application REQUEST_ID --days 30
uv run job-agent answers demo-applicant
uv run job-agent forget-answer $approval
```

The `--days` expiry is optional. Reuse requires the same normalized question wording, fact key, URL and current profile revision. Revocation or expiry invalidates any ready review that depended on the approval. The approval list shows metadata; it omits the sensitive answer value.

If the process exits unexpectedly while an application is `RUNNING`, explicitly recover it:

```powershell
uv run job-agent recover $application
```

Recovery takes an OS-managed application lock, marks the abandoned run interrupted, and starts a fresh browser using the same thread and pinned profile. The action journal records verified bindings per run, and `show` lists the run history. A live worker holding the lock prevents another process from taking over the application.

## Manual browser intervention

Controlled fixtures are available at `handoff.html?kind=login`, `handoff.html?kind=captcha`, and `handoff.html?kind=consent`. For visible stored runs, the browser stays open at the manual gate. Complete the synthetic gate yourself, type `continue` in the CLI, and the workflow re-observes that live browser. Closing the browser preserves the waiting request; fresh resume rechecks the gate.

## Review and cancellation

```powershell
uv run job-agent review $application
uv run job-agent cancel $application
```

The review command displays the stored draft, including verified values, their sources, selected document hashes, profile revision and review hash. It contains applicant data, so inspect it locally. The ordinary `show` command displays review metadata and fact references. Importing a newer profile revision for the same applicant invalidates any review made from an older revision. Cancellation stops a created, paused, or review-ready application and closes pending requests.

The owned manual-submission fixture is separate. Create and run it normally, then inspect its review hash in `show` before explicitly requesting handoff:

```powershell
$application = uv run job-agent create profiles/example.synthetic.json http://127.0.0.1:8765/manual-submit.html
uv run job-agent run $application
uv run job-agent review $application
uv run job-agent handoff $application REVIEW_HASH
```

The CLI rebuilds and verifies the same draft, then enables the local fixture's manual button. It never clicks that button. After inspecting the draft, the operator may click it and return to the console to check the local confirmation. The status is `SUBMITTED_CONFIRMED` only when the fixture exposes its receipt and the draft still matches review. Missing confirmation, manual edits, or an abandoned submit handoff result in `SUBMISSION_UNCERTAIN`; the tool does not retry them. This demonstration is limited to the owned loopback fixture.
