# 2. MPC basics for this project

You don't need to know cryptography to read this code. You need six ideas.

## Idea 1: secret sharing

Suppose the retailer's spend is 1450. Instead of sending 1450 to anyone, we split it into
three random numbers that add up to it:

```
1450 = 9,000,321  +  (-12,345,000)  +  3,346,129        (all arithmetic is "mod 2^64")
         share 1        share 2           share 3
```

Each share alone is a random number and tells you nothing. Only all three together give
1450. This is **additive secret sharing** (course deck 03).

MP-SPDZ uses a variant called **replicated secret sharing** with 3 servers: every server
holds **two** of the three shares.

| Server | Holds shares |
|---|---|
| P0 | 1 and 2 |
| P1 | 2 and 3 |
| P2 | 3 and 1 |

One server alone still can't rebuild the value (it is always missing one share). But **any
two servers together can**. That is why the security assumption is "at most one of the
three servers is corrupt" (an *honest majority*).

All arithmetic happens on a 64-bit ring, which is why the code is compiled with `-R 64`.
This means numbers wrap around at 2^64, like an odometer. Our values are far smaller than
that, so they never wrap.

## Idea 2: computing on shares

- **Adding** two secrets, or multiplying a secret by a *public* number, needs no
  communication. Each server just adds its own shares. This is very cheap.
- **Multiplying** two secrets needs one round of messages between the servers.
- **Comparing** two secrets (`==`, `<`, `>=`, `>`) is the expensive part. Internally it
  splits the numbers into bits and needs many rounds and a lot of data. Most of phase 1's
  traffic (30 MB) comes from 16,384 secret equality tests (8,192 per campaign).

The result of a comparison is itself a secret: a hidden 0 or 1 (a "secret bit"). Nobody
learns whether the comparison was true.

## Idea 3: MP-SPDZ, the library we use

We did **not** write any cryptography. All of it comes from **MP-SPDZ** (version 0.4.0), a
well-known research library for MPC. Our code only describes *what* to compute; MP-SPDZ
handles the shares, the network messages and the security.

How a run works:

```
1. compile   ./compile.py -R 64 -Z 3 mpc/campus_psi.mpc
             Turns our .mpc program (Python syntax) into bytecode.
             The program's shape is fixed here, using public numbers only.

2. run       Scripts/sy-rep-ring.sh campus_psi
             Starts 3 copies of sy-rep-ring-party.x (P0, P1, P2).
             They connect to each other and wait for clients.

3. clients   Our Python clients connect (TLS) and send inputs or wait for outputs.
```

