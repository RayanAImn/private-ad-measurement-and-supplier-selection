"""Plaintext correctness oracle for synthetic Campus Analytics Gateway fixtures."""
import argparse
import json
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CAMPAIGNS = ("A", "B")
SUPPLIERS = ("S1", "S2", "S3")
TOKEN_MAX = 2**31 - 1


def require(condition, message):
    if not condition:
        raise ValueError(message)


def integer(value, low, high):
    require(type(value) is int and low <= value <= high, "integer outside permitted range")
    return value


def load_inputs(folder):
    def read(name):
        return json.loads((folder / (name + ".json")).read_text(encoding="utf-8"))
    return read("manifest"), read("platform"), read("retailer"), [read(s) for s in SUPPLIERS]


def validate(manifest, platform, retailer, quotes):
    require(manifest["currency"] == "SAR", "invalid currency")
    require(set(manifest["campaigns"]) == set(CAMPAIGNS), "invalid campaigns")
    require(set(platform["exposures"]) == set(CAMPAIGNS), "incomplete exposure lists")
    require(manifest["suppliers"] == list(SUPPLIERS), "invalid supplier roster")
    for source in [platform, retailer, *quotes]:
        for key in ("sku", "snapshot", "run_id"):
            require(source[key] == manifest[key], "source binding mismatch")
    for config in manifest["campaigns"].values():
        integer(config["quantity"], 1, 100)
        integer(config["ad_cost"], 0, 10_000_000)
        require(date.fromisoformat(config["start"]) <= date.fromisoformat(config["end"]), "invalid window")
    require([q["supplier"] for q in quotes] == list(SUPPLIERS), "incomplete or misordered quotes")
    for q in quotes:
        integer(q["price"], 1, 100_000)
        integer(q["stock"], 0, 100)
        integer(q["shipping"], 0, 500_000)


def prepare(tokens, ledger, sku, config):
    audience = sorted({integer(t, 1, TOKEN_MAX) for t in tokens})
    totals = {}
    buyers = set()
    for row in ledger:
        day = date.fromisoformat(row["date"])
        if row["sku"] != sku or not date.fromisoformat(config["start"]) <= day <= date.fromisoformat(config["end"]):
            continue
        token = integer(row["token"], 1, TOKEN_MAX)
        amount = row["amount"]
        require(type(amount) is int, "amount must be signed integer halalas")
        totals[token] = totals.get(token, 0) + amount
        if amount > 0:
            buyers.add(token)
    require(len(audience) <= 64 and len(buyers) <= 128, "input exceeds padded capacity")
    exposure_slots = [(1, token) for token in audience]
    buyer_slots = [(1, token, max(0, min(totals[token], 100_000))) for token in sorted(buyers)]
    return (exposure_slots + [(0, 0)] * (64 - len(exposure_slots)),
            buyer_slots + [(0, 0, 0)] * (128 - len(buyer_slots)))


def measure(exposure_slots, buyer_slots):
    # An independent set-based oracle for Member 2's fixed-size private comparisons.
    audience = {token for active, token in exposure_slots if active}
    matched = [spend for active, token, spend in buyer_slots if active and token in audience]
    return len(matched), sum(matched)


def best_order(quantity, quotes):
    best = None
    for first in range(quantity + 1):
        for second in range(quantity - first + 1):
            split = (first, second, quantity - first - second)
            if any(n > q["stock"] for n, q in zip(split, quotes)):
                continue
            cost = sum(n * q["price"] + (q["shipping"] if n else 0) for n, q in zip(split, quotes))
            candidate = (cost, split)
            if best is None or candidate < best:
                best = candidate
    return best


def evaluate(manifest, platform, retailer, quotes):
    validate(manifest, platform, retailer, quotes)
    marketing = {}
    decision = {"state": "NO_RECOMMENDATION"}
    awards = dict.fromkeys(SUPPLIERS, 0)
    best_score = 0
    for campaign in CAMPAIGNS:
        config = manifest["campaigns"][campaign]
        slots = prepare(platform["exposures"][campaign], retailer["transactions"], manifest["sku"], config)
        count, revenue = measure(*slots)
        if count < 10:
            marketing[campaign] = {"state": "SUPPRESSED"}
            continue
        marketing[campaign] = {"state": "RELEASED", "count": count, "capped_spend": revenue}
        plan = best_order(config["quantity"], quotes)
        if plan is None:
            continue
        cost, split = plan
        score = revenue - config["ad_cost"] - cost
        if score > best_score:  # A is visited first and wins equal positive scores.
            best_score = score
            awards = dict(zip(SUPPLIERS, split))
            decision = {"state": "RECOMMENDED", "campaign": campaign, "quantity": config["quantity"],
                        "allocation": awards.copy(), "landed_cost": cost}
    outputs = {"marketing": marketing, "procurement": decision,
               "coordinator": {"state": "COMPLETED"}, "platform": {"state": "COMPLETED"}}
    outputs.update({supplier: {"quantity": amount} for supplier, amount in awards.items()})
    return outputs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=ROOT / "fixtures")
    parser.add_argument("--role", choices=["marketing", "procurement", *SUPPLIERS, "coordinator", "platform"])
    args = parser.parse_args()
    try:
        results = evaluate(*load_inputs(args.fixtures))
        if args.role:
            print(json.dumps(results[args.role], indent=2))
        else:
            expected = json.loads((ROOT / "expected" / "baseline.json").read_text(encoding="utf-8"))
            require(results == expected, "baseline output mismatch")
            print("PASS: all seven recipient views match the SRS baseline.")
    except (ValueError, KeyError, OSError, TypeError):
        parser.exit(1, "Invalid or missing fixture, or baseline verification failed.\n")
