# Run registry, gateway and demo page

## Start the demo (Docker)

From the repo root (PowerShell), after `docker build -t coe426-mpspdz docker`:

    docker run --rm -d --name coe426-demo -p 127.0.0.1:8000:8000 -v "${PWD}:/work/project" coe426-mpspdz python3 webapp.py --host 0.0.0.0

Open http://localhost:8000. Stop it with `docker stop coe426-demo`. To start the demo from a clean
store, first run `docker run --rm -v "${PWD}:/work/project" coe426-mpspdz python3 gateway.py reset --yes`.

On the page: pick a scenario under **Request a run** (each one runs both MPC phases, about 5 to 6 s),
click the run in the table, then switch **View as** between roles. Each role sees only its own
result, and the box at the bottom lists what that role cannot see.

| Preset | Run id | Expected outcome |
|---|---|---|
| SRS example | demo-001 | Marketing: A 18 / SAR 1,450.00, B 23 / SAR 1,850.00. Decision owner: A, 40 units, 25/15/0, SAR 810.00 |
| A has 9 matched buyers | demo-002-k9 | Marketing: A suppressed. Decision owner: B, 60 units, 25/35/0, SAR 1,210.00 |
| No supplier stock | demo-003-nostock | Decision owner: no recommendation. Every supplier: 0 units |
| Equal scores | demo-004-tie | Both scores SAR 390: A wins |

The same commands work without the page:

    python3 gateway.py run [--fixtures DIR]
    python3 gateway.py status [RUN_ID]
    python3 gateway.py view RUN_ID ROLE

## Files

| File | Purpose |
|---|---|
| `registry.py` | SQLite run registry. States DRAFT, APPROVED, RUNNING, COMPLETED, FAILED. Status and metadata only. |
| `pipeline.py` | Runs both MPC phases for one job (owner prep, `campus_psi`, supplier prep, `campus_select`). Safe error codes. |
| `gateway.py` | Approve, claim, run, commit role-scoped results, then mark COMPLETED. CLI. |
| `demo_presets.py` | Four demo jobs built from Member 1's fixtures, each with its own run id and snapshot. |
| `webapp.py`, `web/index.html` | Standard-library web server and the role-based page. |
| `test_gateway.py` | 16 tests: registry rules, recovery, access rules, presets, web API (stand-in pipeline, no MPC). |

## Rules enforced (SRS FR-09, NFR-04, NFR-06, AT-07, AT-08)

- **One committed outcome per scope.** The scope is the manifest without its run id. Re-approving the same manifest is a no-op. The same scope under a new run id is refused (`RELABELED_SCOPE`); a known run id with changed settings is refused (`MODIFIED_SCOPE`).
- **No concurrent execution.** Starting a RUNNING job is refused (`RUN_IN_PROGRESS`); 8 threads racing for one job give exactly one start. A crashed job can be retried after its lease (600 s).
- **No recomputation.** Requesting a COMPLETED job returns the committed result (the registry logs `REPEAT_RETURNED_COMMITTED`).
- **Commit before COMPLETED.** Role files are written to a staging folder, moved into `store/results/<run_id>/`, then the run is marked COMPLETED. If a crash happens in between, the next request finds the results and marks the run `RECOVERED` without recomputing.
- **Failures release nothing.** A failed job has no result files; any role asking gets `NOT_AVAILABLE`.
- **Role-scoped results.** One file per recipient. The registry database contains no counts, spends, costs or awards (checked by a test).
- **No working copies.** `store/work/<run_id>/` (prepared inputs, client logs) is deleted after every attempt.

## Verified (Docker, MP-SPDZ v0.4.0, Windows 11, 2026-12-04)

- `gateway.py run` with real MPC: COMPLETED in 5.7 s (preparation 0.4 s, measurement 2.4 s, selection 2.9 s, including compiles). The repeat returned the committed result with attempts = 1. A relabeled manifest was refused.
- Web page: all four presets ran through real MPC (5.3 to 6.0 s each) with the expected outcomes above; `role=admin` was refused.

## Limits

Choosing a role on the page is a demo convenience, not authentication: one local process serves every view. Real deployment would need authenticated role clients (the MPC clients already use TLS client certificates). All three operators run in one container, under one administrator.
