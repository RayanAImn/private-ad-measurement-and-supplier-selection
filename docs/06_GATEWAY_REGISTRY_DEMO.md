# 6. Gateway, run registry and demo page

Pages 4 and 5 describe the two MPC programs. This page describes the system around them: the
code that runs them in order, makes sure each job runs **only once**, stores each role's
result separately, and shows it on a web page.

```
 web/index.html  (browser, role switcher)
       |  HTTP
 webapp.py       (small web server, one run at a time)
       |
 gateway.py      (approve -> run once -> store results per role)
   |        \
 registry.py   pipeline.py  (prepare inputs -> phase 1 -> phase 2)
 (SQLite)           |
                MP-SPDZ servers + clients
```

Everything uses only Python's standard library (no Flask, no extra packages).

## `pipeline.py`: run one job through both phases

`run_job(fixtures, work)` is the function that actually does a run. In order:

1. **Check MP-SPDZ is present.** If not: error `MPC_BACKEND_MISSING`.
2. **Read the public parameters** from the manifest (`supplier_prep.public_params`).
3. **Local preparation.** Runs `owner_prep.py` for platform and retailer, and
   `supplier_prep.py` for S1, S2, S3, each as a **separate process** that reads only its own
   file. Outputs go to `work/inputs/`.
4. **Phase 1.** Compiles `campus_psi`, then `_phase(...)` starts the 3 servers
   (`Scripts/sy-rep-ring.sh campus_psi`, chosen in `mpc_security.py`), waits 1 second for them to listen, then starts the
   platform, retailer and marketing clients, and waits for all of them to finish.
5. **Phase 2.** Compiles `campus_select` with the 4 public numbers, then starts the servers
   and the S1, S2, S3 and procurement clients the same way.
6. **Collect the views.** Reads each client's output file. Platform and coordinator get
   `{"state": "COMPLETED"}`.
7. **Return** the 7 views and the timings (preparation, measurement, selection, total).

Details worth knowing:

- **Errors use safe codes only.** Any failure raises `PipelineError` with a generic code
  (`INPUT_REJECTED`, `COMPILE_FAILED`, `MPC_FAILED`, `TIMEOUT`, ...). An error message never
  contains data.
- **Timeout:** each step has 300 seconds. Any process still running is killed.
- **Logs never contain results.** The servers' and owners' console output goes to
  `work/logs/`. The marketing and procurement clients print their own result on their own
  console, so their output is **thrown away** (`UNLOGGED_CLIENTS`), not saved in shared logs.
  The evaluation caught this problem and it was fixed.
- **Ports:** phase 2 uses a different server port (`port + 20`) from phase 1, so the two
  never clash.

## `registry.py`: the run registry (SQLite)

The SRS requires that each approved job produces **one** committed result (FR-09, NFR-04).
Running the same job twice could leak information: for example, run it, change one buyer,
run it again, and compare. The registry prevents that.

It is a small SQLite database (`store/registry.sqlite`) with two tables:

| Table | Holds |
|---|---|
| `runs` | One row per job: `run_id`, `scope_hash`, `state`, `error_code`, timestamps, `lease_until`, `attempts`, `timings` |
| `events` | An audit trail: who did what and when (CREATED, APPROVED, STARTED, COMPLETED, refusals, ...) |

It stores **status only, never business values** (no spend, no costs, no awards). A test
checks this.

### States

```
DRAFT -> APPROVED -> RUNNING -> COMPLETED
                        |
                        v
                      FAILED -> RUNNING (retry)
```

### The scope hash: stopping "same job, new name" tricks

`scope_hash(manifest)` = SHA-256 of the manifest **without** its `run_id`. It identifies what
the job really is (product, snapshot, dates, quantities, costs).

| Situation | Result |
|---|---|
| New run_id, new settings | Accepted: DRAFT, then APPROVED |
| Same run_id, same settings again | Fine, nothing changes |
| Same run_id, **changed** settings | Refused: `MODIFIED_SCOPE` |
| **New** run_id, settings identical to an existing job | Refused: `RELABELED_SCOPE` |

The last rule is why each demo preset has its own `snapshot` value: otherwise the "9 buyers"
preset would look like a renamed copy of the baseline.

### `begin`: claiming a run

- If the run is COMPLETED: returns `"COMPLETED"` and nothing is computed again. The event
  `REPEAT_RETURNED_COMMITTED` is logged.
- If it is RUNNING and its **lease** (600 s) hasn't expired: refused with `RUN_IN_PROGRESS`.
  So two people can't start the same job at the same time.
- Otherwise: state becomes RUNNING, `attempts` goes up by 1, and the lease is set to now + 600 s.
  If the process crashes, the lease eventually expires and the run can be retried.

Every change happens inside `BEGIN IMMEDIATE` transactions, which lock the database for
writing. Two threads can't both "win" the start (a test runs this with parallel threads).

`complete(run_id, timings)` and `fail(run_id, code)` finish a RUNNING run.

