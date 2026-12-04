# 4. Phase 1: private measurement (private intersection-sum)

**Goal:** for each campaign, find how many buyers saw the ad and how much they spent (capped),
without the platform seeing purchases, the retailer seeing exposures, or the servers seeing
either. Release the result only if at least 10 buyers matched.

Files (by Member 2):

| File | Role |
|---|---|
| `mpc/campus_lib.py` | The building blocks (all the real logic) |
| `mpc/campus_psi.mpc` | The main program: calls the building blocks in order |
| `clients/gateway_client.py` | The platform, retailer and marketing clients |
| `mpc/handoff_check.mpc` | Test only: checks the secret values passed to phase 2 |

## The main program: `mpc/campus_psi.mpc`

It is short. Reading it top to bottom gives the whole of phase 1:

```python
program.active = False            # semi-honest protocol
gw.accept_clients()               # wait for platform (C0), retailer (C1), marketing (C2)
platform = gw.receive_platform()  # 256 secret numbers
retailer = gw.receive_retailer()  # 768 secret numbers
measures = gw.campaign_measures(platform, retailer)   # count, spend, eligible per campaign
gw.export_for_member3(measures)   # save secret spend + eligible for phase 2
gw.send_marketing_report(measures)  # marketing gets its report
gw.close_clients()
```

`print_ln` lines print status messages only ("Platform input received."), never values.

## The building blocks: `mpc/campus_lib.py`

### Constants

```python
PORT_BASE = 14100                     # port the clients connect to
PLATFORM, RETAILER, MARKETING = 0, 1, 2   # client IDs
PLATFORM_ROWS, RETAILER_ROWS = 64, 128
RELEASE_THRESHOLD = 10
HANDOFF_LAYOUT = ("spend_A", "eligible_A", "spend_B", "eligible_B")
```

### `accept_clients`

Waits for exactly three client connections, then checks that the IDs are exactly 0, 1 and 2.
Each must be below 3, and none may appear twice. If not, the run stops with an error. The ID
comes from the client's TLS certificate, so a client can't claim another role's ID.

### `receive_platform` and `receive_retailer`

Receive the flat list made by `owner_prep.flatten` and cut it back into columns:

```python
values = sint.receive_from_client(2 * 64 * 2, regint(PLATFORM))   # 256 secrets
block = values[0:128]            # campaign A
active = block[0::2]             # every 2nd value starting at 0: the active flags
token  = block[1::2]             # every 2nd value starting at 1: the tokens
```

The retailer is the same with steps of 3: `active`, `token`, `spend`.

### `intersection_sum`: the heart of phase 1

This is the private set intersection part (a PSI variant, course deck 07). In plain words:

> For every retailer row, check secretly whether its token equals **any** active token in
> the platform list. If yes and the retailer row is active, it is a matched buyer. Count the
> matched buyers and add up their spend.

The code:

```python
r_tok_v = sint.concat(r_tok)                 # all 128 retailer tokens as one vector
hits = sint(0, size=128)                     # one counter per retailer row, starting at 0
for i in range(64):                          # for each platform row (unrolled at compile time)
    eq = r_tok_v == p_tok[i].expand_to_vector(128)       # compare this platform token with all 128
    hits = hits + eq * p_act[i].expand_to_vector(128)    # count it only if the platform row is active
matched = sint.concat(r_act) * (hits > 0)    # matched[j] = 1 if row j is active and hit at least once
count = matched.sum()
spend = (matched * sint.concat(r_spend)).sum()
```

Step by step:

1. **All pairs are compared.** 64 platform rows x 128 retailer rows = **8,192 secret equality
   tests per campaign**. Each test gives a secret 0 or 1. Nobody learns which pairs matched.
2. **Active flags remove padding.** Padding rows have token 0 on both sides, so they would
   "match" each other. Multiplying by `p_act` (platform side) and `r_act` (retailer side), which
   are 0 for padding, cancels that.
