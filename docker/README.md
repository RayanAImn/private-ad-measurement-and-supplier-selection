# MP-SPDZ in Docker

Runs the MPC parts on any OS with Docker (tested on Windows 11 with Docker Desktop, 2026-12-04).
The image contains MP-SPDZ v0.4.0 (official release binaries), TLS certificates for the three
compute operators (P0..P2) and the seven clients (C0..C6). The repo is mounted, not copied.

Build once, from the repo root:

    docker build -t coe426-mpspdz docker

Run the tests (PowerShell or cmd, from the repo root):

    docker run --rm -v "${PWD}:/work/project" coe426-mpspdz python3 run_member2_tests.py
    docker run --rm -v "${PWD}:/work/project" coe426-mpspdz python3 run_member3_tests.py

The protocol is malicious-secure by default. To run the faster semi-honest protocol instead, add
`-e CAMPUS_SECURITY=semi-honest` after `docker run --rm` (see `mpc_security.py`).

From Git Bash, prefix the command with `MSYS_NO_PATHCONV=1` so the mount path is not rewritten.

Start the role-based demo page (then open http://localhost:8000):

    docker run --rm -d --name coe426-demo -p 127.0.0.1:8000:8000 -v "${PWD}:/work/project" coe426-mpspdz python3 webapp.py --host 0.0.0.0

Open a shell in the container for manual runs:

    docker run --rm -it -v "${PWD}:/work/project" coe426-mpspdz bash

Inside, MP-SPDZ is at `/work/MP-SPDZ` and the repo at `/work/project`.

All three operators run in one container, so one administrator controls them all. This shows the
protocol working; it does not give the separation of three independent operators.
