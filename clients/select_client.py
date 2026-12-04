"""External clients for campus_select.mpc (suppliers S1..S3 and procurement).

Uses MP-SPDZ's ExternalIO/client.py and the TLS client certificates
Player-Data/C3..C6 (S1=C3, S2=C4, S3=C5, procurement=C6). Create them once with
`Scripts/setup-clients.sh 7` in MP-SPDZ (this also keeps C0..C2 for campus_psi).

    python3 clients/select_client.py S1 --input runs/x/S1_input.json --out runs/x/S1_award.json
    python3 clients/select_client.py procurement --out runs/x/procurement.json

A supplier sends its own [price, stock, shipping] and receives only its own award.
Procurement sends nothing and receives only the recommendation.
"""
import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROLE_IDS = {"S1": 3, "S2": 4, "S3": 5, "procurement": 6}
SUPPLIERS = ("S1", "S2", "S3")
PORT_BASE = 14200      # must match select_lib.PORT_BASE
N_PARTIES = 3


def connect(spdz, role):
    os.chdir(spdz)                      # client.py loads Player-Data/C<id>.pem relative to cwd
    sys.path.insert(0, str(spdz / "ExternalIO"))
    from client import Client
    return Client(["localhost"] * N_PARTIES, PORT_BASE, ROLE_IDS[role])


def parse_procurement(raw):
    """Turn the 7 revealed integers into the procurement view (same shape as reference.py)."""
    recommended, campaign_b, quantity, x1, x2, x3, landed = raw
    if recommended == 1 and campaign_b in (0, 1):
        return {"state": "RECOMMENDED", "campaign": "B" if campaign_b else "A", "quantity": quantity,
                "allocation": dict(zip(SUPPLIERS, (x1, x2, x3))), "landed_cost": landed}
    if recommended == 0 and not any(raw):
        return {"state": "NO_RECOMMENDATION"}
    raise SystemExit("malformed procurement output")


def run_supplier(args):
    prepared = json.loads(args.input.read_text(encoding="utf-8"))
    if prepared.get("role") != args.role:
        raise SystemExit("input file belongs to role %r" % prepared.get("role"))
    client = connect(args.spdz, args.role)
    client.send_private_inputs(prepared["quote"])
    print("%s: sent quote (3 secret values)" % args.role, flush=True)
    (award,) = client.receive_outputs(1)
    args.out.write_text(json.dumps({"quantity": award}, indent=2), encoding="utf-8")
    print("%s: award written to %s" % (args.role, args.out.name), flush=True)
    return 0


def run_procurement(args):
    client = connect(args.spdz, "procurement")
    view = parse_procurement(client.receive_outputs(7))
    args.out.write_text(json.dumps(view, indent=2), encoding="utf-8")
    print("procurement: %s written to %s" % (view["state"], args.out.name), flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("role", choices=sorted(ROLE_IDS))
    parser.add_argument("--spdz", type=Path, default=HERE.parent.parent / "MP-SPDZ")
    parser.add_argument("--input", type=Path, help="supplier input from supplier_prep.py")
    parser.add_argument("--out", type=Path, required=True, help="output file for this role only")
    args = parser.parse_args()
    args.spdz = args.spdz.resolve()
    args.out = args.out.resolve()
    if args.role == "procurement":
        sys.exit(run_procurement(args))
    if not args.input:
        parser.error("--input is required for %s" % args.role)
    args.input = args.input.resolve()
    sys.exit(run_supplier(args))


if __name__ == "__main__":
    main()
