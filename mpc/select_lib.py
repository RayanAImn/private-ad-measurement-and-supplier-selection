"""MPC building blocks for private supplier optimization and campaign selection (Member 3).

Imported from mpc/campus_select.mpc, compiled with MP-SPDZ (`./compile.py -R 64 ...`)
and run with the same semi-honest replicated-ring protocol as campus_psi.
Everything here operates on secret shares (sint). No function reveals a value
to the compute operators or prints a secret.

Client roles (TLS client certificates Player-Data/C<id>.pem):
    S1, S2, S3 = 3, 4, 5   each sends [price, stock, shipping] and receives only its own award
    PROCUREMENT = 6        receives only the recommendation

Plaintext mirror of this exact algorithm, used by the unit tests: select_sim.py.
"""
from Compiler.types import sint, regint
from Compiler.library import listen_for_clients, accept_client_connection, runtime_error_if, print_ln
from Compiler.instructions import closeclientconnection

PORT_BASE = 14200
SUPPLIER_IDS = (3, 4, 5)
PROCUREMENT = 6
CLIENT_IDS = SUPPLIER_IDS + (PROCUREMENT,)

MAX_QUANTITY = 100
# Added to the cost of a split that breaks a capacity limit. Any feasible cost is
# at most 100 * 100,000 + 3 * 500,000 = 11,500,000 halalas < 2^24.
INFEASIBLE = 2 ** 24
# Candidate position is packed under the cost so equal costs keep the first
# split in lexicographic (x1, x2) order. (100 + 1)(100 + 2) / 2 = 5,151 < 2^13.
INDEX_BITS = 13
# Largest packed key is below 2^38; scores stay below 2^27 in absolute value.
REQUIRED_BIT_LENGTH = 40


def accept_clients(port=PORT_BASE):
    """Accept exactly the three supplier clients and the procurement client (ids 3..6)."""
    listen_for_clients(port)
    ids = [accept_client_connection(port) for _ in CLIENT_IDS]
    bad = regint(0)
    for cid in ids:
        bad = bad + (cid < min(CLIENT_IDS)) + (cid > max(CLIENT_IDS))
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            bad = bad + (ids[i] == ids[j])
    runtime_error_if(bad != 0, 'unexpected or duplicate client id')
    print_ln('All %s selection clients connected.', len(CLIENT_IDS))


def close_clients():
    for cid in CLIENT_IDS:
        closeclientconnection(regint(cid))


def receive_quotes():
    """Return [(price, stock, shipping)] for S1, S2, S3, each a secret sint."""
    quotes = []
    for cid in SUPPLIER_IDS:
        price, stock, shipping = sint.receive_from_client(3, regint(cid))
        quotes.append((price, stock, shipping))
    return quotes


def read_measures(position=0):
    """Read Member 2's handoff shares: {campaign: {"spend", "eligible"}}, all secret."""
    _, (spend_a, eligible_a, spend_b, eligible_b) = sint.read_from_file(position, 4)
    return {"A": {"spend": spend_a, "eligible": eligible_a},
            "B": {"spend": spend_b, "eligible": eligible_b}}


def _supplier_tables(quote, values):
    """For one supplier and public quantities `values`, return two secret arrays:
    cap[k]  = 1 if values[k] <= stock, else 0
    cost[k] = price * values[k] + shipping * (values[k] > 0)
    """
    price, stock, shipping = quote
    n = len(values)
    public = sint.Array(n)
    cost = sint.Array(n)
    for k, v in enumerate(values):
        public[k] = v
        # Secret times public is a local operation; shipping is added only when the supplier is used.
        cost[k] = price * v + (shipping if v > 0 else 0)
    cap = sint.Array(n)
    cap.assign_vector(stock.expand_to_vector(n) >= public.get_vector())
    return cap, cost


