# pytest-loop

pytest-loop is a pytest plugin for running tests repeatedly, either a fixed
number of times or for a specified duration. This tutorial walks through
installing the plugin, running a repeated test, and understanding how pytest
integrates with it.

## Prerequisites

- Python 3.11 or newer
- pytest 9.0.2 or newer, within the pytest 9 series
- [uv](https://docs.astral.sh/uv/)

## Create a project and install pytest-loop

Create and activate a virtual environment:

```shell
uv venv
```

On Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

On macOS or Linux:

```shell
source .venv/bin/activate
```

Install pytest and the plugin into the active environment:

```shell
uv pip install pytest pytest-loop
```

## Run a test repeatedly

Create `test_greeting.py`:

```python
def test_greeting():
    assert "hello".upper() == "HELLO"
```

Run all collected tests three times:

```shell
pytest --loop=3
```

You can select a test file or test node as usual:

```shell
pytest --loop=3 test_greeting.py
pytest --loop=3 test_greeting.py::test_greeting
```

The `--loop` option applies to each collected test. Its default is one, so
pytest-loop leaves normal test runs unchanged.

## Repeat selected tests with a marker

Use `pytest.mark.loop` when only specific tests should repeat:

```python
import pytest


@pytest.mark.loop(5)
def test_greeting():
    assert "hello".upper() == "HELLO"
```

The marker's count overrides the command-line `--loop` count for that test.

## Loop for a duration

Set one or more duration options. pytest-loop converts hours and minutes to
seconds and repeats complete passes until the requested duration has elapsed:

```shell
pytest --seconds=30
pytest --minutes=5
pytest --hours=1 --minutes=8 --seconds=9
```

The duration includes setup, test execution, teardown, and any configured
delay. The plugin checks the time after a complete pass, so a pass already in
progress is allowed to finish.

Pause between passes with `--delay`:

```shell
pytest --seconds=30 --delay=1
```

Duration options can also be added to `pytest.ini`:

```ini
[pytest]
addopts = --minutes=10 --delay=1
```

## Stop on the first failure

Combine a loop option with pytest's `-x` option to stop after the first failing
test:

```shell
pytest --loop=100 -x
```

This is useful when looking for intermittent failures.

## Choose loop fixture scope

`--loop-scope` controls the pytest parametrization scope used for count-based
loops. Supported values are `function` (the default), `class`, `module`, and
`session`:

```shell
pytest --loop=3 --loop-scope=module
```

Use a broader scope when tests in that scope should share their parametrized
fixture setup across loop values.

## How pytest-loop works

1. **Configuration:** pytest loads the plugin through its `pytest11` entry
   point. The plugin registers the `loop` marker and command-line options.
2. **Collection:** For count-based looping, `pytest_generate_tests`
   parametrizes each selected test with loop values. A marker can supply a
   different count for an individual test.
3. **Execution:** Pytest runs the parametrized test cases normally for a
   count-based loop. For duration mode, the plugin repeats complete passes
   over the collected items and displays a banner with the pass number.
4. **Fixtures and teardown:** Pytest fixture scopes continue to control setup
   and teardown. During duration mode, the plugin lets the current pass finish
   and releases remaining fixtures when looping stops.

`PyTest_Loop.is_duration_mode_finished()` can be called from fixture teardown
code to check whether duration looping has ended:

```python
import pytest

from pytest_loop import PyTest_Loop


@pytest.fixture
def loop_file(tmp_path):
    file_path = tmp_path / "loop.txt"
    file_path.write_text("pytest-loop", encoding="utf-8")
    yield file_path
    if PyTest_Loop.is_duration_mode_finished() and file_path.exists():
        file_path.unlink()
```

## Limitations

Tests based on `unittest.TestCase` are not repeated. pytest-loop reports a
warning for these tests.

## Development

Install the project's development and test dependencies and run the tests:

```shell
uv sync
uv run pytest
```

Run the supported Python and pytest compatibility matrix with tox:

```shell
uv run tox
```

## Documentation

The [documentation site](https://anogowski.github.io/pytest-loop/) includes
the plugin API reference. The package's existing [README.rst](README.rst)
continues to provide the package-description content used for distribution.

Build the documentation locally with the locked documentation dependencies:

```shell
uv run --locked --no-default-groups --group docs mkdocs build --strict
```
