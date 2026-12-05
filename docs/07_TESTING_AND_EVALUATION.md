# 7. Testing and evaluation

How do we know the MPC answer is right, and that nothing leaks? There are three levels of
checks.

## Level 1: unit tests (fast, any OS, no MP-SPDZ)

```
python -m unittest -v test_reference test_owner_prep test_selection test_gateway
```

47 tests, a few seconds.

| File | What it checks |
|---|---|
| `test_reference.py` | The plain calculator: 9 vs 10 buyers, padding, cap, overlap between A and B, shipping and ties, zero stock, zero or negative scores, oversized input, wrong binding |
| `test_owner_prep.py` | Owner preparation: same layout as the oracle, duplicates, refunds and cap, inclusive dates, zero padding, limits, flat layout |
| `test_selection.py` | `select_sim.py` (the MPC algorithm in plain Python) vs `reference.py`: the SRS cases, plus **400 random supplier problems** and **150 random full decisions**. Also supplier quote validation |
| `test_gateway.py` | Registry, gateway, presets and web API, with a fake pipeline (see page 6) |

The key idea: `reference.py` and `select_sim.py` use **different algorithms** to compute the
same thing. If they agree on hundreds of random cases, the tricky MPC algorithm (tables,
penalty, packed keys, tournament) is very likely correct.

## Level 2: end-to-end MPC tests (Docker, real MP-SPDZ)

```
docker run --rm -v "${PWD}:/work/project" coe426-mpspdz python3 run_member2_tests.py
docker run --rm -v "${PWD}:/work/project" coe426-mpspdz python3 run_member3_tests.py
```

These run the **real** MPC programs with 3 real server processes and the real clients, then
compare every output with `reference.py`.

`run_member2_tests.py` (phase 1), 4 scenarios: `baseline`, `k9` (A has 9 buyers),
`k10` (exactly 10), `edges` (a full 64-row list, a refund down to 0, a second capped buyer,
a purchase outside the window, a refund-only token). For each one it checks:

1. marketing's report equals the oracle,
2. platform and retailer received **0 bytes** back,
3. no secret count or spend appears in any server or owner log (status and benchmark lines
   are allowed),
4. the secret handoff to phase 2 holds the right values (`handoff_check.mpc`, which reveals
   only a single yes or no bit).

`run_member3_tests.py` (both phases), 7 scenarios: `baseline`, `k9`, `zero_stock`, `tie`,
`no_positive` (scores 0 and -1), `one_feasible` (only A's 40 units fit in stock), and
`max_quantity` (100 units per campaign, 5,151 splits each, the worst case). It checks
procurement's and every supplier's view against the oracle and scans the logs for spends
and plan costs.

Results: 4 of 4 and 7 of 7 scenarios pass.

## Level 3: the evaluation (`evaluate_project.py`)

```
docker run --rm -v "${PWD}:/work/project" coe426-mpspdz python3 evaluate_project.py
```

It takes about 2 minutes and writes `evaluation/results.json` (raw numbers) and
`evaluation/REPORT.md` (tables). It answers the evaluation questions in the SRS (page 10).

| Section | What it does | Result |
|---|---|---|
| Correctness | 8 scenarios through the real pipeline; all 7 role views compared with the oracle | 8 of 8 match |
| Privacy | 9 vs 10 buyers; bytes received by owners; log scan for secret values; which fields each role gets | 9 is suppressed, 10 is released; owners get 0 bytes; logs clean |
| Performance | Compile time, first (cold) run, 5 warm runs, plain calculation time | Median **4.76 s** per full run (SRS limit: 120 s) |
| Scaling | Order sizes 10, 25, 50, 75, 100, 3 runs each | Data grows from 3.5 MB to 21.1 MB; the selection phase from 1.6 s to 2.7 s |
| Security level | The same measurements with the semi-honest protocol (section 5 of the report) | Malicious: 4.76 s per run; semi-honest: 3.18 s; both 8 of 8 correct |
| Trade-offs | Effect of the spend cap and of suppression | See below |

### What the numbers mean

All numbers below are for the default protocol, malicious security with abort.

- **4.76 s per run.** Warm runs reuse the already compiled programs. The time includes local
  preparation, starting the processes, and a fixed 1 s wait per phase for the servers to start
  listening. The first (cold) run, with compiling, took 6.73 s. The MPC part itself is about
  2.3 s (phase 1) + 1.8 s (phase 2).
- **About 1,685 times slower than plain Python** (2.8 ms). This is the cost of privacy.
  It's normal for MPC and still only a few seconds.
- **30 MB and 9.5 MB of traffic.** Comparisons are expensive in MPC (page 2). Phase 1 does
  16,384 secret equality tests.
- **Why time doesn't grow with order size.** All three servers are on one laptop, so the
  network is instant and fixed start-up costs dominate. Between real companies over the
  internet, the data and the about 319 to 387 rounds of messages would make larger cases slower.
- **Malicious vs semi-honest.** Catching cheating servers costs about 1.6 s more per run
  (4.76 s vs 3.18 s) and about 11 times more data, because every share carries a check
  value (MAC) that the servers verify.
- **Spend cap trade-off.** Campaign A drops from SAR 1,550 (uncapped) to SAR 1,450 (capped)
  because one buyer spent SAR 1,100. Privacy and fairness cost a little accuracy.
- **Suppression trade-off.** With 9 buyers, A would have scored SAR 190 but isn't allowed to
  win, so B wins. If B were also unprofitable, there would be no recommendation even though A
  was profitable. Privacy can cost a good decision.

### A real problem the evaluation found

The pipeline was saving the marketing client's console output, which printed its own report,
into the shared run logs. That broke the rule "no private results in logs". It was fixed in
`pipeline.py` (`UNLOGGED_CLIENTS`), and the evaluation now shows clean logs in all 8 runs.
This is a good example to mention: the evaluation actually tested privacy, it didn't just
measure speed.

### Test hardware

AMD Ryzen 5 4600H laptop, 8 CPUs and 11.7 GB RAM available to Docker, MP-SPDZ 0.4.0, all
three servers in one container.
