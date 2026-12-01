# Contributing to `sheets-reconciler`

Thank you for your interest in contributing!

## Development Setup

```bash
git clone https://github.com/andre12burger/sheets-reconciler.git
cd sheets-reconciler
pip install -e ".[dev]"
```

## Quality Gates

All pull requests must pass the CI quality checks:

```bash
ruff check src tests
ruff format --check src tests
mypy src
pytest tests/unit -q
```

## Engineering Standards

- **Clean Architecture & SOLID:** Keep `domain/` and `services/` 100% pure (no network, subprocess, or disk I/O). All transport/storage belongs in `repositories/`.
- **Strict Typing:** Python 3.12+ type annotations passing `mypy --strict`.
- **Fail Fast:** Validate external inputs with Pydantic v2 at boundaries and raise specific domain exceptions from `domain/exceptions.py`.
- **MCP Safety:** Never call `print()` in library code; all logs must use `structlog` routed to `stderr`.
- **Conventional Commits:** Use `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`.
