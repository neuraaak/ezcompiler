# How to set up secure updates with eztuf

This guide explains how to integrate **eztuf** (the [tufup](https://github.com/dennisvang/tufup) fork built on python-tuf 7) into your ezcompiler build pipeline to produce signed, TUF-compliant update repositories for your compiled applications.

> **Scope.** This guide covers the full loop: packaging a compiled bundle into a signed TUF tree, uploading it, **and** wiring the self-updating client into your app. For background on the pipeline design and publish layout, see [Release pipeline](../concepts/about-release-pipeline.md).

---

## 🔧 Prerequisites

Install the optional extra:

```bash
pip install ezcompiler[eztuf]
```

eztuf requires Python ≥ 3.13 and depends on `python-tuf` 7 and `securesystemslib` 1.

!!! note "Upgrading from ezcompiler 4.x"
    Existing keystores use the tufup format: convert them once with
    `ezcompiler tuf migrate-keys`. See [Upgrade to ezcompiler 5](upgrade-to-v5.md).

---

## 📝 Step 1 — Initialize signing keys (one-time admin operation)

> **Important.** Key initialization is a deliberate, offline step. Keys are **never** generated automatically during a build.

Use the `ezcompiler` CLI to initialize the key set and the repository skeleton:

```bash
ezcompiler tuf init
```

The paths (`tuf_repo_dir`, `tuf_keys_dir`) are read from the project config file (auto-detected in the current directory). You can also point to a specific config:

```bash
ezcompiler tuf init --config path/to/ezcompiler.config.yaml
```

This creates:

- `./keystore/` — signing keys (root, targets, snapshot, timestamp).
- `./repo/metadata/` — the initial signed metadata (`./repo/targets/` receives the archives at release time).

**Security rules for keys:**

- Add `keystore/` to `.gitignore` — never commit private keys.
- Store offline keys (root, targets) on encrypted media; keep online keys (snapshot, timestamp) accessible only from the build machine.

---

## 📝 Step 2 — Configure `CompilerConfig`

```python
from pathlib import Path
from ezcompiler import EzCompiler, CompilerConfig

config = CompilerConfig(
    version="2.0.0",
    project_name="MyApp",
    main_file="src/main.py",
    include_files={"files": [], "folders": []},
    output_folder=Path("dist"),
    # Release options
    tuf_enabled=True,                 # turn on the TUF release + updater
    tuf_repo_dir=Path("repo"),        # local TUF repository root
    tuf_keys_dir=Path("keystore"),    # signing keys directory
    # Upload destinations (split: TUF tree vs. installer zip)
    repo_destination="server",        # disk | server | r2 — where the TUF tree lands
    repo_endpoint="https://uploads.example.com/MyApp",   # upload target for the TUF tree
    release_destination="server",     # disk | server — where the installer zip lands
    release_endpoint="https://uploads.example.com/MyApp",
    # Client updater — the URL the compiled app polls for updates
    repo_public_url="https://updates.example.com/MyApp",
)
```

> **Destinations.** The TUF tree and the installer ZIP are uploaded **separately**:
> `repo_destination`/`repo_endpoint` control the signed TUF tree, `release_destination`/`release_endpoint`
> control the distributable ZIP. An `*_endpoint` is required whenever its `*_destination` is not `"disk"`
> (for `disk` it is a local path). For `r2`, the endpoint is `"bucket/prefix"`.
>
> **`repo_public_url`** is the public URL the compiled client application polls for updates. It is required when `tuf_enabled=True` and `repo_destination` is not `"disk"`. This value is written into the generated `settings.py` so the end-user app knows where to fetch update metadata.

---

## 📝 Step 3 — Compile, then release

```python
compiler = EzCompiler(config)

# 1. Compile the project as usual.
compiler.compile_project()

# 2. Package the compiled output into a signed TUF repository.
#    bundle_dir is the compiled application directory (onedir output).
repository_path = compiler.release(bundle_dir=Path("dist/MyApp"))

print(f"Signed repository written to: {repository_path}")
```

`release()` calls `eztuf.repo.Repository.add_bundle()` + `publish_changes()` and returns the path to the local TUF repository (`tuf_repo_dir`).

---

## 📝 Step 4 — Build via the pipeline, then publish

The build pipeline runs the stages `version → compile → zip → installer → release`. When `tuf_enabled`
is set, `run_pipeline()` builds the signed TUF tree locally — it does **not**
transfer anything. Publication is a separate, explicit CLI step:

```python
compiler.run_pipeline(console=False)   # version → compile → zip → installer → release (local only)
```

```bash
ezcompiler publish update    # TUF tree — recap + confirmation
ezcompiler publish release   # installer + ZIP (recap + confirmation on GitHub)
```

The two commands perform **two independent transfers**, mirrored by the client's update URL:

| Artifact      | Destination                                | Landing path                  |
| :------------ | :----------------------------------------- | :---------------------------- |
| TUF tree      | `repo_destination` / `repo_endpoint`       | `<repo_endpoint>/update/`     |
| Installer ZIP | `release_destination` / `release_endpoint` | `<release_endpoint>/release/` |

`publish update` uploads only the public part of the local tree: `metadata/`,
`targets/` and `withdrawn.json`. Anything else under `tuf_repo_dir` — including
the default keystore `<tuf_repo_dir>/keystore/` when `tuf_keys_dir` is unset —
never leaves the machine.

For `disk`, files are copied one by one over the existing folder: nothing is
deleted, read-only files are overwritten, and `metadata/` is copied after the
archives it announces. This suits a folder synchronised by OneDrive or
SharePoint. Installers of earlier versions therefore stay in `release/`, as they
do on `server` and `r2`, unless `release_keep` is set (see below). To delete each destination folder before the copy, as
ezcompiler 5.3 and older did:

```toml
[tool.ezcompiler.upload]
disk_upload_mode = "replace"   # default: "merge"
```

To give first-time users a link that does not change, and to stop old
installers from piling up:

```toml
[tool.ezcompiler.upload]
release_latest_alias = true   # default: false
release_keep = 3              # default: 0, keep every version
```

- `release_latest_alias` also publishes `<project>-latest-setup.exe` and
  `<project>-latest.zip`. It applies to `disk`, `server` and `r2`.
- `release_keep` is the number of versions kept in `release/`, the one just
  published included. It applies to `disk` only. Older files named
  `<project>-<version>-setup.exe` or `<project>-<version>.zip` are deleted after
  the copy; nothing else in the folder is touched. A file in use is skipped with
  a warning and deleted by a later publication.

A disk `repo_endpoint`, `release_endpoint` or `--destination` can name
environment variables, as `%VAR%`, `$VAR` or `${VAR}`. They are replaced when
publishing, so each machine uses its own path to the synchronised folder:

```toml
[tool.ezcompiler.upload]
repo_endpoint = "%SHARED_ROOT%/Apps/my-app"
```

Publishing stops with an error when a variable is not set or is empty. Write
`%%` or `$$` for a literal `%` or `$`. The client needs its own setting: see
[Shared folder with a different path on each machine](#shared-folder-with-a-different-path-on-each-machine).

For `r2`, each tree is uploaded straight to its bucket prefix (no `/update/`
or `/release/` subdir). The `/update/` suffix is what the
generated client polls — keep `repo_public_url` pointing at the same root
(the client appends `/update` itself for `disk` and `server`).

`publish release` can also create a GitHub Release (`release_destination = "github"`);
see the [CLI reference](../cli/index.md#publish-release).

!!! warning "Deprecated"
    `compiler.upload()`, `ezcompiler upload` and
    `compiler.release(bundle_dir, publish=True)` are deprecated and will be removed
    in a future major version: use the `ezcompiler publish` commands. The calls still work but warn.

---

## 📝 Step 5 — Generate client updater files

Once the TUF repository is initialized and the config contains a valid `repo_public_url`, generate the client-side bootstrap files:

```python
from pathlib import Path
from ezcompiler import EzCompiler, CompilerConfig

config = CompilerConfig(
    version="2.0.0",
    project_name="MyApp",
    main_file="src/main.py",
    include_files={"files": [], "folders": []},
    output_folder=Path("dist"),
    tuf_enabled=True,
    tuf_repo_dir=Path("repo"),
    tuf_keys_dir=Path("keystore"),
    repo_public_url="https://updates.example.com/MyApp",
)

compiler = EzCompiler(config)
generated = compiler.generate_updater(output_dir=Path("src/updater"))
# Returns a list of generated paths: [update.py, settings.py, root.json]
for path in generated:
    print(f"Generated: {path}")
```

This produces three files in `output_dir` (defaults to the project root):

| File          | Description                                                    |
| :------------ | :------------------------------------------------------------- |
| `update.py`   | Client update logic — checks for and applies updates via eztuf |
| `settings.py` | Update settings, including `repo_public_url`                   |
| `root.json`   | Copy of the TUF root metadata, bundled with the app            |

By default (`patch_config=True`), `generate_updater()` adds the three generated files to `include_files` so they are bundled into the compiled app. Because it mutates the config, **call it before `run_pipeline()`**:

```python
if config.tuf_enabled:
    compiler.generate_updater()   # must precede run_pipeline()
compiler.run_pipeline()
```

Via CLI:

```bash
ezcompiler updater generate --output-dir src/updater
```

When upgrading to eztuf 1.x, regenerate the updater before rebuilding the app.
Merge any local changes to the generated scripts. The new client passes an explicit
confirmation callback and keeps the application open when installation is declined.

---

## 📝 Step 6 — Wire the updater into your app

Call `update.main()` at the very top of your app's entry point. It checks the
repository once, and if a newer version is available it downloads and applies it,
then exits so eztuf can swap the files and relaunch. It never blocks startup: a
failed check is reported and ignored.

The generated client requires a successful metadata refresh. If a download or
signature check fails during refresh, `get_latest_version()` and
`check_and_apply()` surface the failure instead of reporting "up to date".
For refresh errors wrapped by eztuf, they raise `update.UpdateCheckError`.
`update.main()` and `report_latest()` print `could not check for updates`
instead. Catch `UpdateCheckError` to show that state in your own UI:

```python
try:
    latest = update.get_latest_version()
except update.UpdateCheckError:
    show_status("Could not check for updates")  # not "up to date"
```

```python
# main.py
try:
    import update  # generated by generate_updater(), bundled at compile time

    update.main()
except ImportError:
    pass  # updater files absent in dev — app still runs
```

The generated client is bundler-agnostic (PyInstaller, cx_Freeze, Nuitka) and
resolves its own install directory from the running executable. The TUF
metadata/target cache, however, is kept separate from that install directory —
under `%LOCALAPPDATA%\<app>\tuf` on Windows (`XDG_CACHE_HOME` or `~/.cache`
otherwise) — since the install directory may not be writable without
elevation (see [per-user installs](windows-installer.md) if you also ship a
Windows installer).

On Windows, applying an update relaunches the app automatically once the
files are swapped, matching the existing macOS behavior.

!!! tip "Calling the updater from a GUI thread"
    `update.main()` and `check_and_apply()` assume the main thread: eztuf's
    installer ends the process with `sys.exit(0)` once the swap script is
    launched, which only terminates the calling thread if called from
    elsewhere (e.g. a pywebview worker thread). Call `update.apply_and_quit()`
    instead from a non-main thread — it wraps `check_and_apply()` and forces
    the whole process to exit via `os._exit(0)`.

!!! tip "Disk-served repositories work client-side"
    When `repo_destination="disk"`, the client reads updates over a `file://` URL
    via a built-in file fetcher — useful for offline, LAN, or test installs, with
    no HTTP server required. For a synchronised folder, see
    [Shared folder with a different path on each machine](#shared-folder-with-a-different-path-on-each-machine). HTTP(S) via `repo_public_url` remains the norm for
    production.

!!! warning "Rebuild after changing the destination"
    `UPDATE_URL`, or the variable it is resolved from, is baked into the
    compiled `settings.py`. Changing `repo_destination`/`repo_public_url` requires regenerating the client and
    recompiling — an already-shipped executable keeps its original URL.

---

## ⚙️ Variations

The steps above cover the regular release loop. The cases below apply only under the stated condition.

### Shared folder with a different path on each machine

By default, `UPDATE_URL` is computed on the build machine. When the update
folder is synchronised by OneDrive, SharePoint or a similar client, its path
differs for every user. Name the environment variable that holds its root:

```toml
[tool.ezcompiler.upload]
repo_endpoint = "%SHARED_ROOT%/Apps/my-app"

[tool.ezcompiler.release]
tuf_update_url_env = "SHARED_ROOT"     # name only, without % or $
tuf_update_url_path = "Apps/my-app"    # the rest of repo_endpoint
```

The generated `settings.py` then resolves `UPDATE_URL` when the app starts, to
`<SHARED_ROOT>/Apps/my-app/update`. The final `update` is added for you.

On a machine where the variable is not set, or does not hold an absolute path,
`UPDATE_URL` is empty and the repository is not contacted. `update.main()`
prints that it could not check for updates and lets the app start;
`get_latest_version()` and `check_and_apply()` raise `UpdateCheckError`.

These settings require `repo_destination = "disk"`. Generating the updater fails
when `repo_endpoint` names a variable and `tuf_update_url_env` is not set.

### Metadata expiration on irregularly-updated projects

TUF metadata carries an expiration date **per role**. Once a role has expired,
clients refuse to trust the repository **even if no new version was published**,
and updates stop until the metadata is signed again.

ezcompiler signs every role for **365 days**. eztuf's own defaults are much
shorter (`targets=7`, `snapshot=7`, `timestamp=1`): they suit a server that
re-signs the metadata continuously, not an application released every few weeks.

A release re-signs `targets`, `snapshot` and `timestamp`, but not `root`. When a
role has fewer than 30 days left after a release, ezcompiler warns and names the
command to run. `ezcompiler tuf status` shows the dates at any time. Change the
threshold with `tuf_expiration_warn_days`; `0` turns the release warning off for
roles that have not expired.

!!! note "Trees signed by ezcompiler 5.3 or older"
    The dates already signed do not change by themselves. The next release, or
    `ezcompiler tuf refresh`, applies the new lifetimes.

#### 1. Shorter lifetimes via config

A long lifetime has a cost: someone who can serve an old copy of the repository
can hide newer versions from a client until that copy expires. If you re-sign on
a schedule, shorten the online roles with `tuf_expiration_days`. Roles you leave
out keep 365 days. It is applied on `tuf init`, every release and `tuf refresh`:

```python
config = CompilerConfig(
    ...,
    tuf_enabled=True,
    tuf_expiration_days={"timestamp": 7, "snapshot": 7, "targets": 30},
    tuf_expiration_warn_days=3,
)
```

#### 2. Keep-alive re-sign

Re-sign the metadata to push the expiration forward
without cutting a new release — run this periodically (e.g. a scheduled job):

```bash
ezcompiler tuf refresh                          # targets/snapshot/timestamp
ezcompiler tuf refresh --role timestamp --days 60
```

```python
compiler.refresh_release_expiration(days=60)
```

Both require the signing keys (`tuf init`). After a refresh, re-run
`ezcompiler publish update` so the freshly-signed metadata reaches the clients.
Add `--allow-stale` if the version in the config has been bumped since the last
release: the command otherwise refuses a tree that does not hold it.

### Install through the GUI installer

eztuf 1.x ships a native installer for Windows x86_64. It confirms the update,
waits for the application to exit, copies the files with a rollback on error,
then restarts the application automatically after a 3-second countdown.
Closing the window before confirmation returns `False` and leaves the application running.
Compiled applications restart with their original arguments and working directory.
Running the generated script from source disables automatic restart.
Closing the window during the countdown skips the restart. Enable it in the
`release` section:

```toml
[tool.ezcompiler.release]
tuf_enabled = true
tuf_updater_gui = true
tuf_updater_gui_theme = "dark"      # "light", "dark" or "system" (default)
tuf_updater_gui_accent = "#1E90FF"  # #RRGGBB, default "#6C63FF"
tuf_updater_gui_layout = "centered"
tuf_updater_gui_buttons = "pill"
tuf_updater_gui_background = "contours"
tuf_updater_gui_icon = "assets/icon.png"
```

Every option after `tuf_updater_gui` is optional and only changes the look of
the window:

| Option                       | Values                                      | Effect                                                              |
| :--------------------------- | :------------------------------------------ | :------------------------------------------------------------------ |
| `tuf_updater_gui_theme`      | `system` (default), `light`, `dark`         | Colour theme. `system` follows the OS setting                       |
| `tuf_updater_gui_accent`     | `#RRGGBB`                                   | Colour of the progress, the main button and the background pattern  |
| `tuf_updater_gui_language`   | `system` (default), `en`, `fr`              | Language of the texts. `system` falls back to English               |
| `tuf_updater_gui_layout`     | `classic` (default)                         | Header, status, then one bar for the three steps                    |
|                              | `centered`                                  | Tall window, with the icon inside a progress ring                   |
|                              | `split`                                     | Icon and versions on a side panel, steps as a list                  |
|                              | `compact`                                   | Notification in the top right corner of the screen                  |
| `tuf_updater_gui_buttons`    | `rounded` (default), `pill`, `square`       | Shape of the buttons                                                |
| `tuf_updater_gui_background` | `plain` (default), `cubes`, `data`, `matrix`, `ripple`, `contours`, `circuit`, `orbits` | Pattern behind the texts |
| `tuf_updater_gui_icon`       | Path to a `.png` or `.ico` file             | Replaces the initial of the application, and the window icon        |

The patterns move while the update is running, and the window cannot read the
reduced motion setting of the system: keep `plain` if your users rely on it.
The [eztuf reference](https://neuraaak.github.io/eztuf/) describes each value.

The options are checked when the configuration loads, against the values eztuf
accepts, and written to the generated `settings.py` (`UPDATER_GUI`, `GUI_THEME`,
`GUI_ACCENT`, `GUI_LAYOUT`…). Regenerate the updater after changing them. The
compilers embed the icon and `eztuf-updater-gui.exe` where eztuf looks for it inside the
bundle; the build fails if the installed eztuf holds no such binary. Call
`update.main()` or `check_and_apply()` from the main thread: the GUI cannot
start from a worker thread, so `apply_and_quit()` keeps using the console
installer.

The automatic restart relaunches the compiled executable. When `update.py`
runs from a plain Python interpreter (not frozen), no restart command is
passed and the window ends with **Close** instead. If the copy fails and
every original file is restored, the window offers to reopen the previous
version.

### Withdraw a broken version

When the latest published version turns out to be broken, withdraw it from the signed tree, then ship a mandatory fix:

```bash
ezcompiler tuf remove-latest           # withdraw 1.2.3 from the local tree, re-sign
ezcompiler publish update              # republish the tree without 1.2.3
# set `version` to 1.2.4 in the config before building
ezcompiler compile --required          # build 1.2.4, mandatory
ezcompiler publish update              # clients on 1.2.3 move to 1.2.4
```

Bump `version` in the config first: a build that keeps 1.2.3 is refused, because a new release must be above every withdrawn version.

`ezcompiler tuf status` shows the versions, their flags, the role expirations and the withdrawn versions before and after.

Clients never downgrade: withdrawing stops the version from reaching clients that do not have it yet; clients that installed it leave it only through a higher version, which `--required` makes mandatory.

The first release after a withdrawal ships **without a patch**: eztuf would build it from the latest archive left in the tree (1.2.2), which clients on the withdrawn version do not have. Clients on 1.2.3 therefore download the full archive of 1.2.4; patches resume from the next release.

Only the latest version can be withdrawn. The archive and patch stay on the remote storage, unusable because no signed metadata references them.

`withdrawn.json` at the repository root records withdrawn versions; ezcompiler refuses to release a version that is not above them. It is published with the tree and ignored by clients. The rule also applies from the Python API (`EzCompiler.release(..., required=True)`, `run_pipeline(..., required=True)`).

### Error handling

| Exception                | Raised when                                  |
| ------------------------ | -------------------------------------------- |
| `ReleaseError`           | General release failure (wraps eztuf errors) |
| `SigningKeyError`        | `keys_dir` is missing or inaccessible        |
| `BundleBuildError`       | `bundle_dir` is missing or empty             |
| `ReleaserTypeError`      | Unknown releaser backend requested           |
| `UpdaterError`           | General updater generation failure           |
| `UpdaterConfigError`     | `repo_public_url` missing or config invalid  |
| `UpdaterGenerationError` | File generation or copy failure              |

```python
from ezcompiler import ReleaseError
from ezcompiler.shared.exceptions import SigningKeyError

try:
    compiler.release(bundle_dir=Path("dist/MyApp"))
except SigningKeyError:
    print("Initialize keys first — see Step 1.")
except ReleaseError as e:
    print(f"Release failed: {e}")
```

---

## ✅ Result

Your build produces a signed TUF tree that `ezcompiler publish update` transfers to `repo_public_url`, and your compiled application ships a client that polls that tree, downloads a newer version and applies it. `ezcompiler tuf status` lists the published versions, the role expirations and any withdrawn version.

---

## ➡️ Going further

The generated client covers the common check-download-apply loop. For advanced
scenarios — custom pre-release channels, patch (delta) updates, or bespoke
confirmation UI — see the [eztuf documentation](https://neuraaak.github.io/eztuf/)
and adapt the generated `update.py` to your needs.
