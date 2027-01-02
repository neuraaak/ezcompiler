# How to upgrade to ezcompiler 6

ezcompiler 6.0 replaces the external `gh` CLI dependency with native REST
publishers for **GitHub**, **GitLab** (cloud and self-hosted), and
**Bitbucket**, introduces centralized credential management (`ezcompiler auth`),
and removes the legacy v4/v5 compatibility shims.

---

## What changed in 6.0

### 1. Native REST publishers (no `gh` CLI required)

`ezcompiler publish release` now calls the GitHub, GitLab, and Bitbucket REST
APIs directly over HTTPS:

- **GitHub**: creates a draft release, uploads assets (plus an installer
  `.sha256` sidecar), and publishes the release atomically. Supports
  `--resume` to recover an interrupted upload.
- **GitLab**: uploads assets to the Generic Package Registry, then creates the
  GitLab Release linking to those package assets. Supports multi-segment
  group paths (`group/subgroup/project`) and self-hosted instances via
  `release_host`, `GITLAB_URL`, or `--hostname`.
- **Bitbucket**: uploads assets to Repository Downloads and maintains
  `release-<tag>.json` and monotonic `latest.json` manifests.

You no longer need `gh` installed on developer machines or CI runners.

### 2. Centralized authentication (`ezcompiler auth`)

- **Local development**: run `ezcompiler auth login <provider>` (supports PAT
  and OAuth 2.0 Device Flow for GitHub/GitLab). Credentials are stored in your
  OS keychain (with Windows DPAPI protection).
- **CI / automation**: set environment variables (`GITHUB_TOKEN` / `GH_TOKEN`,
  `GITLAB_TOKEN` / `CI_JOB_TOKEN`, `BITBUCKET_EMAIL` + `BITBUCKET_API_TOKEN` or
  `BITBUCKET_ACCESS_TOKEN`, `R2_*`, `EZCOMPILER_SERVER_*`) and optionally pass
  `--no-keyring`.

See [Authentication and security](authentication.md) for the full reference.

!!! tip "Existing GitHub CI workflows"
    Workflows that already export `GITHUB_TOKEN` or `GH_TOKEN` continue to work
    without changes.

### 3. Remote tag safety by default

`ezcompiler publish release` now verifies that the release tag already exists
on the remote repository before creating a release.

- If the tag is missing remotely, publication is **refused** by default.
- Push the tag first (`git tag v1.2.3 && git push origin v1.2.3`), or pass
  `--create-tag` (displays a warning and requires explicit confirmation).
- Optionally pass `--expected-commit <sha>` to ensure the remote tag points to
  the exact commit you built.

### 4. Removed v5 deprecations

The following deprecated items from 4.x / 5.x have been removed:

| Removed in 6.0 | Replacement |
| :------------- | :---------- |
| `pip install ezcompiler[tufup]` | `pip install ezcompiler[eztuf]` |
| `release_type = "tufup"` / `TufupReleaser` | `release_type = "eztuf"` / `EztufReleaser` |
| `ezcompiler upload` | `ezcompiler publish update` then `ezcompiler publish release` |
| `EzCompiler.upload()` | `EzCompiler.publish_update()` and `EzCompiler.publish_release()` |
| `ezcompiler release init` / `release refresh` | `ezcompiler tuf init` / `ezcompiler tuf refresh` |
| `EzCompiler.release(..., publish=True)` | `EzCompiler.release(...)` then `publish_update()` / `publish_release()` |
| `PublishCliError` | `PublishError` / `PublishAuthError` / `PublishConflictError` / `PublishTagMismatchError` |
| `requires_gh` pytest marker | Removed (no `gh` CLI dependency) |

---

## Migration checklist

1. **Upgrade ezcompiler**:
   ```bash
   uv add "ezcompiler>=6.0,<7"
   # or with pip
   pip install "ezcompiler>=6.0,<7"
   ```
   Replace any `ezcompiler[tufup]` extra with `ezcompiler[eztuf]`.
2. **Authenticate locally**:
   ```bash
   ezcompiler auth login github   # or gitlab / bitbucket / r2 / server
   ezcompiler auth status
   ```
3. **Update scripts and CI**:
   - Replace `ezcompiler upload` with `ezcompiler publish update --yes` and
     `ezcompiler publish release --yes`.
   - Ensure your CI pushes the Git tag before running `ezcompiler publish release`,
     or explicitly passes `--create-tag --yes` if tag creation is desired.
   - Remove any `gh` CLI installation steps that were only needed for ezcompiler.
4. **Update Python API calls**:
   - Replace `compiler.upload(...)` with `compiler.publish_update(...)` and
     `compiler.publish_release(...)`.
   - Remove `publish=True` from `compiler.release(...)`.
   - Replace `PublishCliError` exception handlers with `PublishError`.
