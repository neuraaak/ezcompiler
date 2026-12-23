# How to build several executables from one project

Build a GUI and a command-line tool (or any number of executables) from the
same project, into one bundle with one zip, one installer and one eztuf update.

## 🔧 Prerequisites

- A working compiler configuration (see [Configuration](configuration.md)).
- One entry-point script per executable.

## 📝 Declare the targets

Keep the shared settings where they are, and add one table per executable under
`[tool.ezcompiler.targets.<name>]`. Target names are free: `gui` and `cli` below
are examples, `admin`, `worker` or `tray` work the same way, and there is no limit
on their number.

```toml
[project]
name = "MyApp"
version = "1.2.0"

[tool.ezcompiler]                 # shared by every target
output_folder = "dist/MyApp"
icon = "assets/app.ico"
packages = ["myapp"]

[tool.ezcompiler.include_files]   # required, as in any project
files = []
folders = []

[tool.ezcompiler.compilation]
compiler = "PyInstaller"
console = false

[tool.ezcompiler.pyinstaller]
hidden-import = ["myapp.plugins"]

[tool.ezcompiler.targets.gui]     # declared inline
main_file = "src/myapp/gui.py"
primary = true

[tool.ezcompiler.targets.cli]     # declared in its own file
file = "ezcompiler.cli.yaml"
```

```yaml
# ezcompiler.cli.yaml
main_file: src/myapp/cli.py
exe_name: myapp-cli
compilation:
  console: true
excludes: [PySide6]
```

With targets, `main_file` moves into each target: setting it at the root as well
is an error. The `-c` option and `ezcompiler.yaml` keep their usual role (an overlay
of the whole configuration) and may add or change targets too.

### What a target may set

| Key                                  | Default                                                        |
| :----------------------------------- | :------------------------------------------------------------- |
| `main_file`                          | Required                                                       |
| `exe_name`                           | `project_name` for the primary target, `<project_name>-<name>` otherwise |
| `primary`                            | `true` for a lone target; exactly one target must set it otherwise |
| `console` (or `compilation.console`) | The project's `console`                                        |
| `icon`                               | The project's `icon`                                           |
| `packages`, `includes`, `excludes`   | The project's lists; a list in the target **replaces** them    |
| `pyinstaller`, `cx_freeze`, `nuitka` | Merged key by key over the project's section of the same name  |

Every other key (`version`, `output_folder`, `include_files`, `compilation.compiler`,
`upload`, `release`, `installer`...) describes the bundle as a whole and is refused
inside a target.

`file` is read relative to the file that declares it. Keys written next to `file`
win over the file's content.

## ▶️ Build

```bash
ezcompiler targets               # check how the targets resolve
ezcompiler compile               # every target, then zip / installer / release once
ezcompiler compile --target cli  # one target only, while developing
```

`--target` (repeatable) builds part of the bundle only: the zip, installer and
release stages are then skipped, since publishing a bundle without one of its
executables would break existing installations. `--console/--no-console` applies to
a single selected target.

Output layout:

```text
dist/
├── MyApp/                  # the bundle
│   ├── MyApp.exe           # primary target
│   ├── myapp-cli.exe
│   └── _internal/          # shared libraries
├── MyApp.zip
└── installer/MyApp-1.2.0-setup.exe
```

Each target also gets its own Windows version resource
(`version_info.<name>.txt`), so every executable reports its own file name.

## ⚙️ How each compiler handles it

| Compiler    | Strategy                                                                                                                                                                                                 |
| :---------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| cx_Freeze   | One build with one `Executable` per target (shared libraries, one module analysis). When targets list different modules, the build takes the union of `packages`/`includes` and only the `excludes` every target shares. The `cx_freeze` section must be the same for all targets. |
| PyInstaller | Each target is built alone in `dist/.ezcompiler-staging/<name>/`, then the folders are merged into the bundle.                                                                                           |
| Nuitka      | Same as PyInstaller.                                                                                                                                                                                     |

The merge refuses two targets that put different content at the same path, and
names the file and both targets. Zip archives rebuilt with the same members (such
as PyInstaller's `base_library.zip`) count as identical. After a failure, the
staging folders are kept for inspection; after a success, they are removed.

The build step empties `output_folder` before compiling, so a file left by a
previous build cannot reach the zip, the installer or the release. Use a folder
dedicated to the bundle: only the TUF repository and its keys, the disk
publication folders, the installer output and the build's own input files are
kept there. `--skip-build` leaves the
folder untouched, and `--target` empties it too, so run a full build before
reusing it. A folder that also holds the project (the working directory or a
`main_file`) is never emptied; a warning is logged instead.

## 🔄 Installer and updates

- The installer's main executable is the primary target. Each other windowed
  target gets its own Start menu entry.
- When a target is a console application, the installer offers an unchecked
  "Add the command-line tools to PATH" task (unless `installer.add_to_path` already
  adds it unconditionally). The label follows `installer.languages`;
  `installer.path_task_description` replaces it.
- eztuf sees one application: one `app_name`, one archive holding every
  executable, so they are always updated together. The generated update module can
  be called from any executable (GUI, CLI or both): where to wire it is up to you.
  On Windows, an executable still running during an update keeps its file locked.

## ✅ Result

One `ezcompiler compile` produces every executable in one bundle, packaged,
installed and updated as a single product.
