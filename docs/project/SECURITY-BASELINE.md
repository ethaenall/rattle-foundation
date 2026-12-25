# Security baseline, level 1

The [OpenSSF Open Source Project Security Baseline](https://baseline.openssf.org/versions/2026-08-28), version 2026.08.28, level 1: the 24 controls that apply to any project. Each is listed as met, partly met or not met, and by what. This is our own reading, not an audit. Level 2 asks for at least two maintainers and releases, and we have neither yet.

| Control | What it asks | State | By what |
|---|---|---|---|
| OSPS-AC-01.01 | Multi-factor sign-in for the repository | Not met | The organization does not require two-factor sign-in yet. To do: turn it on for the organization. |
| OSPS-AC-02.01 | New collaborators get the lowest permissions | Met | Collaborators are added by hand with a role; nobody is named without their agreement ([GOVERNANCE](../../GOVERNANCE.md)). |
| OSPS-AC-03.01 | Direct commits to `main` are blocked | Not met | No rule blocks them until the new CI is in. Then: a ruleset that requires a pull request and the `ci` check. |
| OSPS-AC-03.02 | Deleting `main` needs confirmation | Met | A ruleset blocks deleting `main` and rewriting its history, for everybody. |
| OSPS-BR-01.01 | CI sanitizes untrusted metadata | Met | `ci.yml` passes pull request data through `env` and never into a script text. |
| OSPS-BR-01.03 | Untrusted code gets no privileged credentials | Met | The pull request check runs on `pull_request`, with read-only `contents` and no secrets. Keep it so when workflows are added. |
| OSPS-BR-03.01 | Official channels use encrypted URIs | Met | The listed channels are the GitHub repository and the Discord invitation, both HTTPS. |
| OSPS-BR-03.02 | Distribution channels are authenticated | Not applicable yet | There is no release and no download. It applies when the first one is published. |
| OSPS-BR-07.01 | No secrets in version control | Met | GitHub's push protection for secrets is on. `no_secrets.py` also refuses a key in any commit of a pull request (`ci.yml` and `description.yml`), and before a commit for someone who ran `tools/hooks/install.sh`. |
| OSPS-DO-01.01 | User guides for the basic functions | Not applicable yet | Applies with the first release. The [guide](../../rattle/docs/GUIDE.md) and [first proof](../../antt/docs/first-proof.md) exist. |
| OSPS-DO-02.01 | A guide for reporting defects | Met | [CONTRIBUTING](../../CONTRIBUTING.md), the issue templates and [SECURITY](../../SECURITY.md). |
| OSPS-GV-02.01 | A way to discuss proposed changes | Met | Issues, pull requests, RFCs and Discord. |
| OSPS-GV-03.01 | The contribution process is written down | Met | [CONTRIBUTING](../../CONTRIBUTING.md) and [AGENTS](../../AGENTS.md). |
| OSPS-LE-02.01 | Source license is open | Met | Apache 2.0 ([LICENSE](../../LICENSE)). |
| OSPS-LE-02.02 | Released assets' license is open | Not applicable yet | No release. Apache 2.0 will apply. |
| OSPS-LE-03.01 | License file in the repository | Met | `LICENSE` at the root, and `NOTICE` for the notices of others. |
| OSPS-LE-03.02 | License with released assets | Not applicable yet | No release. |
| OSPS-QA-01.01 | Repository is public at a static URL | Met | https://github.com/rattle-foundation/rattle |
| OSPS-QA-01.02 | Public record of every change | Met | The Git history, kept whole, back to Anthropic's Rattle. |
| OSPS-QA-02.01 | A list of direct dependencies | Met | `Cargo.toml` and `Cargo.lock` in `antt/` and `stack/`, `Rattle.json` for Rattle crates. |
| OSPS-QA-04.01 | Several repositories are listed | Met | Two: this one, and [.github](https://github.com/rattle-foundation/.github) with the organization's front page. |
| OSPS-QA-05.01 | No generated executables in version control | Met | `tracked_binaries.py` refuses them on every pull request (the first stage of `ci.yml`), and in the pre-commit hook. |
| OSPS-QA-05.02 | No unreviewable binaries | Met | The same check. The few binary files that are tracked are pictures that can be looked at. |
| OSPS-VM-02.01 | Security contacts are published | Met | [SECURITY](../../SECURITY.md): GitHub's private vulnerability reporting of this repository. |

18 of 24 are met, 2 are not met and 4 are not applicable yet. The two that are not met matter most: direct pushes to `main` are not blocked until the new CI is in, and the organization does not require two-factor sign-in yet (every member has it).
