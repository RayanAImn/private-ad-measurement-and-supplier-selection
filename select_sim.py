"""Plaintext mirror of mpc/select_lib.py (Member 3), for tests only.

It follows the MPC program step by step (same tables, same block layout, same
packed keys, same halving reduction and the same gated decision arithmetic) but
on ordinary integers. test_selection.py compares it with reference.py, which
uses a different, straightforward algorithm. Agreement checks the logic of the
MPC program; it does not run MP-SPDZ.
"""
INFEASIBLE = 2 ** 24
INDEX_BITS = 13
SUPPLIERS = ("S1", "S2", "S3")


def _supplier_tables(quote, values):
    cap = [int(v <= quote["stock"]) for v in values]
    cost = [quote["price"] * v + (quote["shipping"] if v > 0 else 0) for v in values]
    return cap, cost


def best_plan(quotes, quantity):
    width = quantity + 1
    forward = list(range(width))
    cap1, cost1 = _supplier_tables(quotes[0], forward)
    cap2, cost2 = _supplier_tables(quotes[1], forward)
    cap3r, cost3r = _supplier_tables(quotes[2], [quantity - j for j in forward])

    key, cost, x1, x2 = [], [], [], []
    for a in forward:
        m = width - a
        for b in range(m):
            feasible = cap1[a] * cap2[b] * cap3r[a + b]
            masked = cost1[a] + cost2[b] + cost3r[a + b] + (1 - feasible) * INFEASIBLE
            key.append(masked * 2 ** INDEX_BITS + len(key))
            cost.append(masked)
            x1.append(a)
            x2.append(b)

    arrays = [key, cost, x1, x2]
    n = len(key)
    while n > 1:
        half = n // 2
        take_right = [int(key[half + i] < key[i]) for i in range(half)]
        for arr in arrays:
            arr[:half] = [arr[half + i] if t else arr[i] for i, t in enumerate(take_right)]
        if n % 2:
            for arr in arrays:
                arr[half] = arr[2 * half]
        n = half + n % 2
    return {"cost": cost[0], "x1": x1[0], "x2": x2[0], "x3": quantity - x1[0] - x2[0],
            "feasible": int(cost[0] < INFEASIBLE)}


def choose_campaign(measures, plans, quantities, ad_costs):
    ok, score = {}, {}
    for c in ("A", "B"):
        score[c] = measures[c]["spend"] - ad_costs[c] - plans[c]["cost"]
        ok[c] = measures[c]["eligible"] * plans[c]["feasible"] * int(score[c] > 0)
    pick_b = ok["B"] * (1 - ok["A"] + ok["A"] * int(score["B"] > score["A"]))
    pick_a = ok["A"] * (1 - pick_b)

    def gated(field):
        return pick_a * plans["A"][field] + pick_b * plans["B"][field]

    return [pick_a + pick_b, pick_b, pick_a * quantities["A"] + pick_b * quantities["B"],
            gated("x1"), gated("x2"), gated("x3"), gated("cost")]


def run(measures, quotes, quantities, ad_costs):
    """Return (procurement raw output [7 ints], supplier awards [3 ints]) as the MPC would."""
    plans = {c: best_plan(quotes, quantities[c]) for c in ("A", "B")}
    raw = choose_campaign(measures, plans, quantities, ad_costs)
    return raw, raw[3:6]
