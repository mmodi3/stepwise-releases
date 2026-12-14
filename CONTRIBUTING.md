# Contributing

Issues and pull requests are welcome.

    uv sync
    (cd servers && npm ci --ignore-scripts)   # the bundled language servers
    uv run scripts/build.py --ui              # the window
    uv run ruff check && uv run ruff format --check
    uv run pyright && uv run pyright -p pyright-windows.json
    uv run pytest

CI runs the same checks on Linux and macOS for every pull request. Keep changes small, with a test
for what they fix or add.
