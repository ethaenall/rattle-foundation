# Sign in with GitHub

Two ways, with the parts of this crate. It is pure: your program makes the requests, for example with [`client`](../client/README.md), and waits between them.

## On a web site

`oauth` with `providers::GITHUB`: send the person to `authorization_url`, check the way back with `check_redirect`, change the code for a token with `code_request_body` (sent with `Accept: application/json`: without it GitHub answers with a form, which `parse_token_response` refuses) and `parse_token_response`, then `GET https://api.github.com/user` and read the id with `GITHUB.identity`. Keep that number, not the login name: a name can change hands.

GitHub refuses a request to `api.github.com` that has no `User-Agent`, and `client` sets none: send one with your app's name. This holds for both ways.

## In a program on the person's computer

`device` (RFC 8628) needs no secret and no redirect address.

| Step | Request | With |
|---|---|---|
| 1 | `POST https://github.com/login/device/code` with `Accept: application/json` | `device::start_body`, `device::parse_start` |
| 2 | Show `user_code` and `verification_uri` | |
| 3 | Every `interval` seconds, until `expires_in`: `POST https://github.com/login/oauth/access_token` with `Accept: application/json` | `device::poll_body`, `device::parse_poll` |
| 4 | `GET https://api.github.com/user` with the token and a `User-Agent` | `providers::GITHUB.identity` |

## Register the app

1. GitHub, Settings, Developer settings, OAuth Apps, New OAuth App.
2. Name, homepage, and as the callback address the route that calls `check_redirect` (for a test: `http://localhost:8080/back`).
3. For the second way tick "Enable Device Flow". For the first, make a client secret and hand it to the program as [a secret](../deploy/github/secrets.md), never in the code.

## What has run

Both ways are tested against a stand-in that answers as [GitHub's documentation](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/authorizing-oauth-apps) describes. **Neither has run against GitHub**: that needs a registered app.
