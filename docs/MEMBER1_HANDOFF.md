# Campus Analytics Gateway — Member 1 handoff to Member 2

This package supplies the public run configuration, fictional owner inputs, and independent plaintext evaluator for the COE426 Campus Analytics Gateway SRS (v1.0). The evaluator is a test oracle for comparing your MPC results. It reads all inputs on a trusted test machine. Use synthetic data only. The role selector displays expected fields and provides no authentication or cryptographic protection.

## Run the baseline

Extract the ZIP, open a terminal in the folder containing reference.py, and run:

    python reference.py

Python 3.8+; standard library only. On systems that use python3, substitute python3. A successful run prints a PASS for all seven role views. Run the additional checks with:

    python -m unittest -v test_reference

To inspect an individual expected business view:

    python reference.py --role marketing
    python reference.py --role procurement
    python reference.py --role S3

## Inputs and integration

| Owner | File in fixtures/ | Purpose |
|---|---|---|
| Coordinator | manifest.json | Frozen sample run, SKU, snapshot, policy, recipient roles, inclusive campaign windows, ad costs and planned quantities. |
| Platform | platform.json | Exposure token lists keyed by campaign. Duplicate exposures count once. |
| Retailer | retailer.json | Synthetic ledger with date, SKU, buyer token and signed transaction amount. |
| Suppliers | S1.json, S2.json, S3.json | One bound quote per file. Price and shipping are in halalas. Stock is in units. |

All money fields are integer halalas (100 halalas = SAR 1). The fixture uses fictional November windows, positive buyer tokens, and negative rows for refunds. A buyer qualifies with a positive purchase in the window. Refunds in that window reduce the buyer's spend, floored at zero. Each buyer is capped at 100,000 halalas per campaign after aggregation. A buyer may occur in both windows. Do not sum the counts as a unique audience.

For each campaign the oracle's prepare function returns two lists. The platform layout is 64 rows of (active, token); the retailer layout is 128 rows of (active, token, capped_spend). Active is 1 for a real row and 0 for padding. Padded fields are zero. In the MPC implementation each owner prepares only its own input locally. Never use this combined oracle as the input coordinator. Member 2 computes secret matched count, secret capped spend and secret release flag; Member 3 needs the secret spend and release flag for selection. Marketing receives count and spend only when the count reaches 10.

## Expected results from SRS page 9

| Campaign | Matched buyers | Capped spend (SAR) | Order quantity | Supplier split S1/S2/S3 | Landed cost (SAR) | Ad cost (SAR) | Score (SAR) |
|---|---:|---:|---:|---|---:|---:|---:|
| A | 18 | 1,450 | 40 | 25 / 15 / 0 | 810 | 200 | 440 |
| B | 23 | 1,850 | 60 | 25 / 35 / 0 | 1,210 | 250 | 390 |

This full table and expected/baseline.json are synthetic test evidence for developers. Marketing gets only campaign reports. Procurement receives A, 40 units, the winning split and landed cost of 81,000 halalas. Each supplier receives only its own award. The platform and coordinator see completion status. Suppressed reports omit count and spend. A no-recommendation output omits plan details and gives each supplier zero units.

The oracle enumerates all nonnegative integer splits, checks stock, and charges shipping once per used supplier. Equal-cost plans use the lexicographically smallest (S1,S2,S3) split. Only feasible campaigns with a released report and a positive score qualify. A wins an equal positive campaign score.

## Privacy assumptions for the team

The intended private system assumes semi-honest parties and at most one curious operator among three independent compute operators. Local roles can inspect their own inputs and authorized results. True matches, losing plans, quotes, raw spend and intermediate results stay private in the intended MPC computation. Exact authorized outputs still permit inferences. Running the three processes on one laptop demonstrates functionality under a common administrator. This Member 1 package verifies expected arithmetic and output shapes. MPC privacy, authentication, replay controls and performance require later integration tests.
