# Release pipeline

This page explains the design rationale and layout of EzCompiler's release pipeline. For step-by-step instructions, see the [Secure Updates with eztuf](../guides/secure-updates.md) guide.

---

## Pipeline order

The build pipeline stages execute in a fixed order:

```text
version → compile → zip → installer → release
```

`installer` runs when `installer.enabled=True`, producing a Windows `setup.exe` via Inno Setup — see the [Windows Installer](../guides/windows-installer.md) guide. By default, its `.iss` script is ephemeral: it is written in a temporary directory and removed after a successful ISCC invocation, rather than left in `installer.output_dir`. A failed invocation retains it for diagnosis. Generate and adopt a script through `installer.iss_path` when a persistent, editable file is needed. `release` always runs after: the signed TUF tree is built locally from the output. `run_pipeline()` stops here — it never transfers anything. Publishing is a **separate, explicit step** (`ezcompiler publish update` / `ezcompiler publish release`), which keeps a partial or unsigned tree from ever being published.

---

## Local vs published

The pipeline produces and signs **locally**; the CLI **publishes**. Nothing irreversible happens until an operator runs a `publish` command. The irreversible publications, the TUF tree and a GitHub release, print a recap and ask for confirmation first (`--yes` skips it for automation). A release copied to `disk`, `server` or `r2` is an overwritable file and is copied without a prompt, as before.

The two publications are not equivalent, which is why they are two commands rather than one:

|                      | `publish update` (TUF tree)                                                                                                 | `publish release` (installer + ZIP)               |
| :------------------- | :-------------------------------------------------------------------------------------------------------------------------- | :------------------------------------------------ |
| Reversibility        | **None** — metadata versions are monotonic and clients refuse a lower version (anti-rollback). You supersede, never revert. | Yes — a file in a folder or bucket, overwritable. |
| Consumer             | Installed clients that **update on their own**, with no human action.                                                       | Manual download.                                  |
| Effect of a bad push | Existing installations migrate by themselves.                                                                               | Nothing until someone downloads it.               |

The confirmation lives in the CLI only: a Python method must never read stdin. From Python, `publish_update()`, `preflight_release()` and `publish_release()` run the same checks without a prompt; calling them is the deliberate step.

From the CLI or from Python, publishing an update tree that does not hold the version of the config is refused, because installed clients would see no update. `--allow-stale` (`allow_stale=True` in Python) publishes it anyway.

---

## Publication layout

When `tuf_enabled=True`, the two publications target independent destinations:

```text
<repo_endpoint>/update/      # TUF tree: signed metadata/ + targets/
<release_endpoint>/release/  # distributable ZIP archive + setup.exe (if installer.enabled)
```

The ZIP archive is named `<Project>.zip`, without a version. When the pipeline builds it, it records the project, version and SHA-256 of the archive in `<Project>.zip.build.json`. `publish release` refuses a ZIP whose record is missing or names another version, or whose content changed since: an archive left over by an earlier build is never published under the current version. Rebuild, or delete the stale archive when the current build produces no ZIP (single-file compilation).

The TUF tree (`repo_destination`/`repo_endpoint`) and the release directory (`release_destination`/`release_endpoint`) are decoupled so each can target a different backend (`disk`, `server`, or `r2` for the TUF tree). The release can also go to a platform release backend — **GitHub** (`release_destination = "github"`), **GitLab** (`release_destination = "gitlab"`, cloud or self-hosted via `release_host`), or **Bitbucket** (`release_destination = "bitbucket"`) — published directly over HTTPS REST APIs with no external CLI required; the TUF tree never can, because it must be served over HTTP on stable paths. For `r2`, each tree is written straight to its bucket prefix, with no `update/` or `release/` sub-folder.

---

### Publishing to a folder

A folder destination is often shared: other files live in it, and a client such as OneDrive may lock or synchronise it during the copy. Publishing therefore merges by default. Files are copied one by one, nothing is deleted, and `timestamp.json` is written last, so that a client never reads metadata that announces an archive not copied yet. The cost is that older installers accumulate; `release_keep` removes them. `disk_upload_mode = "replace"` restores the deletion of the folder before the copy.

---

## Client side

The eztuf *client* — checking for updates, downloading, and applying them inside the end-user application — **is** covered by ezcompiler: use `generate_updater()` to scaffold the bootstrap files, then call `update.main()` at startup. See the [Secure Updates with eztuf](../guides/secure-updates.md) guide. For advanced client behavior, refer to the [eztuf documentation](https://neuraaak.github.io/eztuf/).
