# pytest-loop documentation

pytest-loop repeats pytest tests a fixed number of times or for a configured
duration. Use the [project tutorial](https://github.com/anogowski/pytest-loop/blob/master/README.md)
to install the plugin and follow a complete usage example.

## Quick start

Install pytest and pytest-loop into your active environment:

```shell
uv pip install pytest pytest-loop
```

Run every collected test three times:

```shell
pytest --loop=3
```

Run tests for a duration:

```shell
pytest --minutes=5 --delay=1
```

For the full set of options, fixture behavior, and limitations, see the
[tutorial](https://github.com/anogowski/pytest-loop/blob/master/README.md).

## API reference

The [API reference](api.md) documents the plugin's Python interface.
