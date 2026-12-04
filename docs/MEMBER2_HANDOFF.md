# Campus Analytics Gateway: Member 2 handoff to Member 3

Member 2 computes, inside a three-party MPC (MP-SPDZ v0.4.0, `replicated-ring-party.x`, 64-bit ring, semi-honest):
for each campaign A and B, the secret distinct matched-buyer count, the secret capped matched spend, and the secret release flag (count ≥ 10).
It also delivers the release-gated report to the marketing client only.
Supplier optimisation and campaign selection are Member 3's part.

All data is synthetic (Member 1's fixtures). Every value below was produced by the commands in this file.

## Files

| File | Purpose |
|---|---|
| `owner_prep.py` | Local preparation, run by each owner on its own file only. The platform output is 64 `(active, token)` rows per campaign. The retailer output is 128 `(active, token, capped_spend)` rows. |
| `test_owner_prep.py` | Unit tests comparing `owner_prep` with `reference.prepare` and its edge cases. |
| `mpc/campus_lib.py` | MPC functions: client accept/input, `intersection_sum`, `release_rule`, `campaign_measures`, `send_marketing_report`, `export_for_member3`. |
| `mpc/campus_psi.mpc` | Main MPC program. |
| `mpc/handoff_check.mpc` | Test only. Reads the handoff shares as Member 3 would and reveals one bit: whether they equal the expected values. |
| `clients/gateway_client.py` | Clients: `platform` (C0), `retailer` (C1), `marketing` (C2), using MP-SPDZ's `ExternalIO/client.py` and the existing certificates in `MP-SPDZ/Player-Data`. |
| `run_member2_tests.py` | End-to-end runner for all scenarios. Writes `runs/<scenario>/…` and `runs/summary.json`. |

Member 1's `README.md`, `reference.py`, `test_reference.py`, `fixtures/` and `expected/` are unchanged.

## Run commands

From `Campus_Gateway`:

    python3 reference.py
    python3 -m unittest -v test_reference test_owner_prep
    python3 run_member2_tests.py            # compiles, runs 4 scenarios end to end (about 1 minute)

To run the baseline by hand (four terminals):

    # owners, each on its own machine and data
    python3 owner_prep.py platform --out runs/manual/platform_input.json
    python3 owner_prep.py retailer --out runs/manual/retailer_input.json

    # terminal 1 (from ../MP-SPDZ): compile and start the three operators
    ./compile.py -R 64 ../Campus_Gateway/mpc/campus_psi.mpc
    Scripts/ring.sh campus_psi

    # terminals 2-4 (from Campus_Gateway)
    python3 clients/gateway_client.py platform  --input runs/manual/platform_input.json
    python3 clients/gateway_client.py retailer  --input runs/manual/retailer_input.json
    python3 clients/gateway_client.py marketing --out   runs/manual/marketing_report.json

Clients connect to ports 14100–14102 (`PORT_BASE` in `campus_lib.py` and `gateway_client.py`).

## How the computation works

1. Each owner pads its own data locally (deduplicated exposures; window/SKU filter; purchases minus refunds, floored at 0, capped at 100,000 halalas; zero padding).
2. Clients secret-share their rows into the MPC. The operators never see tokens, flags or spend.
3. For each retailer row `j`: `hits_j = Σ_i p_act[i]·(p_tok[i] == r_tok[j])` over all 64×128 pairs. Then `matched_j = r_act[j]·(hits_j > 0)`.
   Both active flags multiply in, so padding rows (token 0) never match. `hits_j > 0` counts each buyer once.
4. `count = Σ matched_j`, `spend = Σ matched_j·r_spend[j]`, `eligible = (count ≥ 10)`. All are secret.
5. The marketing report is `[eligible, eligible·count, eligible·spend]` for A then B. It is sent with `sint.reveal_to_clients([MARKETING], …)`, so only client C2 can reconstruct it. When eligible = 0 the count and spend are exactly 0, and the client prints only `SUPPRESSED`.
6. `(spend_A, eligible_A, spend_B, eligible_B)` are written as secret shares for Member 3.

The program contains no `.reveal()`. Its `print_ln` calls print status text only.

## Secret-value interface for Member 3

**Option 1: separate MPC program (the hand-off between two computations, as tested).**
`campus_psi` writes four secret shares at position 0 of each operator's own `MP-SPDZ/Persistence/Transactions-P<i>.data`:

| Position | Value | Meaning |
|---:|---|---|
| 0 | `spend_A` | Capped matched spend for A in halalas, secret, **not gated** |
| 1 | `eligible_A` | Secret 0/1 release flag for A (count ≥ 10) |
| 2 | `spend_B` | Capped matched spend for B |
| 3 | `eligible_B` | Release flag for B |

Member 3's program reads them with:

    _, (spend_A, eligible_A, spend_B, eligible_B) = sint.read_from_file(0, 4)

Requirements: compile with `-R 64`, run with `Scripts/ring.sh` (the same `replicated-ring-party.x` protocol) and the same three operators and party numbers, after `campus_psi` finishes. Each `campus_psi` run overwrites positions 0–3.

**Option 2: same program.** `import campus_lib as gw` (see the `sys.path` line in `campus_psi.mpc`). Then `gw.campaign_measures(platform, retailer)` returns `{"A": {"count", "spend", "eligible"}, "B": {...}}`, all `sint`.

**Rules for Member 3:**
- `spend` is not gated. For example, in the k9 test `spend_A` = 120,000 with `eligible_A` = 0. A campaign may qualify only if `eligible = 1`, so gate it inside MPC, for example `score_ok = eligible * feasible * (score > 0)`.
- Do not `reveal()` `spend`, `eligible` or any intermediate value. Reveal only the authorised outputs (procurement plan, supplier awards) to their clients.
- `count` is not in the persisted handoff because selection does not need it.

## Expected vs actual (from `python3 run_member2_tests.py`, 2026-12-04)

| Scenario | What it covers | Expected (reference.py) | Actual (MPC → marketing) | Result |
|---|---|---|---|---|
| baseline | Duplicate exposures (1, 15); repeat purchase and refund (token 2); cap (token 1: 110,000 → 100,000); padding; A/B overlap (tokens 15–18); exposed without purchase (200, 14); unexposed buyer (310) | A RELEASED 18 / 145,000; B RELEASED 23 / 185,000 | A RELEASED 18 / 145,000; B RELEASED 23 / 185,000 | passed |
| k9 | A has 9 matches | A SUPPRESSED; B 23 / 185,000 | A SUPPRESSED; B 23 / 185,000 | passed |
| k10 | A has 10 matches | A RELEASED 10 / 122,500 | A RELEASED 10 / 122,500 | passed |
| edges | 64 distinct exposures with no padding, plus duplicates; refund bringing a buyer to 0 (still matched); second capped buyer from repeat purchases; out-of-window purchase; refund-only token | A RELEASED 19 / 242,500; B 23 / 185,000 | A RELEASED 19 / 242,500; B 23 / 185,000 | passed |

Each scenario also ran these checks, and all passed in all four scenarios:

| Check | Result |
|---|---|
| All three operators and three clients exit with 0 | passed |
| Platform client received 0 bytes after sending input (from each of the 3 operators) | passed |
| Retailer client received 0 bytes after sending input | passed |
| Operator logs P0–P2 and owner client logs contain none of the scenario's counts or spends (benchmark metric lines excluded) | passed |
| Member 3 handoff shares equal (spend, eligible) for A and B (`handoff_check` revealed 1) | passed |
| Handoff check rejects a wrong value (spend_A = 145,001 → `HANDOFF_CHECK 0`, run by hand) | passed |
| `reference.py` and `test_reference` (9 tests) still pass | passed |
| `test_owner_prep` (9 tests) | passed |

## Pending (not verified)

| Item | Status |
|---|---|
| Integration with Member 3's selection code reading the handoff shares | pending (Member 3) |
| Operators on separate machines and networks (all runs used one laptop, one administrator) | pending |
| Malicious security. The protocol is semi-honest. The MPC does not check that `active` is 0/1 or that tokens and spend are in range, so it relies on honest owner preparation. | pending / out of current scope |
| Authentication beyond TLS client certificates C0–C2 (e.g. replay protection, run binding inside MPC) | pending |
| MP-SPDZ prints "Order of memory instructions not preserved" when compiling. It comes from MP-SPDZ's own `reveal_to_clients` and `write_to_file` (the stock `bankers_bonus` example also triggers it), not from the matching code. All end-to-end results above are correct. | noted, not a failure |

Marketing learns the exact released count and spend, and whether a campaign was suppressed, by design. As Member 1's README notes, exact authorised outputs still permit inferences.
