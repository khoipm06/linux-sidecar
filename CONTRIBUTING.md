# Contributing to linux-sidecar

Contributions are welcome, especially new display backends, compositor layout fixes, and packaging improvements.

## Local Development

```bash
# Run the test suite (Python 3.10+, stdlib only)
PYTHONPATH=src python3 -m unittest discover -s tests -v

# Syntax & lint checks
python3 -m py_compile $(find src tests -name '*.py')
bash -n scripts/*.sh client/screen-on client/screen-off host/sunshine/*.sh
ruff check src tests
shellcheck scripts/*.sh client/screen-on client/screen-off host/sunshine/*.sh
```

## Adding a Display Backend

1. Implement a subclass of `DisplayBackend` in `src/linux_sidecar/backends/<name>.py`.
2. Reuse `compute_layout()` from `linux_sidecar.layout` for geometry normalization and relative placement (`right`, `left`, `above`, `below`).
3. Register the backend in `src/linux_sidecar/backends/registry.py` (`BACKEND_CLASSES` and `detect_backend_name()`) and add its name to `VALID_BACKENDS` in `src/linux_sidecar/config.py`.
4. Add unit tests with mock compositor CLI binaries in `tests/test_backends.py`.

## Adding a Client Adapter

1. Implement a subclass of `ClientAdapter` in `src/linux_sidecar/clients/<name>.py`.
2. Register it in `src/linux_sidecar/clients/registry.py` and `VALID_CLIENT_MODES` in `src/linux_sidecar/config.py`.
3. Add unit tests covering `start()`, `stop()`, and `status()`.
