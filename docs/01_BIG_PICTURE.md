# 1. The big picture

## The business question

A retailer sells one product (SKU `CAMPUS-01`). It ran two one-week ad campaigns on an ad
platform:

| Campaign | Dates | Ad cost | If repeated, order this many units |
|---|---|---|---|
| A | 1 to 7 Nov 2026 | SAR 200 | 40 |
| B | 8 to 14 Nov 2026 | SAR 250 | 60 |

The question: **which campaign should we repeat, and from which suppliers should we buy
the stock?** For each campaign we want:

```
score = revenue from buyers who saw the ad  -  ad cost  -  cheapest cost of buying the stock
```

The campaign with the higher positive score wins. If neither score is positive, the answer
is "no recommendation".

## Why this needs privacy

Three groups each hold a piece of the answer, and none of them wants to hand it over:

| Data owner | Private data | Why they won't share it |
|---|---|---|
| Ad platform | Which users saw campaign A and which saw B | User privacy, business secret |
| Retailer | Every purchase: who, when, how much, refunds | Customer privacy, sales figures |
| Suppliers S1, S2, S3 | Unit price, stock available, shipping fee | Competitors must not see each other's prices |

Normally you would pick one company to collect everything. That company would then see
everyone's secrets. This project avoids that with **MPC**: the data is split into
meaningless pieces, and three compute servers work on the pieces. The real numbers are never
put back together anywhere, except for the small final results, and each result goes only to
the role allowed to see it.

## The seven roles

Each role has a client ID (used by MP-SPDZ to tell clients apart) and a strict list of what
it may receive.

