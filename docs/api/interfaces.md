# Interfaces layer

Public APIs and user-facing interfaces for **EzCompiler**.

The interfaces layer provides the main entry points for users to interact with the framework, including the primary facade class and command-line interface.

---

## EzCompiler

Main facade class that orchestrates the entire compilation, packaging, and distribution workflow.

### Initialize logging before running a pipeline

The Python API uses ezplog in passive library mode. The host application must
initialize `Ezpl` with the printer hook enabled before calling `run_pipeline()`:

```python
from ezplog import Ezpl
from ezcompiler import EzCompiler

Ezpl(hook_printer=True)
compiler = EzCompiler()
compiler.init_project()
compiler.run_pipeline()
```

If logging is not initialized, or `hook_printer=False`, `run_pipeline()` raises
`ConfigurationError` with initialization instructions before generating version
files or compiling. EzCompiler never initializes logging on behalf of the host.
The CLI and generated `build.py` already initialize it.

::: ezcompiler.interfaces.python_api.EzCompiler

---

## CLI functions

Command-line interface functions for interactive project management.

### main

Main CLI entry point for the ezcompiler command.

::: ezcompiler.interfaces.cli_interface.main
    options:
      show_root_heading: false
      show_source: false
