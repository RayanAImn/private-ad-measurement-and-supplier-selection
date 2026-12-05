# 5. Phase 2: supplier choice and campaign decision

**Goal:** for each campaign, find the cheapest way to buy the needed units from the three
suppliers (without anyone seeing prices or stock), compute each campaign's score, and
recommend the better one. Procurement gets the plan; each supplier gets only its own award.

Files (by Member 3):

| File | Role |
|---|---|
| `mpc/select_lib.py` | The building blocks (all the real logic) |
| `mpc/campus_select.mpc` | The main program |
| `clients/select_client.py` | Supplier (S1, S2, S3) and procurement clients |
| `select_sim.py` | The same algorithm in plain Python, used by unit tests |

## The main program: `mpc/campus_select.mpc`

```python
program.active = sel.SECURITY == "malicious"   # same protocol as phase 1
args = program.args[1:5]                     # public: quantity_A quantity_B ad_cost_A ad_cost_B
sel.accept_clients()                         # S1 (C3), S2 (C4), S3 (C5), procurement (C6)
quotes = sel.receive_quotes()                # 3 secrets from each supplier
measures = sel.read_measures()               # secret spend + eligible from phase 1
plans = {c: sel.best_plan(quotes, quantities[c]) for c in ("A", "B")}
decision = sel.choose_campaign(measures, plans, quantities, ad_costs)
sel.send_outputs(decision)
sel.close_clients()
```

The public parameters are given when compiling, for example
`./compile.py -R 64 -Z 3 mpc/campus_select.mpc 40 60 20000 25000`. The compiled program is named
`campus_select-40-60-20000-25000`. A different order size means a different compiled program,
which is fine because order sizes are public.

The program also checks it was compiled with at least 40 bits (`-R 64` gives that), since the
packed keys described below need up to 38 bits.

## Step 1: receiving the quotes and the phase 1 results

- `receive_quotes()`: from each supplier client (IDs 3, 4, 5), 3 secrets: `price, stock, shipping`.
- `read_measures()`: reads the 4 shares written by phase 1:
  `spend_A, eligible_A, spend_B, eligible_B`. They are still secret.

## Step 2: `best_plan`: the cheapest feasible split, in secret

### The idea in plain words

For an order of `q` units, list **every** way to split it: `(x1, x2, x3)` with
`x1 + x2 + x3 = q`. For each split:

- **Feasible?** Every supplier has enough stock: `x1 <= stock1`, `x2 <= stock2`, `x3 <= stock3`.
- **Cost** = `x1*price1 + x2*price2 + x3*price3` + the shipping fee of each supplier used
  (a supplier with 0 units pays no shipping).

Keep the cheapest feasible split. If two cost the same, keep the one that comes first in
order (smaller x1, then smaller x2). This matches `reference.best_order` exactly.

Number of splits: `(q+1)(q+2)/2`. For q = 40 that's 861, for q = 60 it's 1,891, and for the
maximum q = 100 it's 5,151.

Trying every split may look slow, but it is the **data-oblivious** way (see page 2). The
work is always the same, so the servers learn nothing about which splits were possible or
cheap.

### A tiny example (q = 2)

The 6 splits, in the order the code builds them:

| Position | x1 | x2 | x3 |
|---|---|---|---|
| 0 | 0 | 0 | 2 |
| 1 | 0 | 1 | 1 |
| 2 | 0 | 2 | 0 |
| 3 | 1 | 0 | 1 |
| 4 | 1 | 1 | 0 |
| 5 | 2 | 0 | 0 |

The splits are grouped in **blocks** by x1. Block `a` has x1 = a, and x2 goes from 0 to `q - a`.

### Trick 1: per-supplier tables (`_supplier_tables`)

Instead of computing each split's cost from scratch, the code first builds, for each supplier,
a table over every possible quantity v = 0 .. q:

```
cap[v]  = 1 if v <= stock else 0                 (secret bit, one comparison per entry)
cost[v] = price * v + (shipping if v > 0)        (secret times public: no communication)
```

Then a split's feasibility is `cap1[x1] * cap2[x2] * cap3[x3]`, and its cost is
`cost1[x1] + cost2[x2] + cost3[x3]`. Only `3 x (q+1)` stock comparisons are needed instead of
one per split. Note that `shipping if v > 0` is decided by the **public** v, so it costs nothing.

### Trick 2: S3's table is stored backwards

Inside block `a`, x2 runs 0, 1, 2, ... and x3 runs `q-a, q-a-1, ...` (going down). To read
both as simple slices, S3's table is built reversed: `cap3r[j]` describes `x3 = q - j`. Then
for block `a`, the needed S3 entries are exactly positions `a, a+1, ..., q` of the reversed
table, which is one `get_vector(a, m)` call. For q = 2 and a = 0: positions 0, 1, 2 give
x3 = 2, 1, 0, which matches the table above.

### Trick 3: impossible splits get a huge cost

```python
masked = plan_cost + (1 - feasible) * INFEASIBLE        # INFEASIBLE = 2^24 = 16,777,216
```

A feasible split keeps its real cost. An infeasible one gets 16.7 million halalas added. Any
real cost is at most 100 x 100,000 + 3 x 500,000 = 11,500,000, which is less than 2^24. So
every infeasible split is more expensive than every feasible one, and the minimum is
feasible whenever any split is. If **no** split is feasible, the minimum is still at least
2^24, and the code detects this at the end with `feasible = best_cost < INFEASIBLE`.

