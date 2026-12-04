"""Supplier-side input preparation (Member 3).

Each supplier runs this locally on its own quote only:

    python3 supplier_prep.py S1 --out runs/x/S1_input.json

The quote is checked against the public manifest (SKU, snapshot, run id) and
the SRS ranges, then written as the three integers the MPC program receives:
[price, stock, shipping]. Price and shipping are in halalas, stock in units.

public_params(manifest) returns the public compile arguments of
mpc/campus_select.mpc: quantity A, quantity B, ad cost A, ad cost B.
"""
import argparse
import json
from pathlib import Path

SUPPLIERS = ("S1", "S2", "S3")
CAMPAIGNS = ("A", "B")
PRICE_MAX = 100_000        # halalas per unit
STOCK_MAX = 100            # units
SHIPPING_MAX = 500_000     # halalas per supplier used
QUANTITY_MAX = 100
AD_COST_MAX = 10_000_000   # halalas


class PrepError(ValueError):
    pass


def _check(condition, message):
    if not condition:
        raise PrepError(message)


def _integer(value, low, high, name):
    _check(type(value) is int and low <= value <= high, "%s outside %d..%d" % (name, low, high))
    return value


def supplier_input(manifest, quote, role):
    """Validate one supplier's own quote and return its private MPC input."""
    _check(role in SUPPLIERS and manifest["suppliers"] == list(SUPPLIERS), "invalid supplier roster")
    _check(quote.get("supplier") == role, "quote belongs to another supplier")
    for key in ("sku", "snapshot", "run_id"):
        _check(quote.get(key) == manifest[key], "source binding mismatch: " + key)
    values = [_integer(quote.get("price"), 1, PRICE_MAX, "price"),
              _integer(quote.get("stock"), 0, STOCK_MAX, "stock"),
              _integer(quote.get("shipping"), 0, SHIPPING_MAX, "shipping")]
    return {"run_id": manifest["run_id"], "role": role, "quote": values}


def public_params(manifest):
    """Public, approved job settings: [quantity_A, quantity_B, ad_cost_A, ad_cost_B]."""
    _check(manifest["currency"] == "SAR", "invalid currency")
    _check(set(manifest["campaigns"]) == set(CAMPAIGNS), "manifest must define campaigns A and B")
    cfg = manifest["campaigns"]
    return ([_integer(cfg[c]["quantity"], 1, QUANTITY_MAX, "quantity") for c in CAMPAIGNS] +
            [_integer(cfg[c]["ad_cost"], 0, AD_COST_MAX, "ad_cost") for c in CAMPAIGNS])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("role", choices=SUPPLIERS)
    parser.add_argument("--fixtures", type=Path, default=Path(__file__).resolve().parent / "fixtures")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    read = lambda name: json.loads((args.fixtures / (name + ".json")).read_text(encoding="utf-8"))
    # A supplier opens only the public manifest and its own quote file.
    prepared = supplier_input(read("manifest"), read(args.role), args.role)
    args.out.write_text(json.dumps(prepared), encoding="utf-8")
    print("%s input written to %s" % (args.role, args.out))


if __name__ == "__main__":
    main()
