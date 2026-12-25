#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
# Copies the hooks of this folder into .git/hooks. Run it on main, and again when a hook says that it is old.
#
# Do not point core.hooksPath at this folder: Git would then run whatever hook the checked-out branch has here, and
# that is code of whoever wrote the branch. This takes that setting back if an earlier version of the docs gave it to you.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd -P)
top=$(git -C "$here" rev-parse --show-toplevel)
cd "$top"
# What this folder holds has to be what main holds: a branch of somebody else would otherwise get its hooks copied.
if ! git diff --quiet origin/main -- "$here" 2>/dev/null; then
  echo "install.sh: tools/hooks differs from origin/main, so nothing was copied; run it on main" >&2; exit 1
fi
# Where Git looks now, whatever the setting is called and wherever it is written: as it is written, but for slashes and
# dots that change nothing, and where that is.
# (`git rev-parse --git-path hooks` says where a link leads, and not that there is one.)
aim() {
  local set
  set=$(git config --type=path --get core.hooksPath) || true
  case $set in "") git rev-parse --path-format=absolute --git-path hooks ;; /* | [A-Za-z]:/*) echo "$set" ;; *) echo "$(git rev-parse --show-toplevel)/$set" ;; esac |
    sed -E 's#/(\.?/)+#/#g; s#(.)/\.?$#\1#'
}
now() { cd "$(aim)" 2>/dev/null && pwd -P; }
# Whether a folder is in what is checked out, here or in another worktree of this clone.
tree_of() { git -C "$1" rev-parse --is-inside-work-tree --path-format=absolute --git-common-dir 2>/dev/null; }
to=$(git rev-parse --path-format=absolute --git-common-dir)/hooks
# (in a submodule the list names the folder of Git and not this one)
trees=$(echo "$top"; git worktree list --porcelain | sed -n 's/^worktree //p')
# Whether a path goes through what is checked out: the folder that it names, or, as a branch can bring one that is not
# there yet and replace a link that is, the path as it is written.
in_tree() {
  local at=$1 tree
  while [ ! -d "$at" ] && [ "$at" != / ]; do at=$(dirname "$at"); done
  if [ "$(tree_of "$at")" = "$(tree_of "$here")" ]; then return 0; fi
  case $1 in "$to"|"$to"/*) return 1 ;; esac
  while IFS= read -r tree; do
    case $1 in "$tree"/.git/*) ;; "$tree"|"$tree"/*) return 0 ;; esac
  done <<< "$trees"
  return 1
}
# Whether a path is the folder of hooks as it is written. Any other way to it may go through a link that a branch can replace.
is_plain() { [ "$1" = "$to" ]; }
if [ -L "$to" ]; then
  echo "install.sh: $to is a link, so nothing was changed. Remove it, and run this again" >&2; exit 1
fi
mkdir -p "$to"
for hook in "$to"/*; do
  # Each step of a chain of links can be the one that a branch replaces.
  at=$hook
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    [ -L "$at" ] || break
    next=$(readlink "$at")
    case $next in /*) at=$next ;; *) at=$(cd "$(dirname "$at")" && pwd -P)/$next ;; esac
    folder=$(cd "$(dirname "$at")" 2>/dev/null && pwd -P) || folder=$(dirname "$at")
    if in_tree "$folder" || in_tree "$(dirname "$at")"; then
      echo "install.sh: $hook is a link into the checked-out tree, so any branch that you look at can run code here. Remove it, and run this again" >&2; exit 1
    fi
    at=$folder/$(basename "$at")
  done
done
if in_tree "$(aim)"; then
  ours=
  while IFS= read -r tree; do
    if [ -n "$(now)" ] && [ "$(now)" = "$(cd "$tree/tools/hooks" 2>/dev/null && pwd -P)" ]; then ours=yes; fi
  done <<< "$trees"
  case $ours in yes) ;; *) echo "install.sh: core.hooksPath names $(aim), which a branch that you look at can fill. Nothing was changed: take the setting out, and run this again" >&2; exit 1 ;; esac
  git config --local --unset-all core.hooksPath || true
  # It is still there if the setting is yours for every repository: then this clone gets its own.
  if in_tree "$(aim)"; then git config --local core.hooksPath "$to"; fi
  # And still, if it is this worktree's own, or is in a file that the settings include.
  if [ "$(now)" != "$(cd "$to" && pwd -P)" ]; then
    echo "install.sh: Git STILL takes its hooks from the checked-out tree, so any branch that you look at can run code here. Take out this setting, and run this again:" >&2
    git config --show-origin --get-all core.hooksPath >&2 || true
    exit 1
  fi
  echo "install.sh: on this branch, Git no longer takes its hooks from tools/hooks"
elif [ "$(now)" != "$(cd "$to" && pwd -P)" ]; then
  echo "install.sh: core.hooksPath names another folder, $(aim), so nothing was changed" >&2; exit 1
elif ! is_plain "$(aim)"; then
  echo "install.sh: core.hooksPath names $to in a roundabout way, $(aim), through a link or \"..\". If a part of that is in the checked-out tree, a branch can replace it. Nothing was changed: take the setting out, and run this again" >&2; exit 1
fi
# Each worktree can have a setting of its own.
while IFS= read -r tree; do
  [ -d "$tree" ] || continue
  if in_tree "$(cd "$tree" && aim)"; then
    echo "install.sh: in the worktree $tree, Git STILL takes its hooks from the checked-out tree. Take this setting out there, and run this again:" >&2
    git -C "$tree" config --show-origin --get-all core.hooksPath >&2 || true
    exit 1
  elif [ "$(cd "$tree" && now)" != "$(cd "$to" && pwd -P)" ]; then
    echo "install.sh: the worktree $tree has a setting of its own, core.hooksPath, so these hooks do not run there" >&2
  elif ! is_plain "$(cd "$tree" && aim)"; then
    echo "install.sh: in the worktree $tree, core.hooksPath names $to in a roundabout way, $(cd "$tree" && aim), through a link or \"..\", and a branch may be able to replace a part of that. Take the setting out there, and run this again" >&2
    exit 1
  fi
done <<< "$trees"
cd "$here"
for hook in pre-commit pre-push; do
  if [ -e "$to/$hook" ] && ! grep -q MISTAKES.yaml "$to/$hook"; then
    echo "install.sh: $to/$hook is not one of ours, so it stays" >&2; exit 1
  fi
done
for hook in pre-commit pre-push; do install -m 755 "$hook" "$to/$hook"; done
echo "install.sh: pre-commit and pre-push are in $to"
