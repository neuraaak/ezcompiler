# CLI reference

Command-line interface for **EzCompiler** — project initialization, file generation, and build automation.

Since 4.2.0, the CLI uses Typer with ezplog 2.4.0. Command names, option
aliases, and publication confirmations are preserved; help and error formatting
follow Typer. Tests invoking the CLI should use `typer.testing.CliRunner`.

## 💻 Usage

```bash
ezcompiler [OPTIONS] COMMAND [ARGS]...
```

Running `ezcompiler` without arguments displays the help, just like `ezcompiler -h`.

## ⚙️ Global options

| Option      | Short | Description               |
| :---------- | :---- | :------------------------ |
| `--version` | `-v`  | Show the version and exit |
| `--help`    | `-h`  | Show help and exit        |

## 📋 Commands

| Command             | Description                                                                   |
| :------------------ | :---------------------------------------------------------------------------- |
| `init`              | Create a configuration file in the given format (`yaml`, `json`, `pyproject`) |
| `compile`           | Compile the project (version → compile → zip)                                 |
| `targets`           | List the build targets as resolved from the configuration                     |
| `docs`              | Open documentation for the installed package version                          |
| `generate config`   | Generate a configuration file                                                 |
| `generate build`    | Generate a `build.py` script from a configuration file                        |
| `generate iss`      | Generate an editable Inno Setup script from the configuration                 |
| `generate template` | Generate a template file with optional mockup data                            |
| `auth login`        | Authenticate against a provider (OAuth Device Flow or PAT/token)              |
| `auth status`       | Show active credentials and resolution source (`env` or `keyring`)            |
| `auth list`         | List all accounts stored in the system keyring                                |
| `auth switch`       | Switch the default account for a provider/host                                |
| `auth refresh`      | Refresh an OAuth token stored in the keyring                                  |
| `auth logout`       | Remove stored credentials from the keyring                                    |
| `auth test`         | Verify credentials against the remote API                                     |
| `publish update`    | Publish the signed TUF update tree (asks for confirmation)                    |
| `publish release`   | Publish the installer and ZIP (GitHub, GitLab, Bitbucket, R2, server, disk)   |
| `tuf init`          | Initialize TUF signing keys and repository skeleton                           |
| `tuf refresh`       | Re-sign TUF metadata to extend expiration without a new release               |
| `tuf status`        | Show the local TUF tree: versions, flags, expirations, withdrawn versions     |
| `tuf remove-latest` | Withdraw the latest version from the local tree                               |
| `updater generate`  | Generate client updater files (`update.py`, `settings.py`, `root.json`)       |

---

### `docs`

`ezcompiler docs` opens `https://neuraaak.github.io/ezcompiler/<version>/`,
using the installed package version. If no browser is available, it prints the
same URL. The matching docs must already be published; there is no fallback to
`latest` or `unreleased`.

### `init`

Initialize a new EzCompiler project with a `FORMAT_TYPE` configuration file.

```bash
ezcompiler init [OPTIONS] {yaml|json|pyproject}
```

`FORMAT_TYPE` is a mandatory argument and must be one of `yaml`, `json` or
`pyproject`. It is the only positional argument, and `-o/--output` is the only
option.

| Argument / option | Required | Default           | Description                                          |
| :---------------- | :------- | :---------------- | :--------------------------------------------------- |
| `FORMAT_TYPE`     | Yes      | —                 | Configuration format: `yaml`, `json` or `pyproject`  |
| `-o`, `--output`  | No       | current directory | Output **directory** for the generated configuration |

```bash
ezcompiler init yaml
ezcompiler init json -o ./configs
ezcompiler init pyproject -o ../my-project
```

---

### `compile`

Compile the project. Auto-discovers configuration from `pyproject.toml`, `ezcompiler.yaml`, or `ezcompiler.json`; CLI options override config file values.

```bash
ezcompiler compile --compiler PyInstaller --no-console
```

