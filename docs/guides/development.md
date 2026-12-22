# How to contribute changes locally

Set up a local development workflow for implementing and validating changes in EzCompiler.

## 🔧 Prerequisites

- Python 3.13+
- Git
- A local clone of the repository

## 📝 Steps

### 1. Create your environment and install dependencies

=== "uv workflow"

    ```bash
    uv sync --all-extras --group dev --group docs
    ```

=== "pip editable install"

    ```bash
    python -m venv .venv
    . .venv/Scripts/activate
    pip install -e ".[dev,docs,test]"
    ```

### 2. Apply formatting and linting checks

```bash
ruff format src tests
ruff check src tests
```

### 3. Run type checking

```bash
ty check src/ezcompiler/
```

### 4. Verify layer dependency contracts

```bash
PYTHONPATH=src lint-imports
```

### 5. Run the test suite

```bash
pytest tests/
```

### 6. Build the documentation in strict mode

```bash
zensical build --strict
```

The animated demo and the
[configuration generator](../examples/index.md#build-your-own-configuration) are
generated into `includes/`. A test fails while they are out of date.

```bash
uv run poe docs-demo      # record the demo again, after a change of the CLI output
uv run poe docs-widgets   # write both fragments, after a change of the options
```

## ✅ Quality gate checklist

- [ ] `ruff format` and `ruff check` complete without errors.
- [ ] `ty check` completes with expected diagnostics only.
- [ ] `lint-imports` reports no contract violations.
- [ ] `pytest` passes for all impacted modules.
- [ ] `zensical build --strict` succeeds with no warnings.
- [ ] Any changed docs remain copy-paste runnable.

## ✅ Result

Your local environment is ready for safe contributions with formatting, typing,
architecture contract validation, tests, and documentation checks all passing.
