# EzCompiler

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

<img src="https://raw.githubusercontent.com/neuraaak/ezcompiler/refs/heads/main/assets/branding/logo.svg" alt="EzCompiler Logo" width="128" height="128">

**EzCompiler** is a professional Python library for compiling projects into executable files with automatic version management, packaging, and distribution. It provides a unified interface for multiple compilers (Cx_Freeze, PyInstaller, Nuitka) with modular architecture and complete type hints.

## 📦 Installation

```bash
# With uv (recommended)
uv add ezcompiler

# With pip
pip install ezcompiler
```

Or from source:

```bash
git clone https://github.com/neuraaak/ezcompiler.git
cd ezcompiler

uv pip install -e .   # uv
pip install -e .      # pip
```

The unreleased `main` branch can also be installed directly:

```bash
uv pip install git+https://github.com/neuraaak/ezcompiler.git
pip install git+https://github.com/neuraaak/ezcompiler.git
```

## 🚀 Quick Start

```python
from ezcompiler import EzCompiler

# Initialize
compiler = EzCompiler()

# Configure project
compiler.init_project(
    version="1.0.0",
    project_name="MyApp",
    main_file="main.py",
    include_files={"files": [], "folders": []},
    output_folder="dist",
)

# Run the full build pipeline with DLP progress display
# (version, compile, zip, installer, TUF release — all local)
compiler.run_pipeline(console=True)
```

Publication is a separate, deliberate step:

```bash
# Reads your ezcompiler.yaml / pyproject.toml
ezcompiler publish release --release-destination disk --destination ./releases
```

## 🎯 Key Features

- **✅ Multi-Compiler Support**: Cx_Freeze, PyInstaller, and Nuitka with unified interface
- **✅ Automatic File Generation**: Version files, `build.py` scripts, and configuration from templates
- **✅ Template System**: Flexible file generation based on customizable templates
- **✅ Packaging**: Automatic ZIP archive creation for distribution
- **✅ Windows Installer**: `setup.exe` built with Inno Setup, with localised PATH and user data prompts
- **✅ Signed Updates**: TUF update repository and generated client, through eztuf
- **✅ Publication**: `ezcompiler publish` to local disk or a synchronised shared folder, HTTP/HTTPS servers, Cloudflare R2, GitHub Releases, GitLab Releases (cloud & self-hosted), and Bitbucket Downloads via native HTTPS REST APIs (no external CLI required), with recap and confirmation before irreversible steps
- **✅ Credential Management**: `ezcompiler auth` with OAuth 2.0 Device Flow, PAT/token storage in the OS keyring (with Windows DPAPI protection), and environment-variable precedence for CI
- **✅ Configuration Management**: Centralized configuration with automatic validation
- **✅ Structured Logging**: Integration with Ezpl for professional logging
- **✅ Full Type Hints**: Complete typing support for IDEs and linters

## 📚 Documentation

