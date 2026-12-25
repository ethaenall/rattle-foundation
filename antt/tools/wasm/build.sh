#!/bin/sh
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
# Modified by the Open Rattle contributors, 2026.
#
# Builds `antt` as a WebAssembly module (WASI, one thread): ./tools/wasm/build.sh, from antt's folder.
# The result is target/wasm32-wasip1/release/antt.wasm. Needs the toolchain's `rust-src` component and
# the target: rustup component add rust-src; rustup target add wasm32-wasip1
set -e
cd "$(dirname "$0")/../.."
exec cargo build --release -p antt --target wasm32-wasip1 \
    -Zbuild-std=std,panic_unwind --config tools/cfg/wasm.toml "$@"
