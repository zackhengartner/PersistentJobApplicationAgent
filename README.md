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

The draft is filled using exact verified labels. Unknown required fields cause `WAITING_FOR_INPUT`. The CLI prints fact references and never clicks a submit control. Durable resumption, document uploads and real ATS adapters are planned.

## Stored applications

With the fixture server still running, create an application record and copy the printed ID:

```powershell
$application = uv run job-agent create profiles/example.synthetic.json http://127.0.0.1:8765/application.html
uv run job-agent run $application
uv run job-agent show $application
```

Profiles, application status, verified action references and missing-input requests are stored in a local SQLite database under `%LOCALAPPDATA%/job-agent-harness/` (or the user's local share directory on other platforms). Override the location using `job-agent --database PATH` before the subcommand. Existing profile revisions are immutable. An application can be started once in this milestone, and resuming a paused or interrupted application will be added separately.
