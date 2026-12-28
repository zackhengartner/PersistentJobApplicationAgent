# Implementation status

## Phase 0 — deterministic vertical slice

- [x] P0.01 Inspect workspace and initialize Git locally.
- [x] P0.02 Configure and resolve Python dependencies, lock and verification.
- [ ] P0.03 Configuration and local data isolation.
- [ ] P0.04 Typed schemas (initial profile and field observations implemented).
- [ ] P0.05 Synthetic profile and resume fixture (profile implemented).
- [ ] P0.06 Profile validation and document root resolution.
- [x] P0.07 Initial SQLite schema, migration history, profile revisions, application records, verified action journal, and pending requests.
- [ ] P0.08 Local form and review fixture (initial HTML added).
- [x] P0.09 Initial Playwright session and observations.
- [ ] P0.10 Adapter registry.
- [x] P0.11 Initial deterministic mappings for name, email and phone.
- [ ] P0.12 Validated fill, read-back, and upload.
- [ ] P0.13 Tool policy and state permissions.
- [x] P0.14 Initial LangGraph workflow through review or missing-input status.
- [x] P0.15 CLI create/run/show with stored review-only results.
- [x] P0.16 Initial unit and browser integration tests (5 passed).
- [ ] P0.17 Demo and reproducible setup.

Python 3.12.13 is available through uv. Git is available. GPU/RAM inspection was unavailable in the execution environment. Observed free disk was approximately 220 GB. GitHub remote configured as `zackhengartner/PersistentJobApplicationAgent`.

## Verification

- `uv sync --python 3.12` resolved and installed dependencies; `uv.lock` records the resolved versions.
- `python -m playwright install chromium` succeeded using the system certificate store (`NODE_USE_SYSTEM_CA=1`).
- `python -m pytest` returned **5 passed in 9.23s**, including synthetic browser review, missing required input, non-loopback rejection and deterministic mapping checks.
- After adding SQLite and stored CLI commands, `python -m pytest` returned **8 passed in 5.91s**. The additional tests cover database reopen, immutable profile revisions, and the complete CLI create/run/show sequence against the local browser fixture.

The first slice uses three text-control types and an in-process graph. SQLite records now persist profile revisions, application status, verified fact references and pending user requests. Full profile schema, document uploads, richer controls, adapter registry, durable graph checkpoints, and resumable human input are still pending. Review is a terminal CLI status with the browser held open in visible mode.