3. **`hits > 0` instead of `hits`.** If a token somehow appeared twice in the platform list,
   `hits` would be 2. Using `> 0` makes sure a buyer is counted once.
4. **Vectors make it fast.** Each loop pass does 128 comparisons at once, so there are 64
   vector operations, not 8,192 separate ones.
5. **Only two numbers come out:** `count` and `spend`, still secret. The per-row `matched`
   vector is never revealed.

Why not something smarter, like sorting or hashing? Those would make the servers' work depend
on the data (where the matches are), which leaks information. Comparing all pairs always does
the same work. That's simple and safe, and fast enough at this size.

### `release_rule`: the 10-buyer threshold

```python
eligible = count >= 10        # secret bit
return eligible, eligible * count, eligible * spend
```

If fewer than 10 buyers matched, `eligible` is 0, so the reported count and spend become
exactly 0 too. A suppressed report then carries one bit of information (suppressed) and
nothing more.

### `campaign_measures`

Runs `intersection_sum` and `release_rule` for A and B. Returns, per campaign, the secret
`count`, `spend` (**not** gated, phase 2 needs the real value) and `eligible`.

### `send_marketing_report`

Builds `[eligible_A, count_A, spend_A, eligible_B, count_B, spend_B]` with count and spend
multiplied by `eligible`, and reveals it **only to client 2 (marketing)**:

```python
sint.reveal_to_clients([regint(MARKETING)], report)
```

The servers, the platform and the retailer receive nothing.

### `export_for_member3`: the handoff to phase 2

```python
sint.write_to_file([spend_A, eligible_A, spend_B, eligible_B], position=0)
```

Each server writes its own shares to `Persistence/Transactions-P<i>.data`. Phase 2 reads
them back. Notice that the **ungated** spend is passed on: phase 2 multiplies by `eligible`
itself, so a suppressed campaign can never win, and its spend is never shown to anyone.

## The clients: `clients/gateway_client.py`

One script, three roles:

| Command | What happens |
|---|---|
| `gateway_client.py platform --input platform.json` | Reads its prepared file, flattens it, sends 256 secrets, then waits until the servers close the connection and counts the bytes received (should be **0**) |
| `gateway_client.py retailer --input retailer.json` | Same with 768 secrets |
| `gateway_client.py marketing --out marketing.json` | Sends nothing, receives 6 numbers, turns them into the report |

Turning marketing's 6 numbers into a report (`run_marketing`):

- `eligible == 1`: `{"state": "RELEASED", "count": ..., "capped_spend": ...}`
- `eligible == 0` and both other numbers are 0: `{"state": "SUPPRESSED"}`
- anything else: error ("malformed report"). This should never happen; it is a safety check.

Baseline result:

```json
{"A": {"state": "RELEASED", "count": 18, "capped_spend": 145000},
 "B": {"state": "RELEASED", "count": 23, "capped_spend": 185000}}
```

`connect()` changes into the MP-SPDZ folder because MP-SPDZ's client library loads the
certificate `Player-Data/C<id>.pem` from there.

The "bytes received after input" check is how the tests prove the platform and retailer
receive no output (requirement: data owners get nothing back).

## `mpc/handoff_check.mpc` (tests only)

Checks that the secret handoff contains the right values **without revealing them**. It is
compiled with the expected values (from the oracle), reads the 4 shares, compares inside MPC
and reveals only one bit: 1 if all four are equal, 0 if not. Used by `run_member2_tests.py`.

## Cost of phase 1 (from the evaluation)

| Measure | Value |
|---|---|
| Secret equality tests | 2 x 8,192 = 16,384 |
| Data sent between servers | 51.2 MB |
| Rounds of communication | about 238 |
| MP-SPDZ time | about 1.5 s |

The cost is **fixed** (padding makes every run the same size). Bigger lists would grow the cost
with *rows x rows*: doubling both lists makes it 4 times larger.
