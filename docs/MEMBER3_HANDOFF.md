# Member 3: private supplier optimization and campaign selection

Runs after Member 2's `campus_psi` on the same three operators (MP-SPDZ, `replicated-ring-party.x`, 64-bit ring, semi-honest). It reads the secret handoff `(spend_A, eligible_A, spend_B, eligible_B)`, takes the three supplier quotes as private client inputs, and releases only:

- **procurement**: recommended campaign, quantity, S1/S2/S3 split and landed cost, or `NO_RECOMMENDATION`;
- **each supplier**: its own award quantity (0 for no award or no recommendation).

## Files

| File | Purpose |
|---|---|
| `supplier_prep.py` | Run by each supplier on its own quote: checks binding (SKU, snapshot, run id) and ranges, writes `[price, stock, shipping]`. `public_params()` gives the public compile arguments. |
| `mpc/select_lib.py` | MPC functions: `accept_clients`, `receive_quotes`, `read_measures`, `best_plan`, `choose_campaign`, `send_outputs`. |
| `mpc/campus_select.mpc` | Main MPC program. Arguments: `quantity_A quantity_B ad_cost_A ad_cost_B`. |
| `clients/select_client.py` | Clients S1 (C3), S2 (C4), S3 (C5), procurement (C6). |
| `select_sim.py` | Plaintext mirror of `select_lib.py`, step by step, for tests only. |
| `test_selection.py` | 13 tests: mirror vs `reference.py` (SRS case, ties, zero stock, k9, no positive score, one feasible campaign, 400 random plans, 150 random full decisions) and supplier input validation. |
| `run_member3_tests.py` | End-to-end runner: Member 2 phase, then the selection phase, for 6 scenarios. |

## How the computation works

1. **Capacity tables.** For each supplier and each public quantity v = 0..Q: `cap[v] = (v <= stock)` (one vectorized secret comparison per supplier) and `cost[v] = price * v + shipping * [v > 0]` (local: secret times public).
2. **All splits.** For x1 = a, the candidates x2 = 0..Q-a form one vector block; x3 = Q - a - x2. S3's tables are stored in reverse so each block is a contiguous slice. `feasible = cap1[x1] * cap2[x2] * cap3[x3]`, `cost = cost1[x1] + cost2[x2] + cost3[x3]`. (Q+1)(Q+2)/2 candidates: 861 for Q = 40, 1,891 for Q = 60, at most 5,151.
3. **Minimum with SRS tie rule.** Infeasible splits get +2^24 (above any real cost). Each candidate's key is `masked_cost * 2^13 + position`, so keys are distinct and the smallest key is the cheapest split, first in lexicographic order on ties. A halving reduction (about 13 rounds of vectorized comparisons) finds it. `feasible = best_cost < 2^24`.
4. **Decision.** `score = spend - ad_cost - landed_cost`; a campaign qualifies if `eligible * feasible * (score > 0)`. B wins only with a strictly higher score; otherwise A. All outputs are multiplied by the pick bits, so with no recommendation every field is exactly 0.
5. **Outputs.** `reveal_to_clients` to procurement (7 values) and to each supplier (1 value). No `.reveal()` in the program.

The loop schedule depends only on the public quantities. Which splits are feasible, the costs, the winner and the losing plan stay secret.

## Run

One-time, in MP-SPDZ: `Scripts/setup-clients.sh 7` (client certificates C0..C6).

    python3 -m unittest -v test_selection
    python3 run_member3_tests.py

Manual run after `campus_psi` (see MEMBER2_HANDOFF.md), from MP-SPDZ:

    ./compile.py -R 64 ../<repo>/mpc/campus_select.mpc 40 60 20000 25000
    Scripts/ring.sh campus_select-40-60-20000-25000

and from the repo, one terminal each:

    python3 supplier_prep.py S1 --out runs/manual/S1_input.json      (same for S2, S3)
    python3 clients/select_client.py S1 --input runs/manual/S1_input.json --out runs/manual/S1_view.json
    python3 clients/select_client.py procurement --out runs/manual/procurement_view.json

## Verified vs pending

| Item | Status |
|---|---|
| Algorithm logic (plaintext mirror vs independent oracle, 31 unit tests in total) | passed on Windows, 2026-12-04 |
| `campus_select` compiled and run in MP-SPDZ, `run_member3_tests.py` | **pending**: MP-SPDZ not yet installed on this machine |
| Timing (SRS target: full run in 120 s or less) | pending |
| Malicious security, range checks inside MPC | out of scope (semi-honest, as for Member 2) |

Leakage by design: procurement learns the winning plan and its cost; a supplier learns its own award, and with its own quote may infer something about competitors. Losing plans and quotes are not released.