| Option                       | Required | Default | Description                                                                                                          |
| :--------------------------- | :------- | :------ | :------------------------------------------------------------------------------------------------------------------- |
| `--config`                   | No       | —       | Config file path (YAML, JSON)                                                                                        |
| `--pyproject`                | No       | —       | Explicit `pyproject.toml` path                                                                                       |
| `--compiler`                 | No       | —       | Compiler to use: `Cx_Freeze`, `PyInstaller`, `Nuitka` (overrides config)                                             |
| `--console` / `--no-console` | No       | —       | Show console window (overrides config)                                                                               |
| `--output-folder`            | No       | —       | Output folder (overrides config)                                                                                     |
| `--debug`                    | No       | `False` | Enable debug mode                                                                                                    |
| `--no-zip`                   | No       | `False` | Skip ZIP archive creation                                                                                            |
| `--skip-installer`           | No       | `False` | Skip the Inno Setup installer stage even if the installer is enabled                                                 |
| `--skip-release`             | No       | `False` | Skip the TUF release stage even if `tuf_enabled=True`                                                                |
| `--skip-build`               | No       | `False` | Skip version + compile; resume from the existing build in `output_folder`                                            |
| `--required`                 | No       | `False` | Mark this version as mandatory for TUF clients. Requires the TUF release stage (`tuf_enabled`, no `--skip-release`). |
| `--target`, `-t`             | No       | all     | Build only this target (repeatable). A partial selection skips the zip, installer and release stages.               |

