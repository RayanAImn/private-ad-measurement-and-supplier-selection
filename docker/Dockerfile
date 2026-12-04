# MP-SPDZ v0.4.0 environment for this project (Linux container; works on Windows via Docker Desktop).
#
# Build (from the repo root):   docker build -t coe426-mpspdz docker
# Run the MPC tests:            see docker/README.md
#
# Layout inside the container: /work/MP-SPDZ (this image) and /work/project (the repo, mounted),
# so the repo's scripts find MP-SPDZ in the sibling folder ../MP-SPDZ as they expect.
FROM ubuntu:22.04

ARG MPSPDZ_VERSION=0.4.0
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates wget xz-utils python3 python3-gmpy2 openssl \
        automake build-essential clang cmake git libboost-dev libboost-filesystem-dev \
        libboost-iostreams-dev libboost-thread-dev libgmp-dev libntl-dev libsodium-dev \
        libssl-dev libtool \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /work
RUN wget -q https://github.com/data61/MP-SPDZ/releases/download/v${MPSPDZ_VERSION}/mp-spdz-${MPSPDZ_VERSION}.tar.xz \
    && tar xf mp-spdz-${MPSPDZ_VERSION}.tar.xz \
    && mv mp-spdz-${MPSPDZ_VERSION} MP-SPDZ \
    && rm mp-spdz-${MPSPDZ_VERSION}.tar.xz

WORKDIR /work/MP-SPDZ
# Use the release's prebuilt binaries when present; otherwise build the one party program we need.
RUN (Scripts/tldr.sh || true) \
    && if [ ! -x replicated-ring-party.x ]; then make -j"$(nproc)" replicated-ring-party.x; fi \
    && ./replicated-ring-party.x --help > /dev/null 2>&1; test -x replicated-ring-party.x

# TLS certificates: 3 compute operators (P0..P2) and 7 clients
# (C0 platform, C1 retailer, C2 marketing, C3..C5 suppliers S1..S3, C6 procurement).
RUN Scripts/setup-ssl.sh 3 && Scripts/setup-clients.sh 7 && c_rehash Player-Data

WORKDIR /work/project
