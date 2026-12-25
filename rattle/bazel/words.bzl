# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""The NAME=PATH words that the compiler is given, with one place that refuses a word it could read two ways."""

def named(name, path):
    """The word NAME=PATH. A name or a path with an `=` is refused: the compiler can't tell which `=` ends the name."""
    if "=" in name or "=" in path:
        fail("`%s` and `%s` can't be given to the compiler as NAME=PATH, since it can't tell which `=` ends the name. Rename the file or the folder that has the `=`" % (name, path))
    return "%s=%s" % (name, path)