!!! note "Pipeline stages"
    `compile` runs `version → compile → zip`, plus the installer and TUF release stages when enabled in the config (same behaviour as the Python API's `run_pipeline()`). Publication is a separate step: run `ezcompiler publish update` and `ezcompiler publish release` afterwards.

!!! tip "Resuming after a build"
    If the project was already compiled, `ezcompiler compile --skip-build` reuses the existing `output_folder` and only runs the remaining stages (zip, installer and TUF release when enabled). It fails if `output_folder` is missing or empty.

!!! note "Several executables"
    A project declaring targets builds every executable into one bundle (see [How to build several executables](../guides/multiple-executables.md)). With targets, `--console/--no-console` needs a single `--target`, and `--skip-build` cannot be combined with `--target`.

---

### `targets`

List the build targets as resolved from the configuration: name, executable, console mode and entry point, the primary target marked with `*`. Read-only.

```bash
ezcompiler targets
ezcompiler targets --config ezcompiler.yaml
```

| Option        | Required | Default | Description                    |
| :------------ | :------- | :------ | :----------------------------- |
| `--config`    | No       | —       | Config file path (YAML, JSON)  |
| `--pyproject` | No       | —       | Explicit `pyproject.toml` path |

---

### `generate config`

Create a configuration file.

```bash
ezcompiler generate config -n myproject
ezcompiler generate config --from-pyproject pyproject.toml --format json
ezcompiler generate config --from-pyproject pyproject.toml -I
ezcompiler generate config -n myapp -t gui=src/gui.py -t cli=src/cli.py
```

Sources are merged with the following priority (highest first): CLI options >
`pyproject.toml` > interactive prompts > defaults. No option is required.

| Option                  | Short   | Default | Description                                                 |
| :---------------------- | :------ | :------ | :---------------------------------------------------------- |
| `--from-pyproject`      | `-fp`   | —       | Extract base values from a `pyproject.toml` file            |
| `--interactive`         | `-I`    | off     | Prompt interactively for missing values                     |
| `--format`              | `-fmt`  | `yaml`  | Output format: `yaml`, `json`, `pyproject`                  |
| `--version`             | `-v`    | —       | Project version                                             |
| `--project-name`        | `-n`    | —       | Project name                                                |
| `--project-description` | `-d`    | —       | Project description                                         |
| `--company-name`        | `-c`    | —       | Company name                                                |
| `--author`              | `-a`    | —       | Project author                                              |
| `--main-file`           | `-m`    | —       | Main file                                                   |
| `--icon`                | `-i`    | —       | Path to icon file                                           |
| `--version-file`        | `-vf`   | —       | Version file name                                           |
| `--output-folder`       | `-o`    | —       | Output folder for compilation                               |
| `--include-files`       | `-f`    | —       | Files to include (repeatable)                               |
| `--include-folders`     | `-fd`   | —       | Folders to include (repeatable)                             |
| `--packages`            | `-p`    | —       | Packages to include (repeatable)                            |
| `--includes`            | `-inc`  | —       | Modules to include (repeatable)                             |
| `--excludes`            | `-exc`  | —       | Modules to exclude (repeatable)                             |
| `--console`             | `-con`  | `True`  | Show console window                                         |
| `--compiler`            | `-comp` | —       | Compiler: `Cx_Freeze`, `PyInstaller`, `Nuitka`              |
| `--tuf-enabled`         | `-te`   | `False` | Enable TUF secure release                                   |
| `--installer-enabled`   | `-ie`   | `False` | Enable the Inno Setup installer build stage                 |
| `--repo-destination`    | `-rd`   | —       | TUF repo upload backend: `disk`, `server`, `r2`             |
| `--release-destination` | `-rld`  | —       | Zip/installer destination: `disk`, `server`, `r2`, `github`, `gitlab`, `bitbucket` |
| `--repo-endpoint`       | `-re`   | —       | Upload endpoint for the TUF repo (path, URL, bucket/prefix) |
| `--release-endpoint`    | `-rle`  | —       | Upload endpoint for the release zip (path or URL)           |
| `--repo-public-url`     | `-rpu`  | —       | Public base URL for the TUF repo (required for `r2`/TUF)    |
| `--optimize`            | `-opt`  | `True`  | Optimize compilation                                        |
| `--strip`               | `-s`    | `False` | Strip symbols                                               |
| `--debug`               | `-dbg`  | `False` | Debug mode                                                  |
| `--target`              | `-t`    | —       | Declare a target, `NAME` or `NAME=MAIN_FILE` (repeatable; the first is primary; default main file `NAME.py`). Replaces the root `main_file` |
| `--output`              | `-out`  | `.`     | Output **directory** for generated files                    |

---

### `generate iss`

Generate an editable Inno Setup script from the project configuration.

Auto-discovers `pyproject.toml`, `ezcompiler.yaml`, or `ezcompiler.json`. The
generated script is standalone and committable: the five volatile build values
arrive at compile time through ISCC `/D` defines, so nothing release-specific is
baked in. Once `installer.iss_path` points at a script, generation options are
ignored and the file itself is the source of truth.

```bash
ezcompiler generate iss
ezcompiler generate iss --output installer/MyApp.iss --force
```

| Option     | Required | Default                        | Description                  |
| :--------- | :------- | :----------------------------- | :--------------------------- |
| `--output` | No       | `installer/<project_name>.iss` | Script path                  |
| `--force`  | No       | `False`                        | Overwrite an existing script |

!!! warning "Relative `icon` and `license_file`"

    ISCC resolves both against the `.iss` file's own directory, not the current
    working directory. Generation warns when either is relative.

---

### `generate build`

Generate a `build.py` script from a configuration file.

The script drives the full pipeline — version file, compilation, ZIP,
installer, release — and is meant to be committed and run directly. It
initializes `Ezpl` itself, since EzCompiler produces no output until the host
application does. The installer stage runs when `installer.enabled` is true in
the configuration; nothing in the script needs to change to turn it on.

```bash
ezcompiler generate build --config ezcompiler.yaml
ezcompiler generate build --from-pyproject pyproject.toml --output scripts
```

Sources are merged with the following priority (highest first): CLI options >
config file > `pyproject.toml` > interactive prompts > defaults. No option is
required.

| Option                  | Short  | Default | Description                                      |
| :---------------------- | :----- | :------ | :----------------------------------------------- |
| `--config`              | `-c`   | —       | Configuration file (YAML or JSON)                |
| `--from-pyproject`      | `-fp`  | —       | Extract base values from a `pyproject.toml` file |
| `--interactive`         | `-I`   | off     | Prompt interactively for missing values          |
| `--version`             | `-v`   | —       | Project version                                  |
| `--project-name`        | `-n`   | —       | Project name                                     |
| `--project-description` | `-d`   | —       | Project description                              |
| `--company-name`        | `-cn`  | —       | Company name                                     |
| `--author`              | `-a`   | —       | Project author                                   |
| `--main-file`           | `-m`   | —       | Main file                                        |
| `--icon`                | `-i`   | —       | Path to icon file                                |
| `--version-file`        | `-vf`  | —       | Version file name                                |
| `--output-folder`       | `-o`   | —       | Output folder for compilation                    |
| `--include-files`       | `-f`   | —       | Files to include (repeatable)                    |
| `--include-folders`     | `-fd`  | —       | Folders to include (repeatable)                  |
| `--packages`            | `-p`   | —       | Packages to include (repeatable)                 |
| `--includes`            | `-inc` | —       | Modules to include (repeatable)                  |
| `--excludes`            | `-exc` | —       | Modules to exclude (repeatable)                  |
| `--output`              | `-out` | `.`     | Output **directory**; the file is `build.py`     |

---

### `generate template`

Generate a raw template file, with either placeholders or mockup values.

```bash
ezcompiler generate template --type config --mockup
ezcompiler generate template --type version --output dist
```

| Option       | Short | Required | Default                      | Description                                                                   |
| :----------- | :---- | :------- | :--------------------------- | :---------------------------------------------------------------------------- |
| `--type`     | `-t`  | Yes      | —                            | Template type: `config`, `build` or `version`                                 |
| `--format`   | `-f`  | No       | derived from type            | Template format (`yaml`/`json` for config, `py` for build, `txt` for version) |
| `--output`   | `-o`  | No       | `.`                          | Output **directory**                                                          |
| `--filename` | `-N`  | No       | derived from type and format | Filename to write                                                             |
| `--mockup`   | `-m`  | No       | off                          | Generate mockup values instead of placeholders                                |

---

### `auth`

Manage local credentials stored in the system keyring (with Windows DPAPI protection) and inspect active environment credentials. See [Authentication and security](../guides/authentication.md) for the full guide.

```bash
ezcompiler auth login github --oauth --client-id <CLIENT_ID>
ezcompiler auth login gitlab --hostname gitlab.company.com --token-stdin
ezcompiler auth login bitbucket --email dev@example.com
ezcompiler auth status
ezcompiler auth list
ezcompiler auth switch github --account work-user
ezcompiler auth refresh github
ezcompiler auth test github
ezcompiler auth logout github --account work-user
```

| Subcommand     | Description                                                                        |
| :------------- | :--------------------------------------------------------------------------------- |
| `auth login`   | Store credentials in the OS keyring (`--oauth`, `--token-stdin`, `--hostname`, `--account`, `--client-id`, `--email`, `--access-token`) |
| `auth status`  | Display active credentials and resolution source (`env` or `keyring`)              |
| `auth list`    | List all accounts stored in the system keyring                                     |
| `auth switch`  | Change the default account for a provider/host                                     |
| `auth refresh` | Refresh an OAuth token stored in the keyring                                       |
| `auth test`    | Validate credentials against the provider's remote API                             |
| `auth logout`  | Remove stored credentials from the keyring                                         |

---

### `publish update`

Publish the signed TUF update tree to `<repo_endpoint>/update/`. For `disk`, [environment variables in the path](../guides/secure-updates.md) are expanded. Before transferring anything, the command prints a recap — backend, destination, the version that becomes current, file count — and asks for confirmation. The version is read from the signed tree (`metadata/targets.json`), not from the config.

This is the less reversible of the two publications: TUF metadata versions are monotonic and installed clients update on their own. A published tree cannot be rolled back, only superseded by a higher version. After `ezcompiler tuf remove-latest`, the recap explains that the config version was withdrawn and that clients already running it stay on it until a higher version; the command can then publish a tree emptied of versions.

```bash
ezcompiler publish update
ezcompiler publish update --repo-destination r2 --yes
ezcompiler publish update --allow-stale   # re-publish an earlier release
```

| Option               | Required | Default | Description                                                         |
| :------------------- | :------- | :------ | :------------------------------------------------------------------ |
| `--config`           | No       | —       | Config file path (YAML, JSON)                                       |
| `--pyproject`        | No       | —       | Explicit `pyproject.toml` path                                      |
| `--repo-destination` | No       | —       | Backend for the TUF tree: `disk`, `server`, `r2` (overrides config) |
| `--destination`      | No       | —       | Destination override                                                |
| `--yes`, `-y`        | No       | off     | Skip the confirmation prompt                                        |
| `--allow-stale`      | No       | off     | Publish even if the tree does not hold the config version           |

The command fails before the recap, with or without `--yes`, in two cases:

- No signed tree exists in the TUF repository directory: run the build pipeline first.
- The version of the config is not signed in the tree, for example after a build with `--skip-release`: clients would see no update. Run the release step, or pass `--allow-stale` to publish the tree as it is. A version withdrawn with `tuf remove-latest` is accepted.

---

### `publish release`

Publish the installer `setup.exe` (when `installer.enabled`, together with its `.sha256` sidecar on platform backends) and the ZIP archive. The path depends on `release_destination`:

- **`github`** — creates a draft GitHub Release via the HTTPS REST API, streams each asset, and publishes the release atomically (no `gh` CLI required). `release_endpoint` is `owner/repo` (or inferred from the git remote when empty). Supports `--resume` to recover an interrupted upload.
- **`gitlab`** — uploads assets to the GitLab Generic Package Registry and creates a GitLab Release linking to them. Supports multi-segment paths (`group/subgroup/project`) and self-hosted instances via `release_host`, `GITLAB_URL`, or `--hostname` / `-H` (precedence: `--hostname > GITLAB_URL > release_host > gitlab.com`).
- **`bitbucket`** — uploads assets to Bitbucket Repository Downloads (enforcing the 1 GB per-file limit) and publishes `release-<tag>.json` and monotonic `latest.json` manifests. Supports `--resume`.
- **`disk`, `server`, `r2`** — copies the release directory to `<release_endpoint>/release/`; for `disk`, environment variables in the path are expanded, an empty `release_endpoint` means `release/` in the working directory, and files already in the folder are kept unless `disk_upload_mode` is `replace` (`release_latest_alias` adds copies under fixed names and `release_keep` deletes older versions, see the [secure updates guide](../guides/secure-updates.md)), without a recap or confirmation prompt.

On platform backends (`github`, `gitlab`, `bitbucket`), every check (credentials, remote tag existence, optional `--expected-commit`, existing release conflict, staged artifacts, SHA-256 pre-hash, notes file) runs before the recap. Missing remote tags are **refused by default**; pass `--create-tag` to create the tag (with an explicit warning and confirmation). Asset SHA-256 digests are re-verified immediately before upload (anti-TOCTOU).

See [Authentication and security](../guides/authentication.md) for credential resolution (`env > keyring`) and environment variables.

```bash
ezcompiler publish release
ezcompiler publish release --yes --notes-file CHANGELOG.md
ezcompiler publish release --release-destination gitlab --hostname gitlab.company.com
ezcompiler publish release --create-tag --expected-commit abc1234
```

| Option                             | Required | Default                  | Description                                                                   |
| :--------------------------------- | :------- | :----------------------- | :---------------------------------------------------------------------------- |
| `--config`                         | No       | —                        | Config file path (YAML, JSON)                                                 |
| `--pyproject`                      | No       | —                        | Explicit `pyproject.toml` path                                                |
| `--release-destination`            | No       | —                        | `disk`, `server`, `r2`, `github`, `gitlab`, `bitbucket` (overrides config)    |
| `--destination`                    | No       | —                        | Destination override (file backends)                                          |
| `--hostname`, `-H`                 | No       | from config / env        | Platform hostname override (e.g. self-hosted GitLab)                          |
| `--account`                        | No       | default account          | Stored keyring account name to use                                            |
| `--no-keyring`                     | No       | off                      | Do not fall back to the OS keyring (environment variables only)               |
| `--tag`                            | No       | `v<version>`             | Release tag                                                                   |
| `--title`                          | No       | `<project> v<version>`   | Release title                                                                 |
| `--notes`                          | No       | generated                | Literal release body (exclusive with `--notes-file`)                          |
| `--notes-file`                     | No       | —                        | File holding the release body (exclusive with `--notes`)                      |
| `--prerelease` / `--no-prerelease` | No       | derived from the version | Force the pre-release flag (`1.2.0rc1` is a pre-release)                      |
| `--draft`                          | No       | off                      | Create the release unpublished (GitHub)                                       |
| `--create-tag`                     | No       | off                      | Create the remote tag if missing (displays a warning and asks confirmation)   |
| `--expected-commit`                | No       | —                        | Verify the remote tag points to this commit SHA                               |
| `--resume`                         | No       | off                      | Resume an interrupted draft/partial upload                                    |
| `--yes`, `-y`                      | No       | off                      | Skip the confirmation prompt                                                  |

---

### `tuf init`

Initialize TUF signing keys and the repository skeleton. Run once per project, before the first `ezcompiler compile` with `tuf_enabled = true`. Safe to re-run: skips silently when keys already exist.

```bash
ezcompiler tuf init
```

| Option              | Required | Default | Description                                             |
| :------------------ | :------- | :------ | :------------------------------------------------------ |
| `--config`, `-c`    | No       | —       | Config file path (YAML, JSON; auto-detected if omitted) |
| `--pyproject`, `-p` | No       | —       | Explicit `pyproject.toml` path                          |

---

### `tuf refresh`

Re-sign the short-lived TUF roles to extend their expiration without publishing a new version.

```bash
ezcompiler tuf refresh --role timestamp --days 60
```

| Option              | Required | Default                              | Description                                             |
| :------------------ | :------- | :----------------------------------- | :------------------------------------------------------ |
| `--config`, `-c`    | No       | —                                    | Config file path (YAML, JSON; auto-detected if omitted) |
| `--pyproject`, `-p` | No       | —                                    | Explicit `pyproject.toml` path                          |
| `--role`            | No       | `targets`, `snapshot`, `timestamp`   | TUF role to refresh (repeatable)                        |
| `--days`            | No       | config `tuf_expiration_days`, or 365 | Expiration in days from now                             |

---

### `tuf status`

Show the local TUF tree (`tuf_repo_dir`) without touching eztuf or the signing keys: signed versions from the most recent to the oldest (with the `obligatoire` and `patch` flags), the expiration of each role, and the versions withdrawn by `tuf remove-latest`. A role with fewer than `tuf_expiration_warn_days` days left (30 by default) is flagged with a warning that names the command to run (`ezcompiler tuf refresh`, or `ezcompiler tuf refresh --role root` for root); an expired role is reported as an error. Read-only.

Exits with code 1 when the tree is not initialized (`metadata/root.json` missing) or unreadable.

```bash
ezcompiler tuf status
```

| Option              | Required | Default | Description                    |
| :------------------ | :------- | :------ | :----------------------------- |
| `--config`, `-c`    | No       | —       | Config file path (YAML, JSON)  |
| `--pyproject`, `-p` | No       | —       | Explicit `pyproject.toml` path |

---

### `tuf remove-latest`

Withdraw the latest version from the local TUF tree and re-sign it. Before changing anything, the command prints a recap — the version withdrawn, the local files removed (archive and patch), the version that becomes the latest — and asks for confirmation. Removing the only version is allowed, with a warning: the republished tree then offers no version at all.

Only the latest version can be withdrawn. The version is recorded in `withdrawn.json` at the root of the TUF repository directory, and a new release must be higher than every withdrawn version. The command then points to the next steps: `ezcompiler compile --required` with a higher version, then `ezcompiler publish update`. It needs the signing keys; it fails when there is nothing to withdraw.

```bash
ezcompiler tuf remove-latest
ezcompiler tuf remove-latest --yes
```

| Option              | Required | Default | Description                    |
| :------------------ | :------- | :------ | :----------------------------- |
| `--config`, `-c`    | No       | —       | Config file path (YAML, JSON)  |
| `--pyproject`, `-p` | No       | —       | Explicit `pyproject.toml` path |
| `--yes`, `-y`       | No       | off     | Skip the confirmation prompt   |

---

### `tuf migrate-keys`

Convert a keystore written by ezcompiler 4.x (tufup format) to the eztuf format, once, when upgrading to ezcompiler 5. Key IDs are kept, so the published root metadata still verifies and installed applications keep receiving updates. The original files are left untouched and existing files in the target are never overwritten; encrypted keys ask for their password. Point `tuf_keys_dir` at the new directory afterwards.

```bash
ezcompiler tuf migrate-keys .tuf_keys .tuf_keys_v5
```

| Argument     | Required | Description                                 |
| :----------- | :------- | :------------------------------------------ |
| `SOURCE_DIR` | Yes      | Keystore written by ezcompiler 4.x (tufup)  |
| `TARGET_DIR` | Yes      | New keystore, outside `SOURCE_DIR`          |

Run it from the project directory: the `.tufup-repo-config` file found there is converted too, as `tuf migrate-config` does.

---

### `tuf migrate-config`

Convert the `.tufup-repo-config` file of the current directory to the eztuf format: the settings only tufup knew (`binary_diff`) are removed and `keys_dir` points at the converted keystore. The result is validated before it is written, and the original is kept as `.tufup-repo-config.bak`. `tuf migrate-keys` already does this; use this command when the keys were converted by ezcompiler 5.3 or older.

```bash
ezcompiler tuf migrate-config .tuf_keys_v5
```

| Argument   | Required | Description                          |
| :--------- | :------- | :----------------------------------- |
| `KEYS_DIR` | Yes      | Keystore converted by `migrate-keys` |

---

### `updater generate`

Generate the client updater files (`update.py`, `settings.py`) and copy `root.json` from the local TUF repository into the output directory.

```bash
ezcompiler updater generate
```

| Option         | Required | Default | Description                                       |
| :------------- | :------- | :------ | :------------------------------------------------ |
| `--config`     | No       | —       | Path to configuration file                        |
| `--output-dir` | No       | —       | Output directory for generated files              |
| `--no-patch`   | No       | —       | Do not add the generated files to `include_files` |

---

## 🧪 Examples

```bash
# Show version
ezcompiler --version

# Initialize a project with a YAML configuration
ezcompiler init yaml

# Generate a YAML configuration
ezcompiler generate config -n "MyApp" -m "main.py" -v "2.0.0"

# Generate build.py
ezcompiler generate build --config ezcompiler.yaml

# Generate a version information file
ezcompiler generate template --type version

# Generate config template with sample data
ezcompiler generate template --type config --mockup

# Compile the project
ezcompiler compile --compiler PyInstaller

# Initialize TUF signing keys (one-time)
ezcompiler tuf init

# Publish the TUF update tree, then the release
ezcompiler publish update
ezcompiler publish release --notes-file CHANGELOG.md
```
