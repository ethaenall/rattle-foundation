#!/usr/bin/env python3
# Copyright 2026 Rattle Foundation contributors
# SPDX-License-Identifier: Apache-2.0
"""Writes the vector files of `src/mlkem768.rs` and `src/sha3.rs` from the published files, choosing cases.

    python3 -I stack/crypto/mlkem_vectors.py DOWNLOADS

DOWNLOADS is a folder with:

* `acvp_keyGen.json`, `acvp_encapDecap.json`: `internalProjection.json` of `ML-KEM-keyGen-FIPS203` and
  `ML-KEM-encapDecap-FIPS203` of usnistgov/ACVP-Server, commit 3adf0837732eab0f801b387692b2db2166687208
  (`gen-val/json-files/`);
* `mlkem_768_test.json`, `mlkem_768_encaps_test.json`, `mlkem_768_keygen_seed_test.json`,
  `mlkem_768_semi_expanded_decaps_test.json`: `testvectors_v1/` of C2SP/wycheproof, commit
  cb2308fa39a7451e03405ef4796d62dc9924d82d (Apache-2.0; the written file says so);
* a folder `sha3` with the `.rsp` files of NIST's `sha-3bytetestvectors.zip` and `shakebytetestvectors.zip`
  (csrc.nist.gov, Cryptographic Algorithm Validation Program).

The choice, which is the same on every run:

* A long value that is only an output (an encapsulation key, a decapsulation key, a ciphertext from
  encapsulation) is kept as its SHA3-256, computed here with `hashlib`.
* ACVP, ML-KEM-768: all 25 key generations; the first 8 of the 25 encapsulations; all 10 decapsulations (5 of them
  with a modified ciphertext); all 10 checks of an encapsulation key. The checks of a decapsulation key are left
  out: the crate never reads one from bytes.
* Wycheproof: all 100 key generations; of `mlkem_768_test.json` the `strcmp` case, the 8 cases with one byte of the
  ciphertext changed, and the first cases of each comment (5 of the seeds of round 3, 3 of each other comment); of
  the encapsulation file the 12 keys over the modulus of CCTV, 8 spread over the 100 keys that are not reduced and,
  of the valid cases, 3 of each kind whose comment names Rho and 2 of each other kind;
  of the decapsulation file the valid case and the two cases against a comparison
  that stops early. Cases about a wrong length are left out: the types fix the lengths.
* FIPS 202: of each ShortMsg file the messages of 0, 1 and 2 bytes and of rate - 2, rate - 1 and rate bytes; of
  each LongMsg file the first three messages; of each VariableOut file the first, the shortest and the longest
  output. CAVP has no output longer than 140 bytes, so longer ones are made here with `hashlib` (marked `hashlib`).
"""
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def h(hex_string):
    return hashlib.sha3_256(bytes.fromhex(hex_string)).hexdigest()


