"""Owner-side input preparation for the Campus Analytics Gateway (Member 2).

Each data owner runs this locally on its own data only:

    python3 owner_prep.py platform --out platform_input.json
    python3 owner_prep.py retailer --out retailer_input.json

The platform function never sees the retailer ledger, and the retailer function
never sees exposure lists. Both read the public manifest (campaign ids, SKU,
windows and run binding). The output is the fixed-size layout the MPC program
expects: per campaign, 64 platform rows (active, token) and 128 retailer rows
(active, token, capped_spend). Padding rows are all zero.
"""
import argparse
import json
from datetime import date
from pathlib import Path

PLATFORM_ROWS = 64
RETAILER_ROWS = 128
SPEND_CAP = 100_000          # halalas per buyer per campaign
TOKEN_MAX = 2**31 - 1
CAMPAIGNS = ("A", "B")       # fixed order used by the MPC program


class PrepError(ValueError):
    pass


def _check(condition, message):
    if not condition:
        raise PrepError(message)


def _token(value):
    _check(type(value) is int and 1 <= value <= TOKEN_MAX, "token outside 1..2^31-1")
    return value


def prepare_platform(tokens):
    """Deduplicate exposure tokens and pad to 64 (active, token) rows."""
    distinct = sorted({_token(t) for t in tokens})
    _check(len(distinct) <= PLATFORM_ROWS, "more than 64 distinct exposures")
    rows = [(1, t) for t in distinct]
    return rows + [(0, 0)] * (PLATFORM_ROWS - len(rows))


def prepare_retailer(ledger, sku, start, end):
    """Aggregate eligible purchases and refunds per buyer, cap, and pad to 128 rows.

    A buyer qualifies with at least one positive purchase of `sku` inside the
    inclusive window. Refunds in the window reduce spend, floored at zero, and
    spend is capped at 100,000 halalas.
    """
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    _check(first <= last, "invalid campaign window")
    totals, buyers = {}, set()
    for row in ledger:
        if row["sku"] != sku or not first <= date.fromisoformat(row["date"]) <= last:
            continue
        token, amount = _token(row["token"]), row["amount"]
        _check(type(amount) is int, "amount must be signed integer halalas")
        totals[token] = totals.get(token, 0) + amount
        if amount > 0:
            buyers.add(token)
    _check(len(buyers) <= RETAILER_ROWS, "more than 128 qualifying buyers")
    rows = [(1, t, min(max(totals[t], 0), SPEND_CAP)) for t in sorted(buyers)]
    return rows + [(0, 0, 0)] * (RETAILER_ROWS - len(rows))


def _check_binding(manifest, source):
    for key in ("sku", "snapshot", "run_id"):
        _check(source[key] == manifest[key], "source binding mismatch: " + key)
    _check(set(manifest["campaigns"]) == set(CAMPAIGNS), "manifest must define campaigns A and B")


def platform_input(manifest, platform):
    _check_binding(manifest, platform)
    return {"run_id": manifest["run_id"], "role": "platform",
            "campaigns": {c: prepare_platform(platform["exposures"][c]) for c in CAMPAIGNS}}


def retailer_input(manifest, retailer):
    _check_binding(manifest, retailer)
    campaigns = {}
    for c in CAMPAIGNS:
        cfg = manifest["campaigns"][c]
        campaigns[c] = prepare_retailer(retailer["transactions"], manifest["sku"], cfg["start"], cfg["end"])
    return {"run_id": manifest["run_id"], "role": "retailer", "campaigns": campaigns}


def flatten(prepared):
    """Flatten to the integer sequence the MPC program receives, A then B, row by row."""
    return [v for c in CAMPAIGNS for row in prepared["campaigns"][c] for v in row]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("role", choices=["platform", "retailer"])
    parser.add_argument("--fixtures", type=Path, default=Path(__file__).resolve().parent / "fixtures")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    read = lambda name: json.loads((args.fixtures / (name + ".json")).read_text(encoding="utf-8"))
    manifest = read("manifest")
    # Each role opens only its own data file.
    prepared = platform_input(manifest, read("platform")) if args.role == "platform" \
        else retailer_input(manifest, read("retailer"))
    args.out.write_text(json.dumps(prepared), encoding="utf-8")
    active = {c: sum(r[0] for r in prepared["campaigns"][c]) for c in CAMPAIGNS}
    print("%s input written to %s (active rows: %s)" % (args.role, args.out, active))


if __name__ == "__main__":
    main()
