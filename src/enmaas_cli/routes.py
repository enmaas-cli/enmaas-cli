"""The routing table: which models a role may use, in what order.

A role names a kind of work. Its ladder lists models cheapest first. A
table ships inside the package, and a `[routes.NAME]` table in the config
replaces a shipped role of the same name or adds a new one.

Nothing here sends a request or picks a model. This module only reads the
table and reports it.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from importlib import resources
from typing import Any, Literal

from .auth import printable

Source = Literal["packaged", "config"]

# The checks a role can require the caller to supply. Each one tests the
# content of an answer, which is what makes a failed answer detectable.
CONTENT_CHECKS = ("schema", "max-chars", "anchor")

_KEYS = frozenset({"ladder", "require", "evidence"})
_ROLE_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_PACKAGED_FILE = "routes.toml"


class RouteError(ValueError):
    """A routing table that cannot be used as written."""


@dataclass(frozen=True)
class Route:
    """One role: its models in order, the checks it requires, and its basis."""

    name: str
    ladder: tuple[str, ...]
    require: tuple[str, ...] = ()
    evidence: str = ""
    source: Source = "packaged"

    @property
    def pinned(self) -> bool:
        """True when the role has one model, so it can never move to another."""
        return len(self.ladder) == 1


def _is_model_id(value: object) -> bool:
    """A non-empty string with no whitespace and no character that cannot be printed."""
    return (
        isinstance(value, str)
        and bool(value)
        and value.isprintable()
        and not any(ch.isspace() for ch in value)
    )


def _parse_ladder(name: str, raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list) or not raw:
        raise RouteError(f"[routes.{name}] needs a ladder: a list of at least one model id")
    for model in raw:
        if not _is_model_id(model):
            raise RouteError(
                f"[routes.{name}] ladder holds a value that is not a model id: "
                f"{printable(repr(model))}"
            )
    if len(set(raw)) != len(raw):
        raise RouteError(f"[routes.{name}] ladder names the same model more than once")
    return tuple(raw)


def _parse_require(name: str, raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise RouteError(f"[routes.{name}] require must be a list of check names")
    for check in raw:
        if check not in CONTENT_CHECKS:
            raise RouteError(
                f"[routes.{name}] require names an unknown check "
                f"{printable(repr(check))}; the checks are {', '.join(CONTENT_CHECKS)}"
            )
    if len(set(raw)) != len(raw):
        raise RouteError(f"[routes.{name}] require names the same check more than once")
    return tuple(raw)


def _parse_route(name: str, entry: object, source: Source) -> Route:
    if not _ROLE_NAME.fullmatch(name):
        raise RouteError(
            f"role name {printable(repr(name))} is not valid; use lower-case letters, "
            "digits and single hyphens"
        )
    if not isinstance(entry, dict):
        raise RouteError(f"[routes.{name}] must be a table")
    unknown = sorted(str(key) for key in set(entry) - _KEYS)
    if unknown:
        raise RouteError(
            f"unknown key(s) in [routes.{name}]: {printable(', '.join(unknown))}. "
            "A typo here would change which model is used."
        )
    ladder = _parse_ladder(name, entry.get("ladder"))
    require = _parse_require(name, entry.get("require", []))
    evidence = entry.get("evidence", "")
    if not isinstance(evidence, str):
        raise RouteError(f"[routes.{name}] evidence must be a string")
    if len(ladder) > 1 and not require:
        # Moving to a stronger model only helps where a bad answer can be
        # detected. With no content check, a wrong answer that is well formed
        # passes on the first model and the rest of the ladder is never used.
        raise RouteError(
            f"[routes.{name}] has more than one model, so require must name at least one "
            f"content check ({', '.join(CONTENT_CHECKS)})"
        )
    return Route(name=name, ladder=ladder, require=require, evidence=evidence, source=source)


def parse_routes(value: object, *, source: Source) -> dict[str, Route]:
    """Read a table of roles. Raises RouteError for anything not usable as written.

    Strict on purpose. A role that was dropped with a warning would send
    work to a model nobody chose.
    """
    if not isinstance(value, dict):
        raise RouteError("[routes] must be a table of roles")
    return {str(name): _parse_route(str(name), entry, source) for name, entry in value.items()}


def packaged_routes() -> dict[str, Route]:
    """The table shipped inside the package."""
    text = resources.files(__package__).joinpath(_PACKAGED_FILE).read_text(encoding="utf-8")
    return parse_routes(tomllib.loads(text), source="packaged")


def effective_routes(configured: dict[str, Route]) -> dict[str, Route]:
    """The shipped table with the configured roles applied, sorted by role name.

    A configured role replaces a shipped role of the same name whole. Its
    fields are never merged with the shipped ones, so what the config says
    is everything that applies.
    """
    merged = {**packaged_routes(), **configured}
    return dict(sorted(merged.items()))


def route_lines(route: Route) -> list[str]:
    """One role as text lines. Every value from the config is printed inert."""
    pinned = "  (pinned)" if route.pinned else ""
    lines = [f"{route.name}  ({route.source}){pinned}"]
    for rung, model in enumerate(route.ladder, start=1):
        lines.append(f"  {rung}. {printable(model)}")
    if route.require:
        lines.append(f"  requires  {', '.join(route.require)}")
    if route.evidence:
        lines.append(f"  evidence  {printable(route.evidence)}")
    return lines


def format_routes(routes: dict[str, Route]) -> str:
    """The table as text, with a blank line between roles."""
    if not routes:
        return "No roles are defined."
    return "\n\n".join("\n".join(route_lines(route)) for route in routes.values())


def routes_json(routes: dict[str, Route]) -> list[dict[str, Any]]:
    """The table as a list of objects, one per role, in the order given."""
    return [
        {
            "role": route.name,
            "source": route.source,
            "ladder": list(route.ladder),
            "pinned": route.pinned,
            "require": list(route.require),
            "evidence": route.evidence,
        }
        for route in routes.values()
    ]
