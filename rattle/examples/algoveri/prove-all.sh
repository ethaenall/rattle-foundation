#!/bin/sh
# Proves every package of Rattle.json. Exit status 0 means that all of them are proved.
cd "$(dirname "$0")" && exec ${RATTLE_CARGO:-cargo-rattle} prove "$@"
