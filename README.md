# Private Ad Measurement and Supplier Selection

COE 426 (Data Privacy) term project: private campaign measurement and supplier selection.

A retailer picks which of two ad campaigns to repeat, using:

1. **Private intersection-sum (PIS)** in MPC: matched-buyer count and capped spend per campaign, suppressed below 10 matches.
2. **Private supplier optimization** in MPC: least-cost feasible split of the order across 3 suppliers with private price, stock and shipping.
3. **Campaign selection**: score = capped spend - ad cost - landed cost; highest positive score wins, else `NO_RECOMMENDATION`.

Privacy techniques (course slides): additive/replicated **secret sharing** (deck 03), 3-party **MPC** with malicious security with abort (deck 05), and a **PSI** variant (deck 07). Backend: Python + MP-SPDZ v0.4.0 (`sy-rep-ring-party.x`, 64-bit ring; the faster semi-honest `replicated-ring-party.x` is available with `CAMPUS_SECURITY=semi-honest`, see `mpc_security.py`).

**New to the code? Start with the [code guide](docs/README.md).** It explains every part in plain language, in reading order, and ends with a presentation guide.

## Layout

| Path | Purpose | Author |
|---|---|---|
| `fixtures/`, `expected/` | Synthetic run manifest, owner inputs, expected outputs (SRS page 9) | Member 1 |
| `reference.py`, `test_reference.py` | Plaintext oracle that computes the correct answers, plus tests | Member 1 |
| `owner_prep.py`, `test_owner_prep.py` | Each owner's local preparation: dedupe, window filter, refunds, cap, padding to 64/128 rows | Member 2 |
| `mpc/campus_lib.py`, `mpc/campus_psi.mpc` | MPC private intersection-sum and 10-buyer release rule | Member 2 |
| `mpc/handoff_check.mpc` | Test only: checks the secret shares handed to Member 3 | Member 2 |
| `clients/gateway_client.py` | Platform, retailer and marketing clients (MP-SPDZ external I/O) | Member 2 |
| `run_member2_tests.py` | End-to-end MPC tests (baseline, k9, k10, edges) | Member 2 |
| `supplier_prep.py` | Each supplier's local quote validation; public job parameters | Member 3 |
| `mpc/select_lib.py`, `mpc/campus_select.mpc` | MPC supplier optimization and campaign selection | Member 3 |
| `clients/select_client.py` | Supplier (S1..S3) and procurement clients | Member 3 |
| `select_sim.py`, `test_selection.py` | Plaintext mirror of the MPC selection and its tests | Member 3 |
| `run_member3_tests.py` | End-to-end MPC tests for both phases (7 scenarios) | Member 3 |
| `docker/` | MP-SPDZ v0.4.0 image and run instructions | |
| `mpc_security.py` | One setting for the MPC protocol (malicious by default, or semi-honest) and compile options | |
| `registry.py`, `gateway.py`, `pipeline.py` | SQLite run registry and the orchestrator that runs both MPC phases once per job | |
| `webapp.py`, `web/index.html`, `demo_presets.py` | Role-based demo page and its four scenarios | |
| `test_gateway.py` | Registry, gateway and web API tests | |
| `evaluate_project.py`, `evaluation/` | Evaluation script and its results ([REPORT.md](evaluation/REPORT.md)) | |
| `docs/` | [Code guide](docs/README.md): how the code works, page by page, plus the presentation guide | |
| `SRS.pdf`, `term-project-guidelines.pdf` | Requirements spec and course guidelines | |

## Run

Plaintext oracle and unit tests (any OS, Python 3.8+, standard library only):

    python reference.py
    python -m unittest -v test_reference test_owner_prep test_selection test_gateway

MPC tests need MP-SPDZ. Easiest on any OS: Docker, see [docker/README.md](docker/README.md). Otherwise Linux or macOS with MP-SPDZ in a folder named `MP-SPDZ` **next to** this repo folder:

    python3 run_member2_tests.py      # measurement only
    python3 run_member3_tests.py      # measurement + selection (first: Scripts/setup-clients.sh 7)

**Demo page:** see [docker/README.md](docker/README.md) and [docs/06_GATEWAY_REGISTRY_DEMO.md](docs/06_GATEWAY_REGISTRY_DEMO.md) (one `docker run`, then open http://localhost:8000).

## Status

| Part | Status |
|---|---|
| Manifest, fixtures, plaintext oracle | Done (Member 1) |
| Private intersection-sum + release rule | Done (Member 2); MPC tests pass in Docker on Windows |
| Supplier optimization + campaign selection in MPC | Done (Member 3); 7 MPC scenarios pass, worst case 1.8 s |
| Procurement and supplier output clients | Done |
| MP-SPDZ Docker environment | Done (`docker/`) |
| Run registry (SQLite), gateway, role-based demo page | Done; 4 demo scenarios run through real MPC |
| Evaluation | Done: [evaluation/REPORT.md](evaluation/REPORT.md) (8/8 scenarios correct; warm run median 4.76 s with malicious security, 3.18 s semi-honest) |
| Slides | Not started |