def best_plan(quotes, quantity):
    """Least-cost feasible split of a public `quantity` across three suppliers.

    Enumerates every (x1, x2, x3) with x1 + x2 + x3 = quantity in lexicographic
    order. The schedule depends only on the public quantity; which split is
    feasible and which one wins stay secret.

    Returns {"cost", "x1", "x2", "x3", "feasible"} (all sint). When no split is
    feasible, "feasible" is 0 and the other fields must not be used.
    """
    assert 1 <= quantity <= MAX_QUANTITY
    width = quantity + 1
    total = width * (width + 1) // 2
    assert total < 2 ** INDEX_BITS

    forward = list(range(width))
    cap1, cost1 = _supplier_tables(quotes[0], forward)
    cap2, cost2 = _supplier_tables(quotes[1], forward)
    # S3's tables are stored in reverse: index j describes x3 = quantity - j.
    cap3r, cost3r = _supplier_tables(quotes[2], [quantity - j for j in forward])
    position = sint.Array(width)
    for k in forward:
        position[k] = k

    key, cost, x1, x2 = (sint.Array(total) for _ in range(4))
    offset = 0
    for a in forward:                       # block for x1 = a
        m = width - a                       # x2 = 0 .. quantity - a, x3 = quantity - a - x2
        feasible = cap1[a].expand_to_vector(m) * cap2.get_vector(0, m) * cap3r.get_vector(a, m)
        plan_cost = cost1[a].expand_to_vector(m) + cost2.get_vector(0, m) + cost3r.get_vector(a, m)
        masked = plan_cost + (1 - feasible) * INFEASIBLE
        index = position.get_vector(0, m) + offset
        key.assign_vector(masked * 2 ** INDEX_BITS + index, base=offset)
        cost.assign_vector(masked, base=offset)
        x1.assign_vector(sint(a, size=m), base=offset)
        x2.assign_vector(position.get_vector(0, m), base=offset)
        offset += m
    assert offset == total

    # Halving reduction: keep the smaller key of positions i and i + half.
    # Keys are distinct, so the minimum is unique: lowest cost, then first split.
    n = total
    while n > 1:
        half = n // 2
        take_right = key.get_vector(half, half) < key.get_vector(0, half)
        for arr in (key, cost, x1, x2):
            left, right = arr.get_vector(0, half), arr.get_vector(half, half)
            arr.assign_vector(take_right.if_else(right, left), base=0)
        if n % 2:
            for arr in (key, cost, x1, x2):
                arr[half] = arr[2 * half]
        n = half + n % 2

    best_cost, best_x1, best_x2 = cost[0], x1[0], x2[0]
    return {"cost": best_cost, "x1": best_x1, "x2": best_x2,
            "x3": quantity - best_x1 - best_x2, "feasible": best_cost < INFEASIBLE}


def choose_campaign(measures, plans, quantities, ad_costs):
    """Apply the SRS decision rule inside MPC.

    A campaign qualifies when its report is released (eligible), a split is
    feasible and score = capped spend - ad cost - landed cost > 0. The higher
    score wins; A wins an equal positive score. Every output field is gated, so
    with no recommendation all fields are exactly 0.
    """
    ok, score = {}, {}
    for c in ("A", "B"):
        score[c] = measures[c]["spend"] - ad_costs[c] - plans[c]["cost"]
        ok[c] = measures[c]["eligible"] * plans[c]["feasible"] * (score[c] > 0)
    pick_b = ok["B"] * (1 - ok["A"] + ok["A"] * (score["B"] > score["A"]))
    pick_a = ok["A"] * (1 - pick_b)
    pick = {"A": pick_a, "B": pick_b}

    def gated(field):
        return pick_a * plans["A"][field] + pick_b * plans["B"][field]

    return {"recommended": pick_a + pick_b,
            "campaign_b": pick_b,
            "quantity": pick_a * quantities["A"] + pick_b * quantities["B"],
            "allocation": [gated("x1"), gated("x2"), gated("x3")],
            "landed_cost": gated("cost"),
            "pick": pick}


def send_outputs(decision):
    """Procurement receives the plan; each supplier receives only its own award."""
    d = decision
    sint.reveal_to_clients([regint(PROCUREMENT)],
                           [d["recommended"], d["campaign_b"], d["quantity"]] + d["allocation"] + [d["landed_cost"]])
    for cid, award in zip(SUPPLIER_IDS, d["allocation"]):
        sint.reveal_to_clients([regint(cid)], [award])
