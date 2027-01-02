# How to configure a compiler

Select and configure a compilation backend for an EzCompiler project.

When no compiler is supplied explicitly or in the configuration, selection uses
a numbered terminal prompt: `1` for Cx_Freeze, `2` for PyInstaller, or `3` for
Nuitka. Press Enter to accept Cx_Freeze, or Ctrl+C to cancel. Invalid entries are
requested again. In unattended scripts, supply a compiler explicitly to avoid
prompting; an exhausted input stream raises `CompilationError`.

!!! tip "Write the configuration with a form"
    The [configuration generator](../examples/index.md#build-your-own-configuration)
    writes `ezcompiler.yaml`, the `pyproject.toml` section or the Python code for
    the options you pick.

## 🔧 Prerequisites

- EzCompiler installed (`uv add ezcompiler` or `pip install ezcompiler`)
- Target backend installed: `cx-freeze`, `pyinstaller`, or `nuitka`
- A `main.py` (or equivalent) entry point for your project

## 📝 Steps

1. Create a `CompilerConfig` with the required fields.

    ```python
    from ezcompiler import EzCompiler, CompilerConfig

    config = CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file="main.py",
        include_files={"files": [], "folders": []},
        output_folder="dist",
        compiler="PyInstaller",
    )
    ```

2. Pass the config to `EzCompiler` and compile.

    ```python
    ezcompiler = EzCompiler(config)
    ezcompiler.compile_project()
    ```

3. Add compiler-specific options when needed.

    ```python
    config = CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file="main.py",
        include_files={"files": ["icon.ico"], "folders": ["assets"]},
        output_folder="dist",
        compiler="PyInstaller",
        packages=["requests", "pandas"],
        excludes=["debugpy", "pytest"],
        compiler_options={"onefile": True, "windowed": False},
    )
    ```

    ??? note "Why pass packages and excludes?"
        Compilation backends do not auto-discover every transitive dependency.
        Listing `packages` ensures they are bundled; `excludes` reduces binary size
        by stripping development-only tools.

4. Load configuration from a YAML or JSON file instead of inline code.

    === "YAML"

        ```yaml
        # ezcompiler.yaml
        version: "1.0.0"
        project_name: "MyApp"
        main_file: "main.py"
        output_folder: "dist"
        compiler: "PyInstaller"
        packages:
          - "requests"
        excludes:
          - "debugpy"
        include_files:
          files: ["config.yaml"]
          folders: ["assets"]
        # Compiler-specific options: only the section matching 'compiler' is used.
        pyinstaller:
          onefile: true
        ```

    === "Python"

        ```python
        import yaml
        from ezcompiler import EzCompiler, CompilerConfig

        with open("ezcompiler.yaml") as f:
            config = CompilerConfig.from_dict(yaml.safe_load(f))

        EzCompiler(config).compile_project()
        ```

## ⚙️ Variations

Choose the backend that matches your distribution requirements.

=== "PyInstaller — single file"

    ```python
    config = CompilerConfig(
        ...,
        compiler="PyInstaller",
        compiler_options={"onefile": True, "windowed": False},
    )
    ```

    `packages` includes each package with its submodules, `includes` a single
    module. PyInstaller imports the packages during the build to list their
    submodules.

=== "Cx_Freeze — directory build"

    ```python
    config = CompilerConfig(
        ...,
        compiler="Cx_Freeze",
        compiler_options={
            "zip_include_packages": ["*"],
            "zip_exclude_packages": ["test"],
            "include_msvcr": True,
            "optimize": 2,
            "uac_admin": True,  # ask for administrator rights at startup
        },
    )
    ```

    `uac_admin`, `uac_uiaccess`, `manifest`, `copyright` and `trademarks` apply
    to the executable, the other options to the cx_Freeze `build_exe` command.

=== "Nuitka — native compilation"

    ```python
    config = CompilerConfig(
        ...,
        compiler="Nuitka",
        compiler_options={
            "onefile": True,
            "enable-plugin": ["tk-inter"],  # a list repeats the option
            "windows-console-mode": "attach",
        },
    )
    ```

    Any [Nuitka option](https://nuitka.net/user-documentation/user-manual.html)
    can be given without its leading dashes. On Windows, ezcompiler asks for the
    latest Visual Studio compiler. Set `"zig": True` to compile without Visual
    Studio, or `"msvc"` to choose a version.

    `packages` includes each package with its submodules, `includes` a single
    module. `optimize` and `strip` have no effect with Nuitka. The Windows
    properties of the executable only hold numbers: version `1.2.0-rc.1` is
    shown as `1.2.0`.

=== "Compiler timeout"

    Each compiler run has a deadline, one hour by default. When it expires,
    the compiler and every process it started are stopped and compilation
    fails with `CompilationError`. Set `compile_timeout` in seconds in the
    `compilation` section, or `0` to wait without limit.

    ```yaml
    # ezcompiler.yaml
    compilation:
      compile_timeout: 7200   # a large Nuitka build may need more than 1 h
    ```

    The compiler output is written to a log file in the system temp
    directory, not kept in memory. The file is deleted when compilation
    succeeds. On failure or timeout it is kept, and the error message gives
    its path with the last lines of output.

=== "Windows installer"

    The installer is a nested section, not a set of flat keys — the pre-4.0.0
    `installer_enabled` and friends are rejected with an error naming their
    replacement.

    ```yaml
    # ezcompiler.yaml — added alongside the keys above
    installer:
      enabled: true
      per_user: true
      output_dir: "dist/installer"
      # iss_path: "installer/MyApp.iss"   # adopt a script; generation options
      #                                     then become inert
    ```

    ```python
    from ezcompiler.shared import InstallerConfig

    config = CompilerConfig(
        ...,
        installer=InstallerConfig(enabled=True, per_user=True),
    )
    ```

    More options cover shortcuts, languages, signing, `PATH`, user data and
    extra script sections; see [Windows installer](windows-installer.md) for the full
    table and the 4.0.0 migration.

## 📋 Publication and update options

`upload` section:

| Key                    | Default   | Description                                                                                                             |
| :--------------------- | :-------- | :---------------------------------------------------------------------------------------------------------------------- |
| `repo_destination`     | `"disk"`  | Where the update tree is published: `disk`, `server` or `r2`                                                            |
| `repo_endpoint`        | `""`      | Path, URL or `bucket/prefix` for the update tree. Environment variables in a disk path are expanded when publishing     |
| `repo_public_url`      | `""`      | URL the app reads updates from. Required with `tuf_enabled` unless `repo_destination` is `disk`                         |
| `release_destination`  | `"disk"`  | Where the installer and the ZIP are published: `disk`, `server`, `r2`, `github`, `gitlab` or `bitbucket`                |
| `release_endpoint`     | `""`      | Path, URL, `bucket/prefix`, `owner/repo`, `group/subgroup/project` or `workspace/repo`. Same expansion as `repo_endpoint` |
| `release_host`         | `""`      | Self-hosted platform hostname (for example `gitlab.company.com`). Overridden by `GITLAB_URL` and `--hostname`           |
| `disk_upload_mode`     | `"merge"` | `merge` keeps what is already in a disk folder; `replace` deletes the folder first                                      |
| `release_latest_alias` | `false`   | Also publish `<project>-latest-setup.exe` and `<project>-latest.zip`. Not for `github`, `gitlab` or `bitbucket`         |
| `release_keep`         | `0`       | Versions kept in a disk release folder; `0` keeps them all                                                              |

`release` section:

| Key                        | Default                    | Description                                                                         |
| :------------------------- | :------------------------- | :---------------------------------------------------------------------------------- |
| `tuf_enabled`              | `false`                    | Build a signed update tree                                                          |
| `tuf_repo_dir`             | `<output_folder>/repo`     | Local update tree. Must be set to generate the updater                              |
| `tuf_keys_dir`             | `<tuf_repo_dir>/keystore`  | Signing keys. Never commit or publish them                                          |
| `tuf_expiration_days`      | 365 for every role         | Lifetime in days of the metadata, by role                                           |
| `tuf_expiration_warn_days` | `30`                       | Warn when a role has fewer days left; `0` only reports expired roles                |
| `tuf_update_url_env`       | `""`                       | Environment variable that holds the root of a shared update folder on each machine  |
| `tuf_update_url_path`      | `""`                       | Path from that root to the update folder, without the final `update`                |
| `tuf_updater_gui`          | `false`                    | Install updates through the graphical installer                                     |
| `tuf_updater_gui_theme`    | `"system"`                 | `light`, `dark` or `system`                                                         |
| `tuf_updater_gui_accent`   | `"#6C63FF"`                | Accent colour, as `#RRGGBB`                                                         |
| `tuf_updater_gui_language` | `"system"`                 | `en`, `fr` or `system`                                                              |
| `tuf_updater_gui_layout`   | `"classic"`                | `classic`, `centered`, `split` or `compact`                                         |
| `tuf_updater_gui_buttons`  | `"rounded"`                | `rounded`, `pill` or `square`                                                       |
| `tuf_updater_gui_background` | `"plain"`                | `plain`, `cubes`, `data`, `matrix`, `ripple`, `contours`, `circuit` or `orbits`     |
| `tuf_updater_gui_icon`     | `""`                       | PNG or ICO file shown instead of the application's initial                          |

[Secure updates](secure-updates.md) explains when to use them.

## ✅ Result

Your project compiles to the `output_folder` using the configured backend.
Explicit `packages`, `excludes`, and `compiler_options` give you full control
over binary size and distribution structure.
