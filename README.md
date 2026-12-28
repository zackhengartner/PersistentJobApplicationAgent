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
