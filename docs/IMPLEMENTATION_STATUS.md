# Implementation status

## Phase 0 — deterministic vertical slice

- [x] P0.01 Inspect workspace and initialize Git locally.
- [x] P0.02 Configure and resolve Python dependencies, lock and verification.
- [x] P0.03 Ruff, mypy and pytest; synchronous Playwright and LangGraph runtime conventions.
- [ ] P0.04 Typed canonical profile, field observations, bindings and application graph state implemented. Normalized job/event models are deferred to discovery.
- [x] P0.05 Synthetic profile and harmless PDF resume fixture.
- [x] P0.06 Profile validation and approved PDF document root resolution with hash verification.
- [x] P0.07 Initial SQLite schema, migration history, profile revisions, application records, verified action journal, and pending requests.
- [x] P0.08 Local representative form fixtures, including required text, select, URL and file controls, with review status.
- [x] P0.09 Initial Playwright session and observations.
- [x] P0.10 Adapter registry and generic loopback fixture adapter.
- [x] P0.11 Deterministic text, select and single-resume mappings.
- [x] P0.12 Validated fill, read-back, and approved PDF upload with selected-file hash verification.
- [x] P0.13 Gateway checks origin, execution stage, current field and verified profile binding; no submission operation.
- [x] P0.14 Initial LangGraph workflow through review or missing-input status.
- [x] P0.15 CLI create/run/show with stored review-only results.
- [x] P0.16 Unit and browser integration tests (17 passed).
- [x] P0.17 Reproducible demo commands in README.

Python 3.12.13 is available through uv. Git is available. GPU/RAM inspection was unavailable in the execution environment. Observed free disk was approximately 220 GB. GitHub remote configured as `zackhengartner/PersistentJobApplicationAgent`.

## Verification

- `uv sync --python 3.12` resolved and installed dependencies; `uv.lock` records the resolved versions.
- `python -m playwright install chromium` succeeded using the system certificate store (`NODE_USE_SYSTEM_CA=1`).
- `python -m pytest` returned **5 passed in 9.23s**, including synthetic browser review, missing required input, non-loopback rejection and deterministic mapping checks.
- After adding SQLite and stored CLI commands, `python -m pytest` returned **8 passed in 5.91s**. The additional tests cover database reopen, immutable profile revisions, and the complete CLI create/run/show sequence against the local browser fixture.
- After the profile, document and gateway changes, `python -m pytest -x` returned **17 passed in 8.61s**. Browser tests verify approved upload, select mapping, absent document authorization, forged bindings and rejection of writes at review. Unit tests cover date precision, strict authorization answers, path traversal and hash mismatch.

The first slice uses local forms with ordinary text controls, native selects, and PDF resume upload. SQLite records persist profile revisions, application status, verified fact references and pending user requests. Review remains a terminal status with the browser held open in visible mode. Phase 1 extends the baseline with durable graph checkpoints and scoped human input.

## Phase 1 — durable individual application

- [x] P1.01 SQLite LangGraph checkpointing with application/thread linkage.
- [x] P1.02 Initial human interrupt, typed application-scoped phone response, request IDs and duplicate-response checks.
- [x] P1.03 Explicit reusable approved answer memory with exact question, URL, fact, profile revision, optional expiry, and revocation.
- [x] P1.04 Initial immutable review artifact and hash, profile revision pinning/invalidation, cancel/status.
- [x] P1.05 Browser lifecycle, cross-process application lock, fresh browser re-observation on paused resume and explicit abandoned-run recovery (loopback fixtures).
- [x] P1.06 Verified action journal with per-run binding deduplication and interrupted-run history.
- [x] P1.07 Bounded stale-observation retries, browser timeouts, observation/action and graph recursion budgets.
- [x] P1.08 Multi-step fixture, conditional city field, repeated education and employment records, separate review screen.
- [x] P1.09 Controlled manual login/CAPTCHA/consent handoff with live-browser re-observation.
- [x] P1.10 Explicit review-hash manual submission handoff and read-only confirmation on owned fixture.
- [x] P1.11 Restart and interruption tests (waiting/resume, isolation, cancellation, abandoned-run recovery, abrupt worker termination and uncertain fixture outcomes).
- [x] P1.12 Architecture, transitions and test report updates.

`uv add langgraph-checkpoint-sqlite --python 3.12` resolved version 3.2.0 and regenerated the lockfile. `python -m pytest -x` returned **18 passed in 41.66s**. The new integration test invokes the CLI in separate processes and verifies that the checkpoint omits raw binding values, the request belongs to its application, identical duplicate answers are safe, conflicting answers are rejected, and the resumed application reaches verified review with the same thread ID. Crash recovery from an active browser operation remains pending.

