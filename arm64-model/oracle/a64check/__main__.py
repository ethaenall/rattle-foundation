# SPDX-License-Identifier: Apache-2.0
# Adapted from A64 Crosscheck 0.1.0 (see NOTICE). Run live comparisons only and require a model.
"""Compare linked ARM64 integer functions against a reference and local Lean models."""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

from . import corpus, models


def parse(argv):
    parser = argparse.ArgumentParser(prog="a64check", description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    native = actions.add_parser("run", help="compare linked functions on ARM64 with Lean and Python")
    native.add_argument("--profile", choices=("mixed",), default="mixed")
    native.add_argument("--seed", type=int, default=23)
    native.add_argument("--functions", type=int, default=32, help="1 to 512 (default 32)")
    native.add_argument("--inputs", type=int, default=32, help="1 to 4096 per function (default 32)")
    native.add_argument("--model", action="append", type=Path, required=True, metavar="PATH",
                        help="trusted local Rattle checkout or arm64-model folder, repeatable")
    native.add_argument("--json", action="store_true", help="emit a machine-readable report")
    return parser.parse_args(argv)


def execute(args):
    plan = corpus.Plan(args.seed, args.functions, args.inputs, args.profile)
    batch = corpus.collect(plan)
    report = batch.summary()
    report["mode"] = "native"
    report["host"] = f"{platform.system()} {platform.machine()}"
    report["models"] = []
    checked = set()
    for root in args.model:
        folder = root / "arm64-model" if (root / "arm64-model").is_dir() else root
        name = folder.resolve().parent.name
        try:
            fingerprint = models.fingerprint(folder)
            core = models.fingerprint(folder, core_only=True)
            if core in checked:
                raise ValueError("duplicate A64 model sources")
            with tempfile.TemporaryDirectory(prefix="a64check-model-") as tmp:
                binary = models.build(folder, Path(tmp))
                models.check(binary, batch)
            if fingerprint != models.fingerprint(folder):
                raise ValueError("model source files changed during the run")
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"model {name} failed. {exc}") from exc
        report["models"].append({"name": name, "source_sha256": fingerprint})
        checked.add(core)
    return report


def main(argv=None):
    args = parse(sys.argv[1:] if argv is None else argv)
    try:
        report = execute(args)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"a64check failed. {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"{report['functions']:,} functions, {report['cases']:,} cases, "
          f"depth {report['max_depth']}, seed {report['seed']}, {report['profile']}")
    for item in report["models"]:
        print(f"PASS   {item['name']}  {item['source_sha256'][:12]}  "
              f"{report['steps_per_model']:,} model steps")
    print(f"Corpus SHA-256  {report['corpus_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
