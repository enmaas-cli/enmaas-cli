"""TOML configuration.

Every key is optional except the gateway URL, and that one can come from
$ENMAAS_BASE_URL instead. Commands that never call the gateway need no
configuration at all.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from enmaas_cli.dialect import Dialect
from enmaas_cli.pricing import ModelPrice
from enmaas_cli.routes import Route, RouteError, parse_routes

DEFAULT_MODEL = "rits/zai-org/glm-5-3"


class ConfigError(Exception):
    """A configured control that cannot be honoured as written.

    Raised for the [budget] and [routes] tables. Every other key degrades
    to its default with a warning, because the others are preferences. A
    budget is a control: silently ignoring a malformed one would permit the
    unlimited spend the user was trying to prevent. A role is a choice of
    model: silently dropping a malformed one would send work to a model
    nobody chose.
    """


@dataclass(frozen=True)
class Config:
    # No default: the gateway address belongs to whoever runs the gateway,
    # so it comes from this file or from $ENMAAS_BASE_URL.
    base_url: str | None = None
    # A key file named here is read after $ENMAAS_KEY and before
    # ~/.secrets/enmaas.
    key_file: str | None = None
    default_model: str = DEFAULT_MODEL
    concurrency: int = 4
    # Below the measured ~300s gateway ceiling so our deadline fires first.
    timeout: int = 280
    dialect_overrides: dict[str, Dialect] = field(default_factory=dict)
    # The wire protocol for a model whose ID does not say which one it
    # speaks. The built-in rules know a few name prefixes. A gateway with
    # other names needs this, or every call would need --dialect.
    default_dialect: Dialect | None = None
    # USD per million tokens, keyed by model id or by a prefix covering a
    # family. The gateway publishes no rates, so these can only come from
    # whoever knows what their account is charged.
    prices: dict[str, ModelPrice] = field(default_factory=dict)
    # A standing spend policy. Both keys or neither: half a budget is not
    # a budget, and guessing the missing half would enforce something
    # nobody asked for.
    budget_window_days: int | None = None
    budget_tokens: int | None = None
    # Roles from the [routes] table only. The table shipped with the
    # package is applied by routes.effective_routes, not stored here.
    routes: dict[str, Route] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


DEFAULTS = Config()

_DIALECTS: dict[str, Dialect] = {"anthropic": "anthropic", "openai": "openai"}

_SCALARS: dict[str, type[Any]] = {
    "base_url": str,
    "key_file": str,
    "default_model": str,
    "concurrency": int,
    "timeout": int,
}


def default_config_path() -> Path:
    return Path.home() / ".config" / "enmaas" / "config.toml"


def load_config(path: Path) -> Config:
    """Load config, degrading to defaults with a warning rather than failing.

    One exception: a file that exists but cannot be parsed at all is
    fatal. Degrading to defaults there would silently drop a configured
    [budget] along with everything else, so a stray typo anywhere in the
    file would run uncapped. We cannot read the table to know whether one
    was set, and an enforcement control we cannot read must not be
    assumed absent.
    """
    if not path.exists():
        return Config()

    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ConfigError(f"{path} could not be parsed: {exc}") from exc

    config = Config()
    warnings: list[str] = []
    updates: dict[str, Any] = {}
    for key, value in raw.items():
        _read_key(key, value, path, updates, warnings)

    return replace(config, **updates, warnings=warnings)


def _read_prices(value: Any, updates: dict[str, Any], warnings: list[str]) -> None:
    parsed, price_warnings = _parse_prices(value)
    warnings.extend(price_warnings)
    if parsed:
        updates["prices"] = parsed


def _read_budget(value: Any, updates: dict[str, Any], warnings: list[str]) -> None:
    updates.update(_parse_budget(value))


def _read_routes(value: Any, updates: dict[str, Any], warnings: list[str]) -> None:
    try:
        updates["routes"] = parse_routes(value, source="config")
    except RouteError as exc:
        raise ConfigError(str(exc)) from exc


def _read_default_dialect(value: Any, updates: dict[str, Any], warnings: list[str]) -> None:
    dialect = _DIALECTS.get(value) if isinstance(value, str) else None
    if dialect is None:
        warnings.append(f'default_dialect must be "anthropic" or "openai", ignoring {value!r}')
    else:
        updates["default_dialect"] = dialect


def _read_dialect_overrides(value: Any, updates: dict[str, Any], warnings: list[str]) -> None:
    if not isinstance(value, dict):
        warnings.append("dialect_overrides must be a table, ignoring it")
        return
    overrides, override_warnings = _parse_dialect_overrides(value)
    warnings.extend(override_warnings)
    updates["dialect_overrides"] = overrides


# The keys that are not plain scalars, each with the function that reads it.
_READERS = {
    "prices": _read_prices,
    "budget": _read_budget,
    "routes": _read_routes,
    "default_dialect": _read_default_dialect,
    "dialect_overrides": _read_dialect_overrides,
}


def _read_key(
    key: str, value: Any, path: Path, updates: dict[str, Any], warnings: list[str]
) -> None:
    """Read one top-level key into `updates`, or say in `warnings` why it is ignored."""
    reader = _READERS.get(key)
    if reader is not None:
        reader(value, updates, warnings)
    elif key in _SCALARS:
        problem = _scalar_problem(key, value)
        if problem is None:
            updates[key] = value
        else:
            warnings.append(problem)
    else:
        warnings.append(f"unknown config key {key!r} in {path}, ignoring it")


def _scalar_problem(key: str, value: Any) -> str | None:
    """Why the value of a scalar key cannot be used, or None when it can."""
    expected = _SCALARS[key]
    # bool subclasses int, so `concurrency = true` would otherwise pass the
    # isinstance check and silently become 1.
    if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
        return f"{key} must be {expected.__name__}, ignoring {value!r}"
    if key in {"concurrency", "timeout"} and value <= 0:
        return f"{key} must be positive, ignoring {value!r}"
    return None


def _parse_dialect_overrides(value: dict[Any, Any]) -> tuple[dict[str, Dialect], list[str]]:
    """Read the [dialect_overrides] table, dropping each value that is not a dialect.

    Checked here, when the config loads, so a bad value is reported on every
    command that reads the config, not only by a run of the model it names.
    """
    overrides: dict[str, Dialect] = {}
    warnings: list[str] = []
    for model, raw in value.items():
        dialect = _DIALECTS.get(str(raw))
        if dialect is None:
            warnings.append(f"invalid dialect override '{raw!s}' for {model!s}, ignoring")
        else:
            overrides[str(model)] = dialect
    return overrides, warnings


def _parse_prices(value: object) -> tuple[dict[str, ModelPrice], list[str]]:
    """Read the [prices] table, warning rather than dropping silently.

    A price that vanishes without a word makes a model look free, which
    understates the cost without saying so.
    """
    warnings: list[str] = []
    if not isinstance(value, dict):
        return {}, ["prices must be a table, ignoring it"]

    parsed: dict[str, ModelPrice] = {}
    for model, entry in value.items():
        if not isinstance(entry, dict):
            warnings.append(f"price for {model!r} must be a table, ignoring it")
            continue
        rates: dict[str, float] = {}
        bad = False
        for field_name in ("input", "output"):
            raw = entry.get(field_name)
            if not isinstance(raw, (int, float)) or isinstance(raw, bool):
                warnings.append(
                    f"price for {model!r} needs a numeric {field_name}, ignoring this entry"
                )
                bad = True
                break
            if raw < 0:
                warnings.append(
                    f"price for {model!r} has a negative {field_name}, ignoring this entry"
                )
                bad = True
                break
            rates[field_name] = float(raw)
        if bad:
            continue
        parsed[str(model)] = ModelPrice(
            input_per_mtok=rates["input"],
            output_per_mtok=rates["output"],
            label=f"configured rate for {model}",
        )
    return parsed, warnings


def _parse_budget(value: object) -> dict[str, int]:
    """Read the [budget] table, raising rather than warning.

    The opposite failure posture to _parse_prices above, deliberately. A
    price that cannot be read costs you a number in a report. A budget
    that cannot be read costs you the ceiling itself, and a warning
    nobody reads is indistinguishable from no budget at all.
    """
    if not isinstance(value, dict):
        raise ConfigError("[budget] must be a table")

    unknown = sorted(set(value) - {"window_days", "tokens"})
    if unknown:
        raise ConfigError(
            f"unknown key(s) in [budget]: {', '.join(unknown)}. "
            f"A typo here would leave the ceiling unset."
        )

    parsed: dict[str, int] = {}
    for name in ("window_days", "tokens"):
        raw = value.get(name)
        if raw is None:
            raise ConfigError(f"[budget] needs both window_days and tokens; {name} is missing")
        # bool subclasses int, so `tokens = true` would otherwise pass.
        if not isinstance(raw, int) or isinstance(raw, bool):
            raise ConfigError(f"[budget] {name} must be an integer, got {raw!r}")
        if raw <= 0:
            raise ConfigError(f"[budget] {name} must be positive, got {raw!r}")
        parsed[name] = raw

    return {
        "budget_window_days": parsed["window_days"],
        "budget_tokens": parsed["tokens"],
    }