This replaces an `if` (not allowed on secrets) with arithmetic.

### Trick 4: one key that holds cost and position

```python
key = masked * 2^13 + position          # INDEX_BITS = 13, so positions 0 .. 8,191 fit
```

Comparing two keys compares the cost first. Only when costs are equal does the position
decide, and the smaller position (the earlier split) wins. This gives the required tie-break
with **one** comparison instead of two. Since all positions differ, all keys differ, so there
is exactly one minimum.

### Trick 5: the halving tournament (finding the minimum)

All keys (plus the matching cost, x1, x2) are joined into vectors of length n. Then:

```
while n > 1:
    compare the first half with the second half, position by position
    keep the smaller of each pair (secret choice with if_else)
    if n is odd, the last element moves on unopposed
```

Like a knockout tournament: 6 splits become 3, then 2, then 1. Each level is one vector
comparison done in parallel, so 5,151 splits need only 13 levels. Each level moves `cost`,
`x1` and `x2` along with the key, so at the end we have the winner's cost and split.
`x3 = q - x1 - x2`.

### Why "registers only"

The comment in `best_plan` explains that an older version using `Array` memory gave wrong
answers because MP-SPDZ reordered memory instructions on long vectors. Everything here is built
with `sint.concat` and `get_vector` (registers), which fixed it. See page 2.

### What `best_plan` returns

`{"cost", "x1", "x2", "x3", "feasible"}`, all secret. If `feasible` is 0, the other fields
are meaningless, and the decision step makes sure they are multiplied away.

## Step 3: `choose_campaign`: the decision rule, in secret

```python
score[c] = spend[c] - ad_cost[c] - plan[c].cost
ok[c]    = eligible[c] * feasible[c] * (score[c] > 0)      # 1 only if all three are true

pick_b = ok_B * (1 - ok_A + ok_A * (score_B > score_A))
pick_a = ok_A * (1 - pick_b)
```

A campaign is **ok** only if it was released (10 or more buyers), a feasible split exists, and
its score is positive. Then:

| ok_A | ok_B | Result | Why |
|---|---|---|---|
| 0 | 0 | nothing | `pick_a = pick_b = 0`: no recommendation |
| 1 | 0 | A | `pick_b = 0`, so `pick_a = 1` |
| 0 | 1 | B | `pick_b = 1 * (1 - 0 + 0) = 1` |
| 1 | 1 | B only if score_B > score_A, otherwise A | So A wins an exact tie |

Then every output field is **gated** (multiplied by the pick bits):

```python
quantity   = pick_a * quantity_A + pick_b * quantity_B
allocation = pick_a * plan_A.x  + pick_b * plan_B.x         (for x1, x2, x3)
landed     = pick_a * plan_A.cost + pick_b * plan_B.cost
```

Since at most one pick bit is 1, this selects the winner's values. With no recommendation,
both are 0, so **every field is exactly 0**. The losing campaign's plan never comes out.

## Step 4: `send_outputs`

```python
reveal to procurement (C6): [recommended, campaign_b, quantity, x1, x2, x3, landed_cost]
reveal to S1 (C3): [x1]    to S2 (C4): [x2]    to S3 (C5): [x3]
```

Each supplier receives only its own number. With no recommendation, each receives 0.

## The clients: `clients/select_client.py`

| Command | What happens |
|---|---|
| `select_client.py S1 --input S1.json --out S1_award.json` | Sends `[price, stock, shipping]`, receives one number, writes `{"quantity": n}` |
| `select_client.py procurement --out procurement.json` | Sends nothing, receives 7 numbers, writes the recommendation |

`parse_procurement` turns the 7 numbers into the view:

- `recommended == 1`: `{"state": "RECOMMENDED", "campaign": "A" or "B", "quantity", "allocation": {"S1", "S2", "S3"}, "landed_cost"}`
- all 7 are 0: `{"state": "NO_RECOMMENDATION"}`
- anything else: error (safety check).

Baseline result for procurement:

```json
{"state": "RECOMMENDED", "campaign": "A", "quantity": 40,
 "allocation": {"S1": 25, "S2": 15, "S3": 0}, "landed_cost": 81000}
```

## `select_sim.py`: the same algorithm without MPC

This file repeats `best_plan` and `choose_campaign` step by step (same tables, same block
order, same keys, same halving tournament, same gating) on normal integers. Why?

- `reference.py` uses a **different**, simple algorithm (two nested loops).
- `test_selection.py` checks that `select_sim.py` and `reference.py` agree on many cases,
  including hundreds of random ones.
- So if the tricks above (reversed table, penalty, packed key, tournament) had a logic
  mistake, the unit tests would catch it in seconds, without Docker.

The real MPC program is then checked separately by the end-to-end tests (page 7).

## Cost of phase 2 (from the evaluation)

| Order size | Splits per campaign | Data sent | MP-SPDZ time |
|---|---|---|---|
| 10 | 66 | 3.5 MB | 1.42 s |
| 40 and 60 (baseline) | 861 and 1,891 | 9.5 MB | 1.78 s |
| 100 (maximum) | 5,151 | 21.1 MB | 2.53 s |

(Malicious security, the default.) Data grows with the number of splits. Time grows only a
little on one laptop because start-up costs dominate. On a real network between three companies, data and rounds would
matter more.
