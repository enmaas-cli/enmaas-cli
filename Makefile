.PHONY: setup check lint type test live check-install

# The tools from .venv when `make setup` made one, otherwise the ones on PATH,
# so `make check` works with or without an activated environment.
BIN := $(if $(wildcard .venv/bin/python),.venv/bin/,)

# Make .venv with everything `make check` needs. uv when it is here, because
# it is fast and brings its own Python, otherwise the venv module.
setup:
	@if command -v uv >/dev/null 2>&1; then \
	  uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"; \
	else \
	  python3 -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"; \
	fi
	@command -v rg >/dev/null 2>&1 || echo "note: ripgrep (rg) is not on PATH. One guard test needs it and will be skipped."

check: lint type test
lint:
	$(BIN)ruff check src tests
	$(BIN)ruff format --check src tests
type:
	$(BIN)mypy
# In a scratch home, so no test writes to your own enmaas state, and with a
# short base directory, because some tests compare an error line that is cut
# at 200 characters and holds a path under it. -rs says why a test was skipped.
test:
	@scratch="$$(mktemp -d /tmp/enmaas-test.XXXXXX)" && \
	HOME="$$scratch/home" XDG_STATE_HOME="$$scratch/state" \
	  $(BIN)pytest --tb=short -q -rs --basetemp="$$scratch/t"; \
	status=$$?; rm -rf "$$scratch"; exit $$status
live:
	$(BIN)pytest -m live --tb=short -v
check-install:
	bash scripts/test-install.sh