`sy-rep-ring-party.x` is the MP-SPDZ program for "3 parties, replicated secret sharing over a
ring, **malicious security with abort**" (SY stands for "SPDZ-wise"). This matches course deck 05.
`-Z 3` is a compiler option that makes comparisons much cheaper with 3 parties (see "Security
level" below).

The protocol is chosen in one place, `mpc_security.py`, used by every script. Setting the
environment variable `CAMPUS_SECURITY=semi-honest` switches to `replicated-ring-party.x`
(started with `Scripts/ring.sh`).

## Security level: semi-honest vs malicious

- **Semi-honest** (`replicated-ring-party.x`): the servers are assumed to follow the protocol
  and only try to learn from what they see. A server that sends wrong values on purpose could
  change the result without anyone noticing.
- **Malicious with abort** (`sy-rep-ring-party.x`, our default): each share also carries a
  **MAC**, a secret check value. If a server changes a value, the check fails, the honest
  servers notice, and the run **stops with no result**. So a cheater can't get a false result
  accepted or learn secrets, but it can make the run fail.

Both still need an **honest majority**: if 2 of the 3 servers collude, they can rebuild the
secrets.

Cost, measured by our evaluation (`evaluation/REPORT.md`, section 5):

| | Semi-honest | Malicious with abort |
|---|---|---|
| Full run (median) | 3.18 s | 4.76 s |
| Data sent: phase 1 / phase 2 | 2.8 MB / 0.8 MB | 30.2 MB / 9.5 MB |

How we got here: MP-SPDZ has three malicious 3-party protocols. Without `-Z 3`, phase 1 took
137 s with `malicious-rep-ring`, 133 s with `ps-rep-ring` and 48 s with `sy-rep-ring`. With
`-Z 3`, `sy-rep-ring` took about 2 s (`malicious-rep-ring` does not support `-Z 3`). The same
option also cut the semi-honest traffic in phase 1 from 51 MB to about 3 MB.

## Idea 4: `sint`, `regint` and normal Python inside `.mpc` files

A `.mpc` file looks like Python, and it *is* Python, but it runs at **compile time**. Its job
is to *generate* the MPC instructions. Three kinds of values appear:

| Type | What it is | Example in our code |
|---|---|---|
| Normal Python `int`, `list` | Public, known while compiling | `quantity = 40`, `range(width)` |
| `sint` | A secret integer (shares only) | `price`, `spend`, `eligible` |
| `regint` | A public integer at run time (on the servers) | client IDs like `regint(PROCUREMENT)` |

So a Python `for` loop in a `.mpc` file doesn't loop at run time. It is "unrolled": it writes
out the instructions once for each pass. That's fine because the number of passes depends
only on public numbers.

Two operations you'll see often:

- **Vectors.** One `sint` can hold many values at once, for example 128 tokens. Operations on
  vectors run in parallel and are much faster than 128 separate operations.
  `sint.concat([...])` joins values into one vector, `v.get_vector(start, size)` takes a
  slice, and `x.expand_to_vector(n)` repeats one value n times.
- **Secret choice without `if`.** You can't write `if secret_bit:` because the servers don't
  know the bit. Instead, both options are computed and combined with arithmetic:
  `b.if_else(x, y)` means `b*x + (1-b)*y`. If b is 1 you get x, if it is 0 you get y, and
  nobody learns which.

## Idea 5: "data-oblivious" code (why the code looks strange)

The rule: **what the servers do must never depend on secret data.** If the program took a
shortcut whenever a supplier had no stock, the servers would notice the shortcut and learn
that fact. So the code:

- always processes **all** rows, including empty padding rows (made harmless by multiplying
  them by an "active" flag of 0),
- always tries **every** possible supplier split, even impossible ones (made harmless by
  adding a huge penalty cost),
- always computes **both** campaigns' plans and then picks one using arithmetic,
- always sends outputs in the same format. For example, "no recommendation" is sent as seven
  zeros.

This is why the code does things that look wasteful, like comparing all 64 x 128 token pairs
instead of using a fast lookup. A fast lookup would reveal *where* the matches are.

## Idea 6: clients, inputs and outputs

The data owners don't run MPC themselves. They connect to the three servers as **external
clients** (MP-SPDZ's `ExternalIO/client.py`), over TLS with a certificate per client
(`Player-Data/C0.pem` to `C6.pem`):

- **Sending input** (`client.send_private_inputs`, matched in the program by
  `sint.receive_from_client`): the servers first give the client a random mask that exists
  only as shares. The client sends its value plus the mask. The servers subtract their shares
  of the mask and end up with shares of the value. No single server sees the value.
- **Receiving output** (`sint.reveal_to_clients` in the program, `client.receive_outputs` in
  the client): each server sends its shares to that one client only, and the client adds
  them up. The servers themselves never see the result.

The certificate decides which client ID you are. So the retailer can't connect pretending to
be marketing unless it has marketing's private key.

## Idea 7: keeping secrets between two programs

Phase 1 and phase 2 are separate programs. To pass the secret spend from one to the other
without revealing it:

- Phase 1 calls `sint.write_to_file(...)`. Each server writes **its own shares** to its own
  file `Persistence/Transactions-P0.data` (P1, P2 likewise).
- Phase 2 calls `sint.read_from_file(0, 4)`, and each server reads its own shares back.

The files contain only shares, so a single file reveals nothing.

## A lesson we learned the hard way

An early version of the supplier optimisation stored long vectors in MP-SPDZ memory
(`Array`) and gave a **wrong answer** (cost 0). The compiler had printed a warning: *Order of
memory instructions not preserved due to long vector*. The fix was to use only **registers**
(`sint` vectors built with `sint.concat` and `get_vector`), never `Array`. You'll see a
comment about this in `mpc/select_lib.py` and in `mpc/campus_lib.py`. If someone asks why
the code avoids arrays, this is the reason.

## How MP-SPDZ is installed: Docker

MP-SPDZ only runs on Linux or macOS. To run it on Windows we use Docker (`docker/Dockerfile`):

- It starts from Ubuntu 22.04 and downloads the official MP-SPDZ 0.4.0 release.
- It creates TLS certificates for the 3 servers (`setup-ssl.sh 3`) and the 7 clients
  (`setup-clients.sh 7`).
- Our repository is **mounted** at `/work/project` (not copied), so edits on Windows are seen
  immediately. MP-SPDZ lives at `/work/MP-SPDZ`, next to it, which is where the code expects
  it (`ROOT.parent / "MP-SPDZ"`).

The image is called `coe426-mpspdz`; see `docker/README.md` for the commands.
