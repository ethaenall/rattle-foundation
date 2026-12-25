# Give a Rattle program a secret in GitHub Actions

[`secrets.yml`](secrets.yml) hands one secret of your repository to your program, as an environment variable.

1. Make the secret: Settings, Secrets and variables, Actions, New repository secret. Or `gh secret set API_KEY`, which asks for the value, so that it stays out of your shell's history.
2. Copy `secrets.yml` to `.github/workflows/secrets.yml` and set `PROGRAM` and the name of the variable.
3. Read it in the program. Say that it came, never what it is:

```rust
#[unconfined]
fn main() {
    match std::env::var("API_KEY") {
        Ok(key) => eprintln!("API_KEY is set, {} bytes", key.len()),
        Err(_) => eprintln!("API_KEY is not set"),
    }
}
```

| Rule | Why |
|---|---|
| Put `env:` on the one step that needs it | No other step sees the value |
| Never print it, nor anything made from it | GitHub hides the exact text in the log, not a part of it or its base64 |
| Do not pass it as an argument | Other processes can read arguments |
| A pull request from a fork gets no secret | GitHub's rule; do not work around it with `pull_request_target` |

Nothing in Rattle marks a value as secret: it does not stop your program from printing it.

## What has run

On 2026-12-25, in a private repository: the program printed that `API_KEY` was set and how long it was, and the log showed `***` for the value.
