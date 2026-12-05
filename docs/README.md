# Code guide

These pages explain the whole project in plain language: what each file does, why it was
written that way, and how the parts connect. They assume no MPC background. Read them in
order the first time; each page builds on the one before.

| # | Page | What you learn | Read time |
|---|---|---|---|
| 1 | [The big picture](01_BIG_PICTURE.md) | The business problem, the 7 roles, the two phases, what is private | 10 min |
| 2 | [MPC basics for this project](02_MPC_BASICS.md) | Secret sharing, MP-SPDZ, `sint`, clients, why the code looks "strange" | 15 min |
| 3 | [Data and local preparation](03_DATA_AND_PREPARATION.md) | The fixture files, the plain calculator, what each owner does before MPC | 15 min |
| 4 | [Phase 1: private measurement](04_PHASE1_MEASUREMENT.md) | How matched buyers and spend are computed without anyone seeing the lists | 15 min |
| 5 | [Phase 2: supplier choice and decision](05_PHASE2_SUPPLIER_SELECTION.md) | How the cheapest supplier split and the winning campaign are found in secret | 20 min |
| 6 | [Gateway, registry and demo page](06_GATEWAY_REGISTRY_DEMO.md) | How a run is approved, executed once, stored, and shown per role | 15 min |
| 7 | [Testing and evaluation](07_TESTING_AND_EVALUATION.md) | How we know it is correct and private, and what the numbers mean | 10 min |
| 8 | [Presentation guide](08_PRESENTATION_GUIDE.md) | Who explains what, a demo script, and likely questions with answers | 15 min |

## One-minute summary

A retailer ran two ad campaigns (A and B) on an ad platform and wants to know which one to
repeat. Answering needs three kinds of data that nobody wants to share:

- the **ad platform** knows who saw each ad,
- the **retailer** knows who bought and how much,
- three **suppliers** each know their own price, stock and shipping fee.

The project computes the answer with **secure multi-party computation (MPC)**: three
compute servers each hold random-looking pieces (shares) of the data. Together they compute
the result, but no single server ever sees a real value. Each role then receives only the
small result it is allowed to see.

The calculation has two phases, both inside MPC:

1. **Measurement** (private intersection-sum): for each campaign, count the buyers who saw
   the ad and add up their spend. Hide the result if fewer than 10 buyers matched.
2. **Supplier choice and decision**: find the cheapest way to split the order across the
   three suppliers, compute each campaign's profit, and recommend the better one (or none).

## Which files matter most

If you only have time for a few files, read these, in this order:

| File | Why it matters |
|---|---|
| `reference.py` | The whole calculation in about 100 lines of normal Python. Easiest way to understand *what* is computed |
| `mpc/campus_lib.py` | Phase 1 in MPC: *how* the measurement is done privately |
| `mpc/select_lib.py` | Phase 2 in MPC: *how* the supplier split and decision are done privately |
| `pipeline.py` | Runs everything in the right order |

Everything else supports these: input preparation, network clients, the run registry, the
web page and the tests.

## Glossary

| Term | Meaning here |
|---|---|
| MPC | Secure multi-party computation: several servers compute a function on data none of them can see |
| Share | One random-looking piece of a secret number. Pieces add up to the real number |
| `sint` | "Secret integer": MP-SPDZ's type for a value that exists only as shares |
| Operator / party | One of the 3 compute servers (P0, P1, P2) running the MPC program |
| Client | A program that sends private input to the operators or receives a private output (C0 to C6) |
| Semi-honest | Security model: servers follow the protocol but may try to learn from what they see |
| Malicious security (with abort) | Security model we use: a server may cheat in any way; cheating is detected and the run stops without a result |
| MAC | Message authentication code: a secret check value attached to each share so tampering is detected |
| Fixture | A fictional example data file used for tests and the demo |
| Halala | 1/100 of a Saudi riyal. All money in the code is in halalas (integers, no decimals) |
| Oracle | `reference.py`: a plain, non-private calculator used only to check answers in tests |
| Padding | Adding empty rows so the input size is always the same and reveals nothing |
| Release threshold | A campaign result is shown only if at least 10 buyers matched |
| Split / plan | How many units each supplier supplies, for example (25, 15, 0) |
| Landed cost | Cost of goods plus shipping for a split |
| Run / job | One approved execution of the whole calculation, identified by a `run_id` |