Complete documentation is available at **[neuraaak.github.io/ezcompiler](https://neuraaak.github.io/ezcompiler/)**

- **[Getting Started](https://neuraaak.github.io/ezcompiler/getting-started/)** – Installation, basic usage, and first steps
- **[API Reference](https://neuraaak.github.io/ezcompiler/api/)** – Complete API documentation with examples
- **[CLI Reference](https://neuraaak.github.io/ezcompiler/cli/)** – Command-line interface guide
- **[User Guides](https://neuraaak.github.io/ezcompiler/guides/)** – Authentication, configuration, development, and migration guides
- **[Examples](https://neuraaak.github.io/ezcompiler/examples/)** – Practical examples and demonstrations

## 🧪 Testing

Test suite covering unit, integration, and robustness scenarios (CI coverage gate at 70%).

```bash
# Install dev dependencies
uv sync --all-extras --group dev

# Run all tests
pytest tests/

# Run specific test types
python tests/run_tests.py --type unit
python tests/run_tests.py --type integration
python tests/run_tests.py --type robustness

# With coverage
python tests/run_tests.py --coverage
```

See **[Development Guide](docs/guides/development.md)** for testing details.

## 🛠️ Development Setup

For contributors and developers:

```bash
# Install in development mode with all dependencies
uv sync --all-extras --group dev

# Run tests
pytest tests/

# Run linting and formatting
ruff check .
ruff format --check .
ty check src/ezcompiler/
pyright src/ezcompiler/
PYTHONPATH=src lint-imports
```

## 🎨 Main Components

- **`EzCompiler`**: Main facade class for orchestrating the entire compilation process
- **`CompilerConfig`**: Centralized configuration management
- **`CompilationResult`**: Result type for compilation operations (shared layer)
- **`PipelineService`**: Full compile → zip → installer → release pipeline orchestration
- **`AuthService`**: Centralized credential resolution (`env > keyring`), OAuth Device Flow, and keyring management
- **`PublishService`**: Preflight checks, SHA-256 asset verification, and release publication
- **`CompilerService`**: Compiler selection and execution
- **`ConfigService`**: Configuration loading with cascade merge
- **`TemplateService`**: Template processing and file generation
- **`CompilerFactory`** / **`UploaderFactory`** / **`PublisherFactory`**: Factories for compiler, uploader, and REST publisher adapters
- **`BaseCompiler`** / **`BaseUploader`** / **`BasePublisher`**: Abstract base classes for adapters

## 📦 Dependencies

| Package       | Version     | Description                                      |
| ------------- | ----------- | ------------------------------------------------ |
| **Rich**      | 14.0+       | Interactive compiler selection and output        |
| **requests**  | 2.32.4+     | HTTP library for REST publishers and uploads     |
| **PyYAML**    | 6.0.2+      | YAML file processing                             |
| **typer**     | 0.29.3+     | CLI framework                                    |
| **ezplog**    | 2.5.0+      | Structured logging framework                     |
| **Jinja2**    | 3.1.6+      | Installer script templates                       |
| **tomli-w**   | 1.2+        | `pyproject.toml` generation                      |
| **packaging** | 25+         | Version parsing                                  |
| **keyring**   | 25.7+       | OS keychain credential storage (DPAPI on Windows)|

Optional extras: `cx-freeze` (8.7+), `pyinstaller` (6.22.3+), `nuitka` (4.4.4+),
`all-compilers`, `eztuf` (signed updates) and `r2` (Cloudflare R2 uploads).

## 🔧 Quick API Reference

```python
from ezcompiler import EzCompiler, CompilerConfig

# Create compiler instance
compiler = EzCompiler()

# Initialize project
compiler.init_project(
    version="1.0.0",
    project_name="MyApp",
    main_file="main.py",
    include_files={"files": ["config.yaml"], "folders": ["assets"]},
    output_folder="dist",
)

# Run full pipeline with DLP progress (version, compile, zip, installer, release)
compiler.run_pipeline(console=True)

# Or call individual steps manually:
# compiler.generate_version_file()
# compiler.compile_project(compiler="Nuitka")
# compiler.zip_compiled_project()
```

`run_pipeline()` never publishes. Publish afterwards with
`ezcompiler publish update` (TUF update tree) and `ezcompiler publish release`
(installer + ZIP), or with `publish_update()` and `publish_release()` in Python.
`EzCompiler.upload()` is deprecated and will be removed in a future major version.

## 🛡️ Robustness

EzCompiler is designed for production use with comprehensive error handling:

- Full type hints for IDE support and static analysis
- Robust error handling with specific exceptions
- Automatic validation of configuration
- Cross-platform file operations
- Support for various file encodings and special characters

## 💻 CLI Usage

```bash
# Create a YAML configuration file
ezcompiler init yaml

# Generate configuration
ezcompiler generate config \
  --project-name "MyApp" \
  --version "1.0.0" \
  --main-file "main.py"

# Generate build.py
ezcompiler generate build --config ezcompiler.yaml

# Generate a version file
ezcompiler generate template --type version

# Generate templates
ezcompiler generate template --type config --mockup

# Publish the TUF update tree, then the release
ezcompiler publish update
ezcompiler publish release
```

See **[CLI Reference](docs/cli/index.md)** for complete reference.

## 🔄 Configuration

### YAML Configuration

```yaml
version: "1.0.0"
project_name: "MyApp"
main_file: "main.py"
output_folder: "dist"

include_files:
  files:
    - "config.yaml"
  folders:
    - "assets"

packages:
  - "requests"
  - "pandas"

excludes:
  - "debugpy"
  - "test"

compilation:
  compiler: "PyInstaller" # "Cx_Freeze", "PyInstaller" or "Nuitka"
  console: true

installer:
  enabled: true # setup.exe, needs Inno Setup 6.3 or later

upload:
  release_destination: "disk"
  release_endpoint: "releases"
```

See **[Configuration Guide](docs/guides/configuration.md)** for detailed configuration options.

## 📊 Architecture

```txt
ezcompiler/
├── interfaces/          # CLI and Python API (entry points)
├── services/            # Business logic orchestration (compile, installer, release, publish...)
├── adapters/            # Compilers, uploaders, publishers, installer, releaser and their factories
├── shared/              # Configuration, result types and exceptions
├── utils/               # Utility functions and validators
└── assets/templates/    # Template files (build, config, installer, updater, version)
```

`assets/` is a dedicated resource layer for non-executable project artifacts
(template files, static generation resources). It is consumed by services
through template loaders and remains isolated from business orchestration logic.

## 🚀 Use Cases

### Python Project Compilation

- Create Windows executables from Python scripts
- Package projects with dependencies
- Automatically generate configuration files

### Automated Distribution

- Create ZIP archives for distribution
- Automatic upload to local or remote repositories
- Version management and metadata handling

### Development Tools

- Generate `build.py` pipeline scripts for repeatable builds
- Create Windows version information files
- Automate build workflows

### Project Management

- Centralized configuration via YAML/JSON files
- Customizable templates for file generation
- Integration into CI/CD pipelines

## 🤝 Contributing

1. Clone the repository (`git clone https://github.com/neuraaak/ezcompiler.git`)
2. Create a feature branch (`git checkout -b feat/ma-feature`)
3. Commit your changes
4. Submit a Pull Request for internal review
5. Review is handled through pull requests

## ⭐ Support

- **🐛 Bug Reports**: [GitHub Issues](https://github.com/neuraaak/ezcompiler/issues)
- **💡 Feature Requests**: [GitHub Issues](https://github.com/neuraaak/ezcompiler/issues)
- **📚 Documentation**: [Complete Documentation](https://neuraaak.github.io/ezcompiler/)

## 📝 License

MIT License – See [LICENSE](LICENSE) file for details.

## 👥 Ownership

Maintained by **Neuraaak**.

- **Contact**: <floriansalort@gmail.com>

## 🔗 Links

- **Repository**: [https://github.com/neuraaak/ezcompiler](https://github.com/neuraaak/ezcompiler)
- **Issues**: [GitHub Issues](https://github.com/neuraaak/ezcompiler/issues)
- **Documentation**: [https://neuraaak.github.io/ezcompiler/](https://neuraaak.github.io/ezcompiler/)

---

**EzCompiler** – Professional Python project compilation and distribution. 🚀
