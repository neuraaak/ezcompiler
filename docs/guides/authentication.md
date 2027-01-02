# Authentication and security

Starting with ezcompiler 6.0, release publishers and uploaders talk directly to
platform REST APIs (GitHub, GitLab, Bitbucket, Cloudflare R2, and HTTP servers)
with no external CLI (`gh`, `glab`) required. Credentials are managed centrally
through `ezcompiler auth` and environment variables.

---

## Resolution priority

Whenever a command needs credentials (`publish release`, `publish update`, or
`auth status`), ezcompiler resolves them in strict order:

1. **Environment variables** — always take precedence (ideal for CI/CD).
2. **System keyring** — used when no environment variable is set and
   `--no-keyring` is not passed.

Pass `--no-keyring` in CI or scripts to fail immediately when environment
variables are missing instead of falling back to a local keyring.

---

## Environment variables

| Provider | Environment variables | Notes |
| :------- | :-------------------- | :---- |
| **GitHub** | `GITHUB_TOKEN`, `GH_TOKEN` | `GITHUB_TOKEN` takes precedence over `GH_TOKEN`. |
| **GitLab** | `GITLAB_TOKEN`, `CI_JOB_TOKEN`, `GITLAB_URL` | `GITLAB_TOKEN` takes precedence over `CI_JOB_TOKEN`. `GITLAB_URL` sets the default host for self-hosted instances. |
| **Bitbucket** | `BITBUCKET_EMAIL` + `BITBUCKET_API_TOKEN` **or** `BITBUCKET_ACCESS_TOKEN` | Basic auth (Atlassian account email + API token) or Bearer auth (Repository/Workspace Access Token). |
| **Cloudflare R2** | `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | Also supports `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` fallback. |
| **HTTP Server** | `EZCOMPILER_SERVER_API_KEY` **or** `EZCOMPILER_SERVER_USERNAME` + `EZCOMPILER_SERVER_PASSWORD` | Bearer token or HTTP Basic authentication. |

!!! warning "Bitbucket App Passwords retired"
    Bitbucket Cloud retired legacy App Passwords. Use an **Atlassian API Token**
    (`BITBUCKET_EMAIL` + `BITBUCKET_API_TOKEN`) or a **Repository / Workspace
    Access Token** (`BITBUCKET_ACCESS_TOKEN`).

---

## Managing local credentials (`ezcompiler auth`)

### Login

```bash
# GitHub — OAuth Device Flow (interactive browser code)
ezcompiler auth login github --oauth --client-id <CLIENT_ID>

# GitHub — Personal Access Token (interactive hidden prompt)
ezcompiler auth login github

# GitHub — PAT from stdin (non-interactive)
printf '%s\n' "$MY_TOKEN" | ezcompiler auth login github --token-stdin

# GitLab (cloud or self-hosted)
ezcompiler auth login gitlab --hostname gitlab.company.com --token-stdin

# Bitbucket (Atlassian email + API token, or Access Token)
ezcompiler auth login bitbucket --email dev@example.com
ezcompiler auth login bitbucket --access-token

# Cloudflare R2 / HTTP server
ezcompiler auth login r2
ezcompiler auth login server --hostname uploads.example.com
```

For OAuth Device Flow, pass `--client-id` or set
`EZCOMPILER_GITHUB_CLIENT_ID` / `EZCOMPILER_GITLAB_CLIENT_ID`.

### Inspect, switch, refresh, and logout

```bash
# Show active credentials and their source (env or keyring)
ezcompiler auth status
ezcompiler auth status github --hostname github.com

# List all stored accounts
ezcompiler auth list

# Switch the default account for a provider/host
ezcompiler auth switch github --account work-user

# Refresh an OAuth token
ezcompiler auth refresh github

# Verify credentials against the remote API
ezcompiler auth test github

# Remove stored credentials
ezcompiler auth logout github --account work-user
```

---

## Multi-host and multi-account usage

- **Self-hosted GitLab**: configure `release_host = "gitlab.company.com"` in
  `[tool.ezcompiler.upload]`, set `GITLAB_URL`, or pass `--hostname` / `-H`
  on the command line. Precedence: `--hostname > GITLAB_URL > release_host > gitlab.com`.
- **Multiple accounts**: store multiple accounts per provider/host and switch
  defaults with `ezcompiler auth switch`, or select one per invocation with
  `ezcompiler publish release --account <name>`.

---

## Security model

### Keyring storage and fail-closed policy

- Credentials are stored in the OS native keychain through `keyring`:
  - **Windows**: Windows Credential Manager, with an additional **DPAPI
    (`CryptProtectData`) envelope** bound to the current user account.
  - **macOS**: macOS Keychain.
  - **Linux**: SecretService (GNOME Keyring) or KWallet.
- **Fail-closed**: ezcompiler refuses insecure fallback backends
  (`PlaintextKeyring`, `NullKeyring`, `FailKeyring`) with
  `KeyringUnavailableError`. In headless or container environments without a
  secure keyring, use environment variables with `--no-keyring`.
- **No secrets on disk or CLI arguments**: tokens are never accepted as CLI
  flags (which would leak into process lists and shell history) and are never
  stored in `pyproject.toml`, `ezcompiler.yaml`, or `ezcompiler.json`.

### Transport and release integrity

- **HTTPS required**: plain HTTP is rejected for remote hosts (only `localhost`
  and `127.0.0.1` are permitted over HTTP for local testing).
- **Redirect auth-stripping**: `Authorization` and `Cookie` headers are stripped
  on cross-origin redirects (for example, S3 pre-signed download redirects on
  Bitbucket).
- **Secret redaction**: tokens and authorization headers are scrubbed from
  error messages and debug logs.
- **Tag & commit verification**: `publish release` verifies that the target Git
  tag already exists remotely (and optionally matches `--expected-commit`).
  Missing tags are refused unless `--create-tag` is explicitly passed and
  confirmed.
- **Anti-TOCTOU asset hashing**: SHA-256 digests are computed before
  confirmation and re-verified immediately before upload, and a `.sha256`
  sidecar is published alongside Windows installers.
