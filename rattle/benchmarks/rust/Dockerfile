# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
# The container of the benchmark: current stable Rust on Debian 12, with perf and Python.
# Build:  docker build -t rattle-bench -f Dockerfile .
# Run:    docker run --rm --cpus 4 --cap-add PERFMON -v PACKAGE:/pkg:ro -v $PWD:/bench -v OUT:/out rattle-bench \
#           python3 /bench/bench.py --pkg /pkg --work /tmp/work --out /out/results.json
FROM rust:1-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends linux-perf python3 xz-utils file binutils util-linux \
    && rm -rf /var/lib/apt/lists/*
# mimalloc (a crate) is fetched now, so that the benchmark builds offline
RUN cargo new --quiet /tmp/warm && cd /tmp/warm && cargo add --quiet mimalloc && cargo fetch --quiet && rm -rf /tmp/warm/target
