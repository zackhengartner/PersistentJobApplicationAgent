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

The draft is filled using exact verified labels. Unknown required fields cause `WAITING_FOR_INPUT`. The CLI prints fact references and stops at review. Durable resumption and real ATS adapters are planned.

To exercise a select, URL input, and synthetic PDF upload, run:

```powershell
uv run job-agent demo profiles/example.synthetic.json http://127.0.0.1:8765/extended.html --document-root tests/fixtures/documents
```

Document uploads require an explicit local root and an exact SHA-256 hash in the profile. The executor checks the PDF bytes before upload and verifies the selected file hash afterward. Multiple candidate resumes, absent approval, or missing hashes leave a required file field awaiting input.

## Stored applications

With the fixture server still running, create an application record and copy the printed ID:

```powershell
$application = uv run job-agent create profiles/example.synthetic.json http://127.0.0.1:8765/application.html
uv run job-agent run $application
uv run job-agent show $application
```

Profiles, application status, verified action references and missing-input requests are stored in a local SQLite database under `%LOCALAPPDATA%/job-agent-harness/` (or the user's local share directory on other platforms). Override the location using `job-agent --database PATH` before the subcommand. Existing profile revisions are immutable. An application can be started once in this milestone, and resuming a paused or interrupted application will be added separately.
