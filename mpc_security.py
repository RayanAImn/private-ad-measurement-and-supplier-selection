"""Which MP-SPDZ protocol the project runs: one setting for every script and MPC program.

    CAMPUS_SECURITY=malicious     (default) sy-rep-ring-party.x: "SPDZ-wise" replicated secret
                                  sharing. 3 parties, honest majority, security with abort: every
                                  share carries an authentication tag (MAC), so a server that
                                  deviates from the protocol is detected and the run stops; no
                                  wrong result is released.
    CAMPUS_SECURITY=semi-honest   replicated-ring-party.x: 3 parties, honest majority, faster, but
                                  assumes every server follows the protocol.

Both are compiled with COMPILE_FLAGS. "-Z 3" makes comparisons convert shares locally among the
3 parties (edaBits), which cut phase 1 from 137 s to about 2 s under malicious security and from
51 MB to about 3 MB of traffic under semi-honest security. MP-SPDZ's other malicious 3-party
protocols were slower: malicious-rep-ring (137 s, and it does not support -Z 3) and ps-rep-ring
(133 s).

The .mpc programs read the same variable at compile time (mpc/campus_lib.py, SECURITY), because
program.active must match the protocol that runs the bytecode. Compile and run with the same value.
"""
import os

PROTOCOLS = {
    "malicious": ("Scripts/sy-rep-ring.sh", "sy-rep-ring-party.x"),
    "semi-honest": ("Scripts/ring.sh", "replicated-ring-party.x"),
}
COMPILE_FLAGS = ["-R", "64", "-Z", "3"]
LEVEL = os.environ.get("CAMPUS_SECURITY", "malicious")
if LEVEL not in PROTOCOLS:
    raise SystemExit("CAMPUS_SECURITY must be one of: " + ", ".join(PROTOCOLS))
RUN_SCRIPT, PARTY_BINARY = PROTOCOLS[LEVEL]
