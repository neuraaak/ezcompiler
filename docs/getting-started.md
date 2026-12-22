# Getting started

Build a working EzCompiler setup and compile your first project in a few minutes.

## 🎬 What you will get

The same result as the steps below, with the command line: `init` writes the
configuration, `compile` builds the executable and its ZIP archive.

--8<-- "includes/compile-demo.md"

## 🔧 Prerequisites

- Python >= 3.13
- One compilation backend: `cx-freeze`, `pyinstaller`, or `nuitka`
- PyYAML >= 6.0.2

## 📝 Steps

### 1. Install EzCompiler

=== "uv"

    ```bash
    uv add ezcompiler
    ```

=== "pip"

    ```bash
    pip install ezcompiler
    ```

### 2. Install a compilation backend

=== "PyInstaller"

    ```bash
    pip install pyinstaller
    ```

=== "Cx_Freeze"

    ```bash
    pip install cx-freeze
    ```

=== "Nuitka"

    ```bash
    pip install nuitka
    ```

### 3. Create a configuration

```python
from ezcompiler import EzCompiler, CompilerConfig

config = CompilerConfig(
    version="1.0.0",
    project_name="MyApp",
    main_file="main.py",  # (1)!
    include_files={"files": [], "folders": []},
    output_folder="dist",
)
```

1. Path to the main Python entry point of your project.

### 4. Compile and package

```python
ezcompiler = EzCompiler(config)

ezcompiler.compile_project(compiler="PyInstaller")  # (1)!
ezcompiler.zip_compiled_project()                   # (2)!
```

1. Compiles the project to the `output_folder`.
2. Creates a ZIP archive of the compiled output.

??? tip "✅ Success check"
    After `compile_project()` you should see the compiled output in `dist/`.
    After `zip_compiled_project()` a `.zip` archive appears alongside it.

### 5. Publish

Publication is a deliberate step of the CLI, never of the Python API:

```bash
# Publication is a separate CLI step: it reads your ezcompiler.yaml / pyproject.toml
ezcompiler publish release --release-destination disk --destination ./releases
```

The command copies the archive to `./releases/release/`. To publish a GitHub
Release instead, see [`publish release`](cli/index.md#publish-release).

## ✅ What you built

You now have a compiled, archived, and published Python project.
EzCompiler compiled and packaged it through a typed API, then published it through the CLI.

## ➡️ Next steps

- [How to configure a compiler](guides/configuration.md)
- [How to contribute changes locally](guides/development.md)
- [API reference](api/index.md)
- [CLI reference](cli/index.md)
- [Build your own configuration](examples/index.md#build-your-own-configuration)
