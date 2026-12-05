"""MPC building blocks for the Campus Analytics Gateway (Member 2).

Imported from .mpc programs compiled with MP-SPDZ (`./compile.py -R 64 -Z 3 ...`).
Everything here operates on secret shares (sint). No function in this module
reveals a value to the compute operators or prints a secret.

Client roles (TLS client certificates Player-Data/C<id>.pem):
    PLATFORM = 0   sends 64 (active, token) rows per campaign
    RETAILER = 1   sends 128 (active, token, capped_spend) rows per campaign
    MARKETING = 2  receives only the release-gated report

Member 3 interface: see campaign_measures() and HANDOFF_LAYOUT.
"""
import os

from Compiler.types import sint, regint
from Compiler.library import (listen_for_clients, accept_client_connection,
                              runtime_error_if, print_ln)
from Compiler.instructions import closeclientconnection

# Protocol choice, read at compile time; must match the run script (see ../mpc_security.py).
# "malicious": malicious-rep-ring-party.x (default); "semi-honest": replicated-ring-party.x.
SECURITY = os.environ.get("CAMPUS_SECURITY", "malicious")
assert SECURITY in ("malicious", "semi-honest"), "CAMPUS_SECURITY must be malicious or semi-honest"

PORT_BASE = 14100
PLATFORM, RETAILER, MARKETING = 0, 1, 2
N_CLIENTS = 3
CAMPAIGNS = ("A", "B")
PLATFORM_ROWS, RETAILER_ROWS = 64, 128
RELEASE_THRESHOLD = 10

# Secret shares written for Member 3, in Persistence/Transactions-P<i>.data,
# starting at share position 0. Order is fixed:
HANDOFF_LAYOUT = ("spend_A", "eligible_A", "spend_B", "eligible_B")


def accept_clients(port=PORT_BASE):
    """Accept exactly the platform, retailer and marketing clients (ids 0, 1, 2).

    The client id is bound to the client's TLS certificate C<id>, so a client
    cannot connect under another role's id without that role's key.
    """
    listen_for_clients(port)
    ids = [accept_client_connection(port) for _ in range(N_CLIENTS)]
    for cid in ids:
        runtime_error_if(cid >= N_CLIENTS, 'unexpected client id %s', cid)
    # Three ids below 3 are exactly {0, 1, 2} iff they are pairwise distinct.
    a, b, c = ids
    runtime_error_if((a == b) + (b == c) + (a == c), 'duplicate client id')
    print_ln('All %s clients connected.', N_CLIENTS)


def close_clients():
    for cid in range(N_CLIENTS):
        closeclientconnection(regint(cid))


def receive_platform():
    """Return {campaign: (active, token)}: lists of 64 sint each (registers, no memory)."""
    values = sint.receive_from_client(len(CAMPAIGNS) * PLATFORM_ROWS * 2, regint(PLATFORM))
    out, k = {}, 0
    for c in CAMPAIGNS:
        block = values[k:k + 2 * PLATFORM_ROWS]
        out[c] = (block[0::2], block[1::2])
        k += 2 * PLATFORM_ROWS
    return out


def receive_retailer():
    """Return {campaign: (active, token, capped_spend)}: lists of 128 sint each."""
    values = sint.receive_from_client(len(CAMPAIGNS) * RETAILER_ROWS * 3, regint(RETAILER))
    out, k = {}, 0
    for c in CAMPAIGNS:
        block = values[k:k + 3 * RETAILER_ROWS]
        out[c] = (block[0::3], block[1::3], block[2::3])
        k += 3 * RETAILER_ROWS
    return out


def intersection_sum(p_act, p_tok, r_act, r_tok, r_spend):
    """Private intersection-sum over fixed-size padded inputs.

    For every retailer row j:
        hits_j    = sum_i p_act[i] * (p_tok[i] == r_tok[j])     (all 64 x 128 pairs)
        matched_j = r_act[j] * (hits_j > 0)
    count = sum_j matched_j ; spend = sum_j matched_j * r_spend[j]

    Multiplying by both active flags keeps zero-padded rows from matching each
    other. Testing hits_j > 0 (instead of using hits_j) counts a buyer once even
    if the platform list were to contain a duplicate token. The per-row
    `matched` vector never leaves this function and is never revealed.
    Returns (count, spend) as sint.
    """
    assert len(p_act) == len(p_tok) == PLATFORM_ROWS
    assert len(r_act) == len(r_tok) == len(r_spend) == RETAILER_ROWS
    # Pure register computation, unrolled at compile time: no secret memory
    # accesses, so the compiler's instruction reordering cannot change results.
    r_tok_v = sint.concat(r_tok)
    hits = sint(0, size=RETAILER_ROWS)
    for i in range(PLATFORM_ROWS):
        eq = r_tok_v == p_tok[i].expand_to_vector(RETAILER_ROWS)
        hits = hits + eq * p_act[i].expand_to_vector(RETAILER_ROWS)

    matched = sint.concat(r_act) * (hits > 0)
    return matched.sum(), (matched * sint.concat(r_spend)).sum()


def release_rule(count, spend):
    """Apply the k=10 release rule inside MPC.

    Returns (eligible, report_count, report_spend), all sint. eligible is 1 iff
    count >= 10. When eligible is 0, report_count and report_spend are exactly 0,
    so a suppressed report carries no information beyond the suppression bit.
    """
    eligible = count >= RELEASE_THRESHOLD
    return eligible, eligible * count, eligible * spend


def campaign_measures(platform, retailer):
    """Member 3 in-program interface.

    Returns {campaign: {"count", "spend", "eligible"}} with every value a sint
    (secret). "spend" is the capped matched spend in halalas (not gated);
    "eligible" is the secret release flag (count >= 10).
    """
    res = {}
    for c in CAMPAIGNS:
        count, spend = intersection_sum(*platform[c], *retailer[c])
        eligible, _, _ = release_rule(count, spend)
        res[c] = {"count": count, "spend": spend, "eligible": eligible}
    return res


def send_marketing_report(measures):
    """Send [eligible, count, spend] per campaign (A then B) to the marketing client only.

    Values stay secret-shared until the marketing client reconstructs them, so
    the compute operators and the platform and retailer clients receive nothing.
    """
    report = []
    for c in CAMPAIGNS:
        m = measures[c]
        eligible, count, spend = m["eligible"], m["eligible"] * m["count"], m["eligible"] * m["spend"]
        report += [eligible, count, spend]
    sint.reveal_to_clients([regint(MARKETING)], report)


def export_for_member3(measures, position=0):
    """Write secret shares for a later MPC program (Member 3), layout HANDOFF_LAYOUT.

    Each operator writes only its own share to Persistence/Transactions-P<i>.data.
    Member 3 reads them with:  _, vals = sint.read_from_file(0, 4)
    """
    shares = []
    for c in CAMPAIGNS:
        shares += [measures[c]["spend"], measures[c]["eligible"]]
    sint.write_to_file(shares, position=position)