| Role | Client ID | Sends into MPC | Receives |
|---|---|---|---|
| platform | C0 | Its exposure lists (who saw A, who saw B) | Only "COMPLETED" |
| retailer | C1 | Its purchase totals per buyer | Nothing during the run |
| marketing (retailer's marketing team) | C2 | Nothing | Per campaign: matched-buyer count and capped spend, or "SUPPRESSED" |
| S1, S2, S3 | C3, C4, C5 | Own price, stock, shipping | Only its own award (how many units to ship) |
| procurement (decision owner) | C6 | Nothing | Winning campaign, quantity, the split across suppliers, landed cost |
| coordinator | none | Approves the job settings | Only "COMPLETED" |

Things **nobody** ever receives: which individual buyers matched, any single buyer's spend,
any supplier's price or stock, the losing campaign's plan.

## The flow, end to end

```
 Each owner, on its own machine (normal Python, no MPC yet)
 ----------------------------------------------------------
 platform.json  --owner_prep.py-->     64 rows per campaign  (active, token)
 retailer.json  --owner_prep.py-->    128 rows per campaign  (active, token, capped spend)
 S1/S2/S3.json  --supplier_prep.py--> [price, stock, shipping]

 Phase 1: measurement            (MPC program mpc/campus_psi.mpc)
 ----------------------------------------------------------------
 platform + retailer send their rows as secret shares
   -> for each campaign: count matched buyers, sum their capped spend
   -> release only if count >= 10
   -> marketing receives the report
   -> spend and "released?" flag stay SECRET, saved for phase 2

 Phase 2: supplier choice and decision   (MPC program mpc/campus_select.mpc)
 ---------------------------------------------------------------------------
 S1, S2, S3 send their quotes as secret shares
   -> for each campaign: try every split of the order, keep the cheapest feasible one
   -> score = spend - ad cost - landed cost, pick the better positive score
   -> procurement receives the recommendation
   -> each supplier receives its own award
```

Two details are important:

- **The two phases are separate MPC programs, but secrets do not leave MPC between them.**
  Phase 1 writes each server's own *shares* of the spend and the release flag to a file.
  Phase 2 reads those shares back. Nobody ever sees the spend of a suppressed campaign, yet
  phase 2 can still use it correctly (it is multiplied by the release flag, which is 0).
- **Each owner prepares only its own data.** The platform's code never opens the retailer's
  file, and each supplier opens only its own quote.

## The baseline example, worked by hand

This is the example from the SRS (page 9), and the files in `fixtures/` contain it.
Seeing the numbers once makes the rest of the code much easier to follow.

**How we judge whether a campaign was good (read this first).**
A campaign is judged by one simple question: **did the people who saw the ad go on to buy
the product?** Phase 1 answers it for each campaign by matching the platform's list of people
who saw the ad with the retailer's list of people who bought, and gives two numbers:

- **Count:** how many people both saw the ad *and* bought (the "matched buyers").
- **Capped spend:** how much those matched buyers spent in total (the revenue the ad brought).

People who bought without seeing the ad, or saw the ad without buying, are ignored.

But more buyers does not automatically mean a better campaign. Phase 2 turns the revenue
into **profit** by subtracting what the campaign costs:

```
score (profit) = capped spend of matched buyers  -  ad cost  -  cost of buying the stock
```

The campaign with the higher positive score is the better one. In this example B brings
**more** buyers (23 vs 18) and more revenue, but A **wins** because it is cheaper to run and
to supply.

(Limitation: this gives the ad credit for every purchase by someone who saw it, even if that
person would have bought anyway. Measuring the true effect would need a control group of
people who did not see the ad. The SRS, and this project, use the simpler measure.)

**Phase 1, campaign A (1 to 7 Nov):**
- The platform says **tokens** (code numbers, each one standing for one real person so no
  names appear; the platform and the retailer use the same token for the same person, which
  is how "saw the ad" is matched with "bought") 1 to 18 and 200 saw ad A. Token 1 is listed
  twice, so it counts once.
- The retailer's purchases in that week: token 1 spent SAR 1,100, tokens 2 to 17 spent SAR 25
  each, token 18 spent SAR 50, and token 310 bought but never saw the ad (it isn't in the
  platform's list, so it doesn't count). Token 200 saw the ad, but its purchase was a different
  product, so it doesn't count either.
- Matched buyers: tokens 1 to 18 (people who both saw ad A and bought the product), which is
  **18 buyers** (at least 10, so released).
- Spend is capped at SAR 1,000 per buyer, so token 1 counts as SAR 1,000, not 1,100.
- Capped spend = 1,000 + 16 x 25 + 50 = **SAR 1,450**.

**Phase 1, campaign B (8 to 14 Nov):** 23 matched buyers, capped spend **SAR 1,850**.

**Phase 2, cheapest supplier split:**

| Supplier | Price per unit | Stock | Shipping (paid once if used) |
|---|---|---|---|
| S1 | SAR 18 | 25 | SAR 40 |
| S2 | SAR 20 | 35 | SAR 20 |
| S3 | SAR 22 | 50 | SAR 10 |

- A needs 40 units. Cheapest: 25 from S1 + 15 from S2 = (25 x 18 + 40) + (15 x 20 + 20) = **SAR 810**.
- B needs 60 units. Cheapest: 25 from S1 + 35 from S2 = **SAR 1,210**.

**Decision:**
- Score A = 1,450 - 200 - 810 = **SAR 440**
- Score B = 1,850 - 250 - 1,210 = **SAR 390**
- A wins. Procurement gets "repeat A, 40 units, S1 = 25, S2 = 15, S3 = 0, SAR 810". S1 learns
  "25", S2 learns "15", S3 learns "0".

The expected output for all 7 roles is stored in `expected/baseline.json`.

## The privacy rules built into the calculation

| Rule | Where in the code | Why |
|---|---|---|
| Release only if at least 10 buyers matched | `RELEASE_THRESHOLD` in `mpc/campus_lib.py` | A count of 1 or 2 could identify individual people (similar in spirit to k-anonymity) |
| Cap each buyer's spend at SAR 1,000 | `SPEND_CAP` in `owner_prep.py` | One big spender can't dominate the result or be spotted from it |
| Pad inputs to a fixed size (64 and 128 rows) | `owner_prep.py` | The size of the input doesn't reveal how many users or buyers exist |
| Every output is "gated" | `choose_campaign` in `mpc/select_lib.py` | With no recommendation, all output fields are exactly 0, so nothing leaks |
| Each role gets its own result only | `send_outputs` in `mpc/select_lib.py`, `gateway.view` | Suppliers can't see each other's awards |
| No private values in logs | `pipeline.py`, checked by the tests | Logs are often shared; they must contain only status lines |

## What the project does *not* claim

Be ready to say these honestly in the presentation:

- **Malicious security with abort, not more.** A server that cheats (sends wrong values) is
  detected and the run stops with no result. But a cheating server can still make the run
  fail on purpose. (We started with the faster semi-honest protocol, which assumes servers
  follow the program; it is still available with `CAMPUS_SECURITY=semi-honest`.)
- **No two servers may collude.** With replicated secret sharing among 3 servers, any 2 of
  them together can rebuild the secrets. Security relies on at least 2 of the 3 operators
  being honest and separate.
- **In the demo, all 3 servers run in one Docker container on one laptop.** The cryptography
  is real, but the separation of three independent organisations is only simulated.
- **Results themselves leak something.** For example, a supplier that knows its own price and
  award can guess a little about competitors. MPC protects the inputs, not the meaning of the
  allowed outputs.
- **Synthetic data only.**

## Which course topics this uses

| Course deck | Topic | Where |
|---|---|---|
| 03 | Secret sharing (additive / replicated) | How every value is stored inside MP-SPDZ |
| 05 | MPC, semi-honest and malicious models | Both phases; 3-party honest-majority protocol, malicious security with abort |
| 07 | PSI (private set intersection) | Phase 1 is a PSI variant: "intersection-sum" (count and sum over the matched items instead of listing them) |

Not used: homomorphic encryption, garbled circuits, differential privacy. The 10-buyer
threshold is similar in spirit to k-anonymity, but it's a simple release rule, not a formal
anonymisation method.
