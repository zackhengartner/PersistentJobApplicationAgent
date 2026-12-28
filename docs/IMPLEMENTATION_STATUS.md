# Implementation status

## Phase 0 — deterministic vertical slice

- [x] P0.01 Inspect workspace and initialize Git locally.
- [x] P0.02 Configure and resolve Python dependencies, lock and verification.
- [ ] P0.03 Configuration and local data isolation.
- [x] P0.04 Typed canonical profile, field observations and bindings (initial schema).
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

The first slice uses local forms with ordinary text controls, native selects, and PDF resume upload. SQLite records persist profile revisions, application status, verified fact references and pending user requests. Broader control support, durable graph checkpoints, and resumable human input are still pending. Review is a terminal CLI status with the browser held open in visible mode. Full isolation and configuration hardening remain open in P0.03.
