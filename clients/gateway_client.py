"""External clients for campus_psi.mpc (platform, retailer, marketing).

Uses MP-SPDZ's ExternalIO/client.py and the existing TLS client certificates
Player-Data/C0..C2 (platform=C0, retailer=C1, marketing=C2).

    python3 clients/gateway_client.py platform  --input runs/x/platform_input.json
    python3 clients/gateway_client.py retailer  --input runs/x/retailer_input.json
    python3 clients/gateway_client.py marketing --out   runs/x/marketing_report.json

Platform and retailer send their secret inputs and then wait until the servers
close the connection, recording any bytes received afterwards (expected: none).
"""
import argparse
import json
import os
import socket
import ssl
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from owner_prep import CAMPAIGNS, flatten  # noqa: E402

ROLE_IDS = {"platform": 0, "retailer": 1, "marketing": 2}
PORT_BASE = 14100      # must match campus_lib.PORT_BASE
N_PARTIES = 3


def connect(spdz, role):
    os.chdir(spdz)                      # client.py loads Player-Data/C<id>.pem relative to cwd
    sys.path.insert(0, str(spdz / "ExternalIO"))
    from client import Client
    return Client(["localhost"] * N_PARTIES, PORT_BASE, ROLE_IDS[role])


def drain_until_close(client, timeout):
    """Return the number of bytes received on each server socket until it closes."""
    received = []
    for sock in client.sockets:
        sock.settimeout(timeout)
        total = 0
        try:
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                total += len(chunk)
        except (ssl.SSLEOFError, ssl.SSLZeroReturnError, ConnectionResetError, BrokenPipeError):
            pass
        except socket.timeout:
            total = -1                   # server never closed: not a clean result
        received.append(total)
    return received


def run_owner(args):
    prepared = json.loads(args.input.read_text(encoding="utf-8"))
    if prepared.get("role") != args.role:
        raise SystemExit("input file belongs to role %r" % prepared.get("role"))
    values = flatten(prepared)
    client = connect(args.spdz, args.role)
    client.send_private_inputs(values)
    print("%s: sent %d secret values" % (args.role, len(values)), flush=True)
    received = drain_until_close(client, args.timeout)
    status = "NO_OUTPUT_RECEIVED" if all(n == 0 for n in received) else "UNEXPECTED_DATA"
    print("%s: bytes received after input per server: %s -> %s" % (args.role, received, status), flush=True)
    return 0 if status == "NO_OUTPUT_RECEIVED" else 2


def run_marketing(args):
    client = connect(args.spdz, "marketing")
    raw = client.receive_outputs(3 * len(CAMPAIGNS))
    report = {}
    for i, c in enumerate(CAMPAIGNS):
        eligible, count, spend = raw[3 * i:3 * i + 3]
        if eligible == 1:
            report[c] = {"state": "RELEASED", "count": count, "capped_spend": spend}
        elif eligible == 0 and count == 0 and spend == 0:
            report[c] = {"state": "SUPPRESSED"}
        else:
            raise SystemExit("malformed report for campaign %s" % c)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("marketing: report %s" % json.dumps(report), flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("role", choices=sorted(ROLE_IDS))
    parser.add_argument("--spdz", type=Path, default=HERE.parent.parent / "MP-SPDZ")
    parser.add_argument("--input", type=Path, help="owner input from owner_prep.py (platform/retailer)")
    parser.add_argument("--out", type=Path, help="report file (marketing)")
    parser.add_argument("--timeout", type=float, default=600)
    args = parser.parse_args()
    args.spdz = args.spdz.resolve()
    if args.input:
        args.input = args.input.resolve()
    if args.out:
        args.out = args.out.resolve()
    if args.role == "marketing":
        if not args.out:
            parser.error("--out is required for marketing")
        sys.exit(run_marketing(args))
    if not args.input:
        parser.error("--input is required for %s" % args.role)
    sys.exit(run_owner(args))


if __name__ == "__main__":
    main()
