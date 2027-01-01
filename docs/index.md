---
hide:
  - navigation
  - toc
---

<div class="ez-hero" markdown>

![](assets/branding/logo.svg){ .ez-hero__logo }

# EzCompiler

From a Python script to a Windows release: compile, package, install, update.
{ .ez-hero__tagline }

[Get started](getting-started.md){ .md-button .md-button--primary }
[Build your configuration](examples/index.md#build-your-own-configuration){ .md-button }

<div class="ez-hero__flow" markdown>

1. [`main.py`](getting-started.md)
2. [`MyApp.exe`](guides/configuration.md)
3. [`MyApp-setup.exe`](guides/windows-installer.md)
4. [Signed updates](guides/secure-updates.md)

</div>

</div>

--8<-- "includes/compile-demo.md"

**EzCompiler** is a Python framework for compiling projects to executables, packaging them as ZIP archives, and distributing them — through a single typed API.

[![PyPI version](https://img.shields.io/pypi/v/ezcompiler?style=flat&logo=pypi&logoColor=white&cacheSeconds=900)](https://pypi.org/project/ezcompiler/)
[![Python versions](https://img.shields.io/badge/python-3.13%20%7C%203.14%20%7C%203.15-blue?style=flat&logo=python&logoColor=white&cacheSeconds=900)](https://pypi.org/project/ezcompiler/)
[![PyPI status](https://img.shields.io/pypi/status/ezcompiler?style=flat&logo=pypi&logoColor=white&cacheSeconds=900)](https://pypi.org/project/ezcompiler/)
[![License](https://img.shields.io/badge/license-MIT-green?style=flat&logo=github&logoColor=white&cacheSeconds=900)](https://github.com/neuraaak/ezcompiler/blob/main/LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/neuraaak/ezcompiler/01-ci.yml?style=flat&label=ci&logo=githubactions&logoColor=white&cacheSeconds=900)](https://github.com/neuraaak/ezcompiler/actions/workflows/01-ci.yml)
[![Docs](https://img.shields.io/badge/docs-GitHub%20Pages-blue?style=flat&logo=materialformkdocs&logoColor=white&cacheSeconds=900)](https://neuraaak.github.io/ezcompiler/)
[![uv](https://img.shields.io/badge/package%20manager-uv-DE5FE9?style=flat&logo=uv&logoColor=white&cacheSeconds=900)](https://github.com/astral-sh/uv)
[![linter](https://img.shields.io/badge/linter-ruff-D7FF64?style=flat&logo=ruff&logoColor=white&cacheSeconds=900)](https://github.com/astral-sh/ruff)
[![type checker](https://img.shields.io/badge/type%20checker-ty-261230?style=flat&logo=astral&logoColor=white&cacheSeconds=900)](https://github.com/astral-sh/ty)
[![tests](https://img.shields.io/badge/tests-pytest-0A9EDC?style=flat&logo=pytest&logoColor=white&cacheSeconds=900)](https://github.com/pytest-dev/pytest)

## 🚀 Quick start

=== "uv"

    ```bash
    uv add ezcompiler
    ```

=== "pip"

    ```bash
    pip install ezcompiler
    ```

```python
from ezcompiler import EzCompiler, CompilerConfig

config = CompilerConfig(
    version="1.0.0",
    project_name="MyApp",
    main_file="main.py",
    include_files={"files": [], "folders": []},
    output_folder="dist",
)

ezcompiler = EzCompiler(config)
ezcompiler.compile_project(compiler="PyInstaller")  # (1)!
ezcompiler.zip_compiled_project()
```

1. Supported backends: `"PyInstaller"`, `"Cx_Freeze"`, `"Nuitka"`.

Publication is a separate, deliberate step:

```bash
# Reads your ezcompiler.yaml / pyproject.toml
ezcompiler publish release --release-destination disk --destination ./releases
```

## ✨ Key features

- Multi-backend compilation: Cx_Freeze, PyInstaller, and Nuitka.
- ZIP packaging with configurable compression.
- Windows installer built with Inno Setup.
- Signed automatic updates (TUF) with a generated client.
- Publication to disk or a shared folder, HTTP servers, R2 or GitHub Releases with `ezcompiler publish`.
- Template-based generation for config, build, and version files.
- Complete Python 3.13+ type hints throughout the public API.

## 📚 Documentation

<div class="grid cards" markdown>

- :material-rocket-launch: **[Getting started](getting-started.md)**

    ---

    Tutorial for a working setup in a few minutes.

- :material-lightbulb-on: **[Concepts](concepts/index.md)**

    ---

    Design rationale behind the architecture and pipeline.

- :material-map: **[User guides](guides/index.md)**

    ---

    Task-focused configuration and operational recipes.

- :material-api: **[API reference](api/index.md)**

    ---

    Curated API map and auto-generated technical reference.

- :material-console: **[CLI reference](cli/index.md)**

    ---

    Command and option reference for the CLI.

- :material-code-braces: **[Examples](examples/index.md)**

    ---

    A configuration generator and copy-paste runnable scenarios.

- :material-graph: **[Architecture](concepts/architecture.md)**

    ---

    Import graph of the package, generated from code.

- :material-shield-check: **[Coverage](coverage.md)**

    ---

    Test coverage report of the package.

- :material-history: **[Changelog](changelog.md)**

    ---

    Released versions and their changes.

</div>

## 📋 Requirements

- Python >= 3.13
- PyYAML >= 6.0.2
- cx_Freeze, PyInstaller, or Nuitka (at least one backend)

## ⚖️ License

MIT. See [LICENSE](https://github.com/neuraaak/ezcompiler/blob/main/LICENSE).
