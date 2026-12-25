# lsp

A language server for Rattle source files, `.rt` and `.rs`. An editor starts
the `lsp` program and speaks the
[Language Server Protocol](https://microsoft.github.io/language-server-protocol/)
with it over standard input and output. AnTT files have
[a server of their own](../../antt/docs/editor-setup.md).

| Feature | Where the answer comes from |
|---|---|
| Errors and warnings as you type | A command that you give, such as a step of the `rattle` compiler |
| Go to definition | The text of the crate, by names and scopes |
| Hover: the declaration and its doc comment | The same |
| Completion: variables, items, fields, methods, variants, keywords | The same |
| Open proof goals: a problem on the line of each, a hover with the goal and its facts, and an action that adds its answer to `proofs/Lib.antt` | A second command that you give, such as `cargo rattle prove --message-format json` |
| Find references | The same, over the workspace if the name is public |
| Document symbols: fields in their type, methods in their `impl` | The text of the file |
| Rename | The same as references, and only where no place is in doubt |

## Errors

Put the command after `--`:

```
lsp -- rattle mir src/lib.rt --crate-name hello --output {out} --interface /path/to/core.interface
```

- It runs when typing pauses for 300 ms. A further change stops it and starts
  again.
- It runs in a copy of the workspace that has the editor's text of each open
  file, so nothing has to be saved. All other files are links, so the copy is
  cheap, but a command that writes to one of them writes to your workspace.
- `{out}` is a file that is thrown away with the copy.
- It reads what the compiler prints: `error: MESSAGE` or
  `error[CODE]: MESSAGE`, then ` --> FILE:LINE:COLUMN`.
- The command comes from your editor's settings alone. Nothing in a workspace
  can choose what runs, but the command itself reads the workspace's files.

Without a command, everything else still works.

## What it reads

The files below the workspace's folder, and what the editor has open. A request
about any other path gets no answer, also if a link in the workspace leads
there. Of an open file outside the workspace, the files beside it are not read.
Hidden folders, `target`, `node_modules` and links are not searched.

## Rename

A rename changes the text of one crate, so it must not guess. It is refused, with
the place and the reason, as soon as one place is in doubt:

- a field or method of a value, as in `p.x`, whose type only the compiler knows;
- a name with several declarations, or one that belongs to a trait;
- `P { x }`, which is a field and a variable at once, and `"{x}"` in a string;
- a name that a contract, a proof, a spec, an attribute or a macro's rule has;
- a name that another crate of the workspace has;
- a new name that is already used in one of the files that would change;
- a file that has the name, but is not UTF-8 or behind a link, which can make it
  part of another crate too;
- a file longer than 8 MiB, a folder that can't be opened, or more than 20,000
  files, as nobody can tell whether the name is there;
- a file outside the workspace, or one that the editor has open by another path
  (through a link, or with other capitals), as its unsaved text could be lost.

The answer has the version of each open file, so that the editor can refuse it if
you have typed since. An editor that can't take versions gets the changes alone.

Expect a refusal for most fields and for many methods. A name that only a macro's output has is not seen, so build the
crate after a rename.

## Open proof goals

Put the command before the check, after `--goals`, and end it with `--` if a check follows:

```
lsp --goals cargo rattle prove --message-format json -- rattle mir ...
```

- It runs when a file is saved (`.rt`, `.rs` or `.antt`), never while typing, in the workspace's folder, which
  has to be the one with `Rattle.json`. It reads what is on the disk, so unsaved text is not proved.
- One run at a time: a new save ends the run that is going, and everything that it started, and begins again.
  The command `rattle.goals.stop` (`workspace/executeCommand`) ends it and starts none, and `rattle.goals.run`
  starts one without a save. The editor extension has both as commands.
- The command prints the lines that [stack/cargo-rattle/PROVE-JSON.md](../cargo-rattle/PROVE-JSON.md) describes. A
  line of another version, a run with no last line and a last line that is not `proved` or `refused` show no
  goals, and the server says why. A goal outside the workspace, or on a line that the file does not have, is
  only said in the log.
- Each goal is a problem from its line to the end of the line, with the function, the goal's name and what it
  says. Hover on that line shows the goal, what may be used and what the compiler said under it. The action
  "Add the answer of goal ... to proofs/Lib.antt" puts the answer that the compiler printed into that file of
  the crate that the line is in: the imports after its `mod` line, the rest at its end, or the whole text in a
  new file if the editor can make one. Only the first goal of a function has its answer printed.
- Like the check, the command comes from your editor's settings alone, and it writes to the workspace
  (`target/`).

## What it does not know

It has no types. `x.len` therefore leads to every field and method `len` of the
crate, and completion after `x.` offers those of all types; after `self.` and
`Self::` only the type's own. Items that a macro writes, names renamed with `as`
and generic parameters are not found. When the crate has no such name, the rest
of the workspace is searched. The check needs symbolic links, so it runs on
macOS and Linux only.

For the same reason references show each place that has the name and could mean
it, which can be too many. Better answers need three things that no step of
`rattle` prints today: where each name was declared, the type of each
expression, and which name of AnTT each name in a contract or proof stands for.

## Use it in an editor

Build it: `STACK_OUT=DIR stack/test.sh lsp` leaves the program at `DIR/lsp`. Open
the folder that the check command's paths start from. The settings below run a
program, so they belong in your own settings and not in a project's.

### VS Code

[editor/](editor) is an extension without dependencies. It gives `.rt` files
highlighting, and starts the program for errors, hover, go to definition,
completion and open proof goals. It does not offer references, document
symbols, rename or the action that adds a goal's answer. It tells the program
about `.rt` files only, so saving a `.rs` or `.antt` file starts no proof run.
It is not published anywhere; start the editor with it:

```
code --extensionDevelopmentPath=/path/to/rattle/stack/lsp/editor /path/to/project
```

In your user settings:

```json
"rattle-lsp.path": "/path/to/DIR/lsp",
"rattle-lsp.check": ["rattle", "mir", "src/lib.rt", "--crate-name", "hello", "--output", "{out}", "--interface", "/path/to/core.interface"],
"rattle-lsp.goals": ["cargo", "rattle", "prove", "--message-format", "json"]
```

`rattle-lsp.goals` is the command for [open proof goals](#open-proof-goals).
Leave it out to show none. The command **Rattle language server: Show the open
proof goals now** runs it, and **Stop the proof run** ends it.

A workspace's settings can't change these three, and the program doesn't start in
a workspace that you have not trusted. Without a path there is only
highlighting. The command **Rattle language server: Restart** starts the program
again after you have built it, and its messages are in the output **Rattle
language server**. With more than one folder in a window, the first is the
workspace. A contract's AnTT gets a few colors only.

### Editors that take a command

To see errors, add `--` and the check command to the program's arguments.

Neovim 0.11, in `init.lua`:

```lua
vim.filetype.add({ extension = { rt = "rattle" } })
vim.lsp.config("rattle", { cmd = { "/path/to/DIR/lsp" }, filetypes = { "rattle" }, root_markers = { ".git" } })
vim.lsp.enable("rattle")
```

Helix, in `languages.toml`:

```toml
[language-server.rattle]
command = "/path/to/DIR/lsp"

[[language]]
name = "rattle"
scope = "source.rattle"
file-types = ["rt"]
roots = [".git"]
comment-token = "//"
language-servers = ["rattle"]
```

Emacs, with Eglot:

```elisp
(define-derived-mode rattle-mode prog-mode "Rattle")
(add-to-list 'auto-mode-alist '("\\.rt\\'" . rattle-mode))
(with-eval-after-load 'eglot
  (add-to-list 'eglot-server-programs '(rattle-mode "/path/to/DIR/lsp")))
```

Any other editor needs the same three things: the path, the ending `.rt` and the
folder.

A file is read with a budget of looking ahead (100 steps for each token, and 100,000 more), so that text
that is nothing but `let let let ...` costs a pass and not a minute; past the budget, the rest of the file has
no variables.

Nothing here is proved. Tests: `stack/test.sh lsp`. Negative controls:
`stack/controls.py lsp`.
