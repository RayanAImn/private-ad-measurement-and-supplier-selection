# 3. Data and local preparation

This page covers everything that happens **before** MPC: the input files, the plain
calculator used for checking, and the preparation each owner runs on its own machine.

Files: `fixtures/*.json`, `expected/baseline.json`, `reference.py`, `owner_prep.py`,
`supplier_prep.py`.

## The input files (`fixtures/`)

All data is fictional. Money is always in **halalas** (SAR 1 = 100 halalas), stored as whole
numbers so there are no rounding problems. For example, `20000` means SAR 200.

| File | Owner | Content |
|---|---|---|
| `manifest.json` | coordinator (public) | The job settings everyone agrees on: product, dates, quantities, ad costs, list of suppliers and roles |
| `platform.json` | ad platform (private) | `exposures`: list of tokens that saw A, and that saw B |
| `retailer.json` | retailer (private) | `transactions`: date, token, product, amount (negative = refund) |
| `S1.json`, `S2.json`, `S3.json` | each supplier (private) | `price` per unit, `stock` in units, `shipping` fee |

A **token** is a number that stands for one person. Both the platform and the retailer use
the same token for the same person, which is how "saw the ad" can be matched with "bought".
The real person's identity never appears.

**Binding.** Every file repeats three fields: `sku`, `snapshot` and `run_id`. They must be
equal to the manifest's values, otherwise the file is rejected. This stops someone from
mixing data from another job or another product into this run.

## `reference.py`: the plain calculator (the "oracle")

Written by Member 1. It computes the full answer in ordinary Python, **with no privacy at
all**. It reads every file, which the real system never does. It exists only to check the
MPC results in tests.

Read this file first: it is the clearest description of *what* the project computes.

| Function | What it does |
|---|---|
| `load_inputs(folder)` | Reads the 6 JSON files |
| `validate(...)` | Checks ranges (quantity 1 to 100, price 1 to 100,000, stock 0 to 100, shipping 0 to 500,000) and that every file is bound to the manifest |
| `prepare(tokens, ledger, sku, config)` | Builds the padded rows for one campaign (same rules as `owner_prep.py`, see below) |
| `measure(exposure_slots, buyer_slots)` | Count and total spend of buyers whose token is in the audience, using a normal Python set |
| `best_order(quantity, quotes)` | Tries every split (x1, x2, x3) with two nested loops and keeps the cheapest that fits the stock. Ties are broken by the smaller split in order (x1 first, then x2) |
| `evaluate(...)` | Runs everything and returns the 7 role views. A campaign is skipped if suppressed (fewer than 10) or if no split fits. It wins only if its score is **strictly** higher than the best so far, which starts at 0. So scores of 0 or less never win, and on a tie A (checked first) keeps the win |

Run it with `python reference.py`. It checks its own answer against
`expected/baseline.json` and prints `PASS`.

`test_reference.py` tests it: the 9 and 10 buyer boundary, padding, the cap, ties,
zero stock, zero or negative scores, inputs that are too large, and wrong bindings.

## `owner_prep.py`: what the platform and retailer do locally

Written by Member 2. Each owner runs it on **its own** data only:

```
python owner_prep.py platform --out platform_input.json
python owner_prep.py retailer --out retailer_input.json
```

The platform branch reads only `manifest.json` and `platform.json`. The retailer branch reads
only `manifest.json` and `retailer.json`. Neither ever sees the other's file.

### Platform preparation (`prepare_platform`)

For each campaign:

1. Remove duplicate tokens (a person who saw the ad twice counts once).
2. Make one row `(1, token)` per distinct token. The `1` means "active row".
3. Add `(0, 0)` padding rows until there are exactly **64** rows.

If there are more than 64 distinct tokens, it raises an error.

### Retailer preparation (`prepare_retailer`)

For each campaign:

1. Keep only rows for the right product (`sku`) with a date **inside** the campaign window
   (the first and last day count).
2. Add up each token's amounts: purchases are positive, refunds are negative.
3. A token is a **buyer** only if it had at least one positive purchase in the window. A
   token with only a refund is not a buyer.
4. Each buyer's spend is clamped: below 0 becomes 0, above **100,000** halalas (SAR 1,000)
   becomes 100,000. This is the spend cap.
5. Make one row `(1, token, capped_spend)` per buyer, then add `(0, 0, 0)` padding up to
   exactly **128** rows.

**Why padding?** The MPC servers see how many values each client sends. If the platform sent
19 rows, everyone would learn the audience had 19 people. With padding, every run sends
exactly 64 and 128 rows per campaign, whatever the real numbers are.

**Why 64 and 128 exactly?** They are fixed, public maximums that everyone agrees on before
the run (Member 1's `reference.py` uses the same limits). They must be fixed for padding to
work. They are small because Phase 1 compares every platform row with every retailer row, so
its cost grows with the two sizes **multiplied**: 64 x 128 = 8,192 secret comparisons per
campaign, about 2.3 s and 30 MB for both campaigns. Ten times bigger lists would mean 100
times more work.

**What if there are more than 64 people (or 128 buyers)?** The run is **refused before
anything is computed**: preparation stops with an error, the pipeline reports
`INPUT_REJECTED`, the run is marked FAILED, and nobody receives a result. Extra people are
never silently dropped, because that would give a wrong answer. A real system with large
audiences would raise the limits and use a more efficient PSI method (for example hashing
into buckets or secure sorting) instead of comparing every pair.

**Why the cap here and not in MPC?** The retailer is allowed to see its own customers'
spending, so capping locally reveals nothing new and keeps the MPC program simpler and
cheaper.

### `flatten`: turning rows into the numbers MPC receives

MPC receives a flat list of integers, not JSON. `flatten` writes campaign A's rows then
campaign B's rows, each row field by field:

```
platform:  a1, t1, a2, t2, ... (64 rows of A) ..., then 64 rows of B      = 2 x 64 x 2  = 256 numbers
retailer:  a1, t1, s1, a2, t2, s2, ... (128 rows of A) ..., then B        = 2 x 128 x 3 = 768 numbers
```

The MPC program reads them back in exactly this order (`receive_platform` and
`receive_retailer` in `mpc/campus_lib.py`).

`test_owner_prep.py` checks: same layout as the oracle, duplicates count once, repeat
purchases and refunds, the cap, the inclusive window, zero padding, size limits, binding,
and the flat layout.

## `supplier_prep.py`: what each supplier does locally

Written for Member 3. Each supplier runs it on its own quote:

```
python supplier_prep.py S1 --out S1_input.json
```

`supplier_input(manifest, quote, role)`:

1. Checks the quote is really from this supplier (`quote["supplier"] == role`).
2. Checks the binding (`sku`, `snapshot`, `run_id`).
3. Checks ranges: price 1 to 100,000 halalas, stock 0 to 100 units, shipping 0 to 500,000.
4. Outputs three integers: `[price, stock, shipping]`. That is all the supplier sends into MPC.

`public_params(manifest)` returns `[quantity_A, quantity_B, ad_cost_A, ad_cost_B]`. These four
numbers are **public** (everyone agreed on them in the manifest). They're given to the phase 2
MPC program when it is compiled, so the program's shape (how many splits to try) depends only
on public information. For the baseline: `[40, 60, 20000, 25000]`.

**Why check ranges?** The MPC program relies on numbers staying within limits. For example,
the "impossible split" penalty (2^24) only works if every real cost is smaller. A huge fake
price could break that. Checking ranges before input keeps the MPC math safe.
