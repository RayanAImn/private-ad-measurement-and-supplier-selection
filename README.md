# Private Ad Measurement and Supplier Selection

COE 426 (Data Privacy) term project: private campaign measurement and supplier selection.

A retailer picks which of two ad campaigns to repeat, using:

1. **Private intersection-sum (PIS)** in MPC: matched-buyer count and capped spend per campaign, suppressed below 10 matches.
2. **Private supplier optimization** in MPC: least-cost feasible split of the order across 3 suppliers with private price, stock and shipping.
3. **Campaign selection**: score = capped spend - ad cost - landed cost; highest positive score wins, else `NO_RECOMMENDATION`.

Privacy techniques (course slides): additive/replicated **secret sharing** (deck 03), 3-party semi-honest **MPC** (deck 05), and a **PSI** variant (deck 07). Backend: Python + MP-SPDZ v0.4.0 (`replicated-ring-party.x`, 64-bit ring).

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
| `docs/` | Member handoff notes | Members 1, 2 |
| `SRS.pdf`, `term-project-guidelines.pdf` | Requirements spec and course guidelines | |

## Run

Plaintext oracle and unit tests (any OS, Python 3.8+, standard library only):

    python reference.py
    python -m unittest -v test_reference test_owner_prep

MPC tests need Linux or macOS (on Windows: WSL Ubuntu or Docker) with MP-SPDZ compiled in a folder named `MP-SPDZ` **next to** this repo folder:

    python3 run_member2_tests.py

See [docs/MEMBER2_HANDOFF.md](docs/MEMBER2_HANDOFF.md) for the manual four-terminal run.

## Status

| Part | Status |
|---|---|
| Manifest, fixtures, plaintext oracle | Done (Member 1) |
| Private intersection-sum + release rule | Done (Member 2); MPC verified on a teammate's machine, not yet on Windows |
| Supplier optimization + campaign selection in MPC | Not started (Member 3) |
| Procurement and supplier output clients | Not started |
| Run registry (SQLite), role-based UI | Not started |
| Evaluation, slides | Not started |
