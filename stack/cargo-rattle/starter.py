#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What the packages have as `cargo-rattle`: it starts the program, `cargo_rattle.py`, which lies beside it.

Python compiles the file that it is told to run anew each time, and for a program of this size that is half of the
time of a short command. So its bytecode is kept in `__pycache__` beside it, where Python keeps a module's. It counts
only if this Python made it from these very bytes of the program (a hash, as in PEP 552, and not the time: all files
of a package have one time). It is looked for nowhere else, since whoever writes it decides what runs: whoever can
write there can write the program itself. Where that folder can't be written, the program is compiled as before.

In the repository, `cargo-rattle` is the program itself.
"""
import sys

if sys.version_info < (3, 11):
    sys.exit("cargo-rattle: this needs Python 3.11 or later, and this is Python %d.%d.%d (%s). Start it with a newer "
             "one, as `python3.12 cargo-rattle ...` (`py -3.12 cargo-rattle ...` on Windows), after installing "
             "one" % (sys.version_info[0], sys.version_info[1], sys.version_info[2],
                      sys.executable or "python"))


def _program(folder):
    """The code of `cargo_rattle.py` in FOLDER: what was kept of it, if that holds, or else compiled now, and kept."""
    import marshal
    import os
    from importlib.util import MAGIC_NUMBER, source_hash
    path = os.path.join(folder, "cargo_rattle.py")
    try:
        with open(path, "rb") as f:
            source = f.read()
    except OSError as error:
        sys.exit("cargo-rattle: %s: %s: keep `cargo-rattle` and `cargo_rattle.py` of one package together"
                 % (path, error.strerror or error))
    tag = sys.implementation.cache_tag
    if tag is None or sys.flags.optimize:  # (what `python -O` makes is something else, and nobody needs it)
        return compile(source, path, "exec", dont_inherit=True)
    head = MAGIC_NUMBER + (3).to_bytes(4, "little") + source_hash(source)  # 3: go by the hash, and check it
    kept = os.path.join(folder, "__pycache__", "cargo_rattle.%s.pyc" % tag)
    try:
        with open(kept, "rb") as f:
            data = f.read()
        if data.startswith(head):
            code = marshal.loads(memoryview(data)[len(head):])
            if isinstance(code, type(_program.__code__)):
                return code
    except (OSError, ValueError, EOFError, TypeError):  # there is none, or it was cut off
        pass
    code = compile(source, path, "exec", dont_inherit=True)
    if not sys.dont_write_bytecode:
        new = "%s.%d" % (kept, os.getpid())
        try:
            os.makedirs(os.path.dirname(kept), exist_ok=True)
            with open(new, "xb") as f:
                f.write(head + marshal.dumps(code))
            os.replace(new, kept)
        except OSError:  # no right to write here, no room, or another run has it open (Windows)
            try:
                os.unlink(new)
            except OSError:
                pass
    return code


if __name__ == "__main__":
    # (`__file__` stays this file, so that the program starts itself through it, and finds what lies beside it)
    from os.path import dirname, realpath
    exec(_program(dirname(realpath(__file__))), globals())
