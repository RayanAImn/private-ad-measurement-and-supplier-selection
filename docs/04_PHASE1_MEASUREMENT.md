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

## Where the privacy algorithms are

The privacy algorithms aren't written out in our code. They run inside the **MP-SPDZ**
library. When our code does something that looks ordinary on a value of type `sint` (secret
integer), MP-SPDZ runs a cryptographic protocol underneath:

| What our code writes | What it looks like | What actually runs (privacy algorithm) |
|---|---|---|
| `sint.receive_from_client(...)` | Read the platform's list | **Secret sharing** (deck 03): each number is split into 3 random shares held by the 3 servers, so no server sees the real value |
| `r_tok_v == p_tok[i]` | Compare two tokens | **Secure comparison protocol** (MPC, deck 05): the servers exchange messages and get a *secret* 0 or 1, and nobody learns whether the tokens matched |
| `eq * p_act[i]` | Multiply | **Secure multiplication** on shares (MPC, deck 05) |
| `count >= 10` | Check the threshold | Secure comparison again: even the servers don't know whether the campaign was suppressed |
| `sint.reveal_to_clients([MARKETING], ...)` | Send the result | Each server sends its shares only to marketing, and only marketing can add them together |

Together these make up a **private set intersection (PSI) variant called private
intersection-sum** (deck 07). It finds the overlap between two private lists but reveals only
the overlap's size and the total spend, never who is in it.

Supporting privacy rules (not cryptography): the **10-buyer release threshold** (similar in
spirit to k-anonymity), the **spend cap**, and **padding** to a fixed size.

To see the difference, compare `reference.py` with `mpc/campus_lib.py`. They compute the same
answer, but `reference.py` sees every token and purchase in plain Python, while
`campus_lib.py` works only on secret shares.

## The main program: `mpc/campus_psi.mpc`

It is short. Reading it top to bottom gives the whole of phase 1:

```python
program.active = gw.SECURITY == "malicious"   # must match the protocol (mpc_security.py)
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

## Question: what if a campaign has more than 64 people?

Today the run is refused (see page 3). But how should a bigger audience be represented
without leaking its size?

**A tempting idea that leaks:** split the audience into buckets of 64 rows and send as many
buckets as needed, for example 3 files of 64 rows for 150 people. The servers see **how many
buckets** arrive, so they learn a range: 3 buckets means between 129 and 192 people (more
than 2 x 64, at most 3 x 64). The padding inside each bucket hides the exact number but not
the range.

**The rule that fixes it:** the shape of what is sent (how many rows, how many buckets) must
depend **only on public settings, never on the real data.**

Ways to follow that rule:

| Option | How | What leaks | Cost |
|---|---|---|---|
| 1. Bigger fixed public maximum (recommended) | Agree on a maximum before the run, for example 640 people. Always send 10 buckets of 64 (or simply 640 rows), and fill unused buckets entirely with padding | Only "at most 640", which everyone already agreed to. Same as today's "at most 64" | All pairs must still be compared: 640 x 1,280 = 819,200 comparisons per campaign, 100 times today's |
| 2. Public size classes | Round up to one of a few public sizes, for example 64, 256 or 1,024 rows | Which class the audience falls in (a rough range) | Small inputs stay cheap |
| 3. Random dummy rows | Add a random number of extra padding rows (differential-privacy-style padding) | A noisy size, not the exact one | Some extra rows |

Option 1 is what the current design already does, just with a larger number. In the code it
means changing the row limits in `owner_prep.py` (`PLATFORM_ROWS`, `RETAILER_ROWS`),
`mpc/campus_lib.py` and `reference.py`. The JSON format stays the same, only with more rows.

**Buckets alone don't save work.** If any platform row may match any retailer row, every
platform bucket must still be compared with every retailer bucket, which is the same number of
comparisons as one big list. Buckets only save work with **hashing into bins**, used by
efficient PSI protocols: both sides put each token into a bin chosen by the same hash
function, so only rows in the *same* bin need comparing. Even then, every bin must be padded
to the same fixed size, or the bin sizes leak information.

**For the presentation:** "Sending a data-dependent number of buckets would leak a range of
the audience size. The number and size of what is sent must depend only on public limits.
Larger audiences need a larger public maximum and, for speed, a hashing-based PSI protocol."

## Cost of phase 1 (from the evaluation)

| Measure | Value |
|---|---|
| Secret equality tests | 2 x 8,192 = 16,384 |
| Data sent between servers | 30.2 MB (2.8 MB semi-honest) |
| Rounds of communication | about 319 (about 45 semi-honest) |
| MP-SPDZ time | about 2.3 s (1.2 s semi-honest) |

The cost is **fixed** (padding makes every run the same size). Bigger lists would grow the cost
with *rows x rows*: doubling both lists makes it 4 times larger.