def load(folder, name):
    with open(os.path.join(folder, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def write(path, head, lines):
    full = os.path.join(HERE, "testdata", path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="ascii", newline="\n") as f:
        f.write("".join("# %s\n" % line for line in head) + "".join(line.lower() + "\n" for line in lines))
    print("%s: %d cases, %d bytes" % (path, len(lines), os.path.getsize(full)))


def first_of_each_comment(tests, count):
    seen = {}
    for t in tests:
        kind = re.sub(r"\d+", "", t.get("comment", ""))
        if seen.setdefault(kind, []) is not None and len(seen[kind]) < count(kind):
            seen[kind].append(t)
    return [t for chosen in seen.values() for t in chosen]


def acvp(folder):
    lines = []
    for group in load(folder, "acvp_keyGen")["testGroups"]:
        if group["parameterSet"] == "ML-KEM-768":
            for t in group["tests"]:
                lines.append("keygen %s %s %s %s" % (t["d"], t["z"], h(t["ek"]), h(t["dk"])))
    for group in load(folder, "acvp_encapDecap")["testGroups"]:
        if group["parameterSet"] != "ML-KEM-768":
            continue
        if group["function"] == "encapsulation":
            for t in group["tests"][:8]:
                lines.append("encaps %s %s %s %s" % (t["ek"], t["m"], h(t["c"]), t["k"]))
        elif group["function"] == "decapsulation":
            for t in group["tests"]:
                lines.append("decaps %s %s %s" % (t["dk"], t["c"], t["k"]))
        elif group["function"] == "encapsulationKeyCheck":
            for t in group["tests"]:
                lines.append("ekcheck %s %d" % (t["ek"], int(t["testPassed"])))
    write("mlkem/acvp_768.txt", [
        "NIST ACVP-Server, ML-KEM-768, commit 3adf0837732eab0f801b387692b2db2166687208. Public domain (NIST).",
        "Written by stack/crypto/mlkem_vectors.py, which says which cases and why. ek_h, dk_h, c_h: SHA3-256.",
        "keygen d z ek_h dk_h | encaps ek m c_h k | decaps dk c k | ekcheck ek passes",
    ], lines)


def wycheproof(folder):
    lines = []
    for group in load(folder, "mlkem_768_keygen_seed_test")["testGroups"]:
        for t in group["tests"]:
            lines.append("keygen %s %s %s %s" % (t["seed"][:64], t["seed"][64:], h(t["ek"]), h(t["dk"])))
    for group in load(folder, "mlkem_768_test")["testGroups"]:
        valid = [t for t in group["tests"] if t["result"] == "valid"]
        source = group["source"]["name"]
        if "strcmp" in source or "implicit" in source or "Malleable" in str(valid[:1]):
            chosen = valid
        else:
            chosen = first_of_each_comment(valid, lambda kind: 5 if "round" in kind else 3)
        for t in chosen:
            lines.append("seed %s %s %s %s" % (t["seed"], h(t["ek"]), t["c"], t["K"]))
    for group in load(folder, "mlkem_768_encaps_test")["testGroups"]:
        tests = group["tests"]
        if "modulus" in group["source"]["name"]:
            for t in tests:
                lines.append("ekcheck %s 0" % t["ek"])
            continue
        # A length the types do not allow is not a case for us.
        tests = [t for t in tests if len(t["ek"]) == 2368]
        bad = [t for t in tests if t["result"] == "invalid"]
        for t in bad[:: max(1, len(bad) // 8)][:8]:
            lines.append("ekcheck %s 0" % t["ek"])
        for t in first_of_each_comment([t for t in tests if t["result"] == "valid"], lambda kind: 3 if "Rho" in kind else 2):
            lines.append("encaps %s %s %s %s" % (t["ek"], t["m"], h(t["c"]), t["K"]))
    for group in load(folder, "mlkem_768_semi_expanded_decaps_test")["testGroups"]:
        for t in group["tests"]:
            if t["result"] == "valid":
                lines.append("decaps %s %s %s" % (t["dk"], t["c"], t["K"]))
    write("wycheproof/mlkem_768.txt", [
        "Wycheproof test vectors, https://github.com/C2SP/wycheproof, commit cb2308fa39a7451e03405ef4796d62dc9924d82d",
        "License: Apache-2.0, https://github.com/C2SP/wycheproof/blob/cb2308fa39a7451e03405ef4796d62dc9924d82d/LICENSE",
        "Changed: cases of testvectors_v1/mlkem_768_* chosen and written as lines by stack/crypto/mlkem_vectors.py.",
        "ek_h, dk_h, c_h: SHA3-256 of the value in the file.",
        "keygen d z ek_h dk_h | seed seed ek_h c k | encaps ek m c_h k | ekcheck ek passes | decaps dk c k",
    ], lines)


def fips202(folder):
    lines = []
    for name, rate in (("SHA3_256", 136), ("SHA3_512", 72), ("SHAKE128", 168), ("SHAKE256", 136)):
        tag = name.lower()
        def records(kind):
            with open(os.path.join(folder, "sha3", name + kind + ".rsp"), encoding="ascii") as f:
                for block in re.split(r"\n\s*\n", f.read().replace("\r", "")):
                    fields = dict(re.findall(r"^(\w+) = ([0-9a-fA-F]*)$", block, re.M))
                    if "Msg" in fields:
                        if "Len" in fields and fields["Len"] == "0":
                            fields["Msg"] = ""
                        yield fields
        def line(r):
            return "%s %s %s" % (tag, r["Msg"] or "-", r.get("MD") or r["Output"])
        short = list(records("ShortMsg"))
        lines += [line(r) for r in short if len(r["Msg"]) // 2 in (0, 1, 2, rate - 2, rate - 1, rate)]
        lines += [line(r) for r in list(records("LongMsg"))[:3]]
        if name.startswith("SHAKE"):
            out = list(records("VariableOut"))
            by_length = sorted(out, key=lambda r: len(r["Output"]))
            lines += [line(r) for r in (out[0], by_length[0], by_length[-1])]
            shake = getattr(hashlib, "shake_" + name[5:])
            for size, length in ((0, rate), (rate - 1, rate + 1), (rate + 1, 3 * rate + 5)):
                message = bytes(i % 251 for i in range(size))
                lines.append("%s %s %s" % (tag, message.hex() or "-", shake(message).hexdigest(length)))
                lines[-1] += " hashlib"
    write("fips202/sha3.txt", [
        "NIST CAVP, sha-3bytetestvectors.zip and shakebytetestvectors.zip (public domain), and, marked hashlib,",
        "outputs longer than a block made by Python's hashlib. Written by stack/crypto/mlkem_vectors.py.",
        "function message output [hashlib]; - is the empty message",
    ], lines)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    acvp(sys.argv[1])
    wycheproof(sys.argv[1])
    fips202(sys.argv[1])