After implementing hashed review artifacts and cancellation, `python -m pytest -x` returned **20 passed in 38.02s**. Tests verify review provenance for the supplied application-specific answer, review invalidation on a newer profile revision, and cancellation before response or resume. Stored review payloads are local and intentionally contain verified values for user inspection. Status output exposes only references and the review hash.

After adding cross-process locking, explicit abandoned-run recovery and per-attempt journals, `python -m pytest -x` returned **22 passed in 54.28s**. The browser integration tests simulate an abandoned run with an existing paused checkpoint, confirm that a concurrent process cannot take the lock, and kill an actual browser worker process while the fixture request is pending. Recovery re-observes the fixture and reaches review with the same thread ID, while interrupted runs remain in the history.

Development tooling: Ruff 0.17.8 and mypy 2.5.0 are locked development dependencies. `ruff check src tests` returned all checks passed; `mypy src/job_agent` returned no issues in 11 source files; `python -m pytest -x` returned **22 passed in 50.57s**. A clean `uv sync --locked --python 3.12` also succeeded. The architecture document describes the current workflow, persistence boundaries, lifecycle and security scope.

Multi-step and bounded recovery: `ruff check src tests` and `mypy src/job_agent` passed. `python -m pytest -x` returned **26 passed in 71.98s**. New browser tests exercise conditional controls, repeated records with duplicate labels and stable IDs, a separate review screen, a missing required second-step question, stale field ID re-observation, existing-value conflict preservation, retry exhaustion and rejection of a submit-type navigation button.

Reusable answer memory: Ruff and mypy passed (12 source files); `python -m pytest -x` returned **29 passed in 65.31s**. Tests verify explicit approval, exact question wording, URL and revision scope, expiry, application-specific defaults, remembered-answer browser review provenance and invalidation of a review after revocation.

Manual handoff and controlled confirmation: Ruff and mypy passed (13 source files); `python -m pytest -x` returned **36 passed in 78.75s**. Tests verify that login, CAPTCHA and consent fixtures pause before protected controls are written and proceed after simulated human intervention and live re-observation. The manual submission fixture checks the exact review hash, rebuilds the draft, requires a simulated human fixture action for confirmation, rejects altered review values and records closed/abandoned handoffs as uncertain. The full Phase 1 exit is now verified against local synthetic fixtures. Real employer forms and account sessions remain outside this milestone.

## Phase 2 — agent/provider integration

- [x] P2.01 Versioned synchronous `ApplicationAgent` protocol and typed mapping/input/abstention decisions.
- [x] P2.02 Mock provider and rejection of malformed, stale, out-of-scope and disallowed proposals.
- [ ] P2.03 Agent graph node for bounded alternate-label mapping implemented; permitted screening draft work pending.
- [ ] P2.04 Ollama structured loopback transport implemented and tested against a mock HTTP service; actual local runtime/model compatibility pending.
- [x] P2.05 Configurable local model tag, context, output, timeout, call and retry budgets.
- [x] P2.06 Bounded observation and fact-key context with no applicant values sent to the provider.
- [x] P2.07 Initial extractive screening draft with explicitly selected verified description references, provenance/hash, and abstention; draft-only human review boundary.
- [ ] P2.08 Six-fixture benchmark implemented; deterministic and mock baseline reports recorded, actual 4B and 8B GPU runs pending.
- [ ] P2.09 Optional hosted provider pending explicit authorization and billing/data-sharing configuration.
- [x] P2.10 Python custom agent example in `docs/AGENT_GUIDE.md`.

Baseline benchmark results on six controlled fixtures: deterministic **23/25 verified facts, 5/6 matching statuses, zero unexpected facts**; mock **25/25 verified facts, 6/6 matching statuses, zero unexpected facts**. Individual case latency is recorded in `evaluations/reports/`. These are synthetic baseline measurements. Local-model VRAM and latency measurements require an installed model runtime.

Screening draft preview: the CLI generates a local, extractive draft only for supported relevant-experience questions and explicitly selected profile description references. Unsupported questions, missing evidence and sensitive fact keys abstain. A draft never becomes a filled field automatically. `show` exposes draft metadata and hash while `draft` displays the local text for human inspection.

Verification: `ruff check src tests evaluations` returned all checks passed; `mypy src/job_agent` returned no issues in 16 source files; `python -m pytest -x` returned **51 passed in 84.38s**. The local provider transport was exercised against a mock HTTP server, including strict structured proposals, installed-model checks, local-only requests, response metrics and rejection of cloud-model metadata. No Ollama executable was found in the inspected environment, and the default loopback API was not reachable, so actual 4B/8B inference and GPU benchmarks remain outstanding.