## `gateway.py`: approve, run once, store per role

`Gateway.execute(fixtures)`:

1. Reads the manifest and checks it (valid parameters, safe `run_id` made of letters, digits,
   `-` and `_`). If not valid: `INVALID_CONFIGURATION`.
2. `registry.approve(manifest)`.
3. `registry.begin(run_id)`. If already COMPLETED, it returns the status straight away.
4. **Recovery:** if all 7 result files already exist (the process crashed after saving
   results but before marking COMPLETED), it marks the run COMPLETED without computing again.
5. Otherwise it calls `pipeline.run_job`, then:
   - writes the 7 views to `store/results/<run_id>.staging/`,
   - renames the staging folder to `store/results/<run_id>/` in one step,
   - only **then** marks the run COMPLETED.

   This order ("commit results, then mark complete") means COMPLETED always has its results.
6. On error: marks the run FAILED with the safe code. No result files are released.
7. Always (`finally`): deletes the working folder (`store/work/<run_id>`) with its inputs,
   shares and logs (NFR-06: no working copies left behind).

`Gateway.view(run_id, role)` returns **only that role's file**, and only if the run is
COMPLETED. An unknown role gives `UNAUTHORIZED_ROLE`; a missing or unfinished run gives
`NOT_AVAILABLE`.

Command line:

```
python3 gateway.py run [--fixtures DIR]     approve and run (or return the committed result)
python3 gateway.py status [RUN_ID]          public status
python3 gateway.py view RUN_ID ROLE         one role's result
python3 gateway.py reset --yes              delete store/ (demo data only)
```

## `demo_presets.py`: the four demo scenarios

Each preset copies Member 1's fixtures and changes one thing:

| Preset | run_id | Change | Expected result |
|---|---|---|---|
| baseline | demo-001 | none | A wins: 40 units, S1 25 / S2 15 / S3 0, SAR 810 |
| a_below_threshold | demo-002-k9 | Platform's A list is tokens 1 to 9 | A **SUPPRESSED**, B wins: 60 units, SAR 1,210 |
| no_stock | demo-003-nostock | All suppliers have stock 0 | No recommendation, all awards 0 |
| equal_scores | demo-004-tie | A's ad cost becomes SAR 250 | Both scores SAR 390, A wins the tie |

`build(name, store)` writes the changed files to `store/presets/<name>/fixtures/` and gives each
a distinct `run_id` and `snapshot`.

## `webapp.py`: the web server

A small `ThreadingHTTPServer` (standard library). Endpoints:

| Request | Answer |
|---|---|
| `GET /` | The page `web/index.html` |
| `GET /api/presets` | The 4 scenarios |
| `GET /api/runs` | Public status of every run, the active run, and the last refusal |
| `POST /api/run {"preset": NAME}` | Starts the run in a background thread, answers at once (202) |
| `GET /api/view?run=ID&role=ROLE` | That role's result only |

- A lock allows **one MPC job at a time** on this machine. A second click while running gets
  `RUN_IN_PROGRESS`.
- If the registry refuses a job (for example a relabel), the refusal is remembered and shown
  on the page.
- Request logging is switched off, so no request data ends up in a log.
- **Important limitation:** choosing a role on the page is a demo convenience, **not a
  login**. Anyone using the page can switch roles. The server still serves one role's file
  per request and never combines views, but in a real system each role would sign in.

## `web/index.html`: the page

Plain HTML and JavaScript, no framework.

- **View as:** 7 role buttons. Switching role reloads the view for the selected run.
- **Request a run:** the 4 preset buttons (disabled while a run is active).
- **Runs table:** run id, state, attempts, total time, note (for example "Results committed"
  or a refusal reason). It refreshes every 1.5 s while a run is active.
- **Role view:** drawn by `render(role, view)`:
  - marketing: one tile per campaign with revenue and buyer count, or "Suppressed";
  - procurement: "Repeat campaign A", quantity, landed cost and a supplier table, or "No
    recommendation";
  - a supplier: "Your award: N units";
  - platform and coordinator: "COMPLETED" only.
- **Kept private from this role:** a fixed list per role explaining what it does *not* see.
  This list is useful to point at during the presentation.

Money is shown as SAR with 2 decimals (`sar(h)` divides halalas by 100).

## How to start the demo

From the project folder, with Docker Desktop running:

```
docker run --rm -d --name coe426-demo -p 127.0.0.1:8000:8000 -v "${PWD}:/work/project" coe426-mpspdz python3 webapp.py --host 0.0.0.0
```

Open http://localhost:8000. Stop it with `docker stop coe426-demo`. To start from an empty
registry, delete the `store/` folder first (or `python3 gateway.py reset --yes` in the container).

`test_gateway.py` tests all of this without MP-SPDZ, using a fake pipeline: states, single
commit, relabel and modified refusals, the lease, parallel starts, failure and retry,
recovery, view rules, "no business values in the registry", presets, and the web API.
