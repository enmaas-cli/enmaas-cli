"""What the outcomes log shows: for each role and model, how often an answer passed.

routing.py writes routing.jsonl, one row per model a role sent a request
to. This module reads it back and adds it up for `enmaas routes`.

The numbers describe checks, not correctness. An answer that passed had
the right shape. Nothing here can tell whether it was right, so nothing
here changes the routing table: a ladder is changed by a person, with a
measurement behind it.

The file is not trusted. Every row is checked before it is counted, a row
that fails is skipped and reported, and nothing from a row is printed
without being made inert.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from .auth import printable
from .routes import Route, route_lines, routes_json
from .routing import OUTCOME_OK
from .tokens import MAX_RECORDED
from .usage import MAX_TEXT_CHARS, NotRegularFile, _read_ledger

# A role's ladder is a few models long. A rung above this is not one this
# tool wrote.
_MAX_RUNG = 1000


class _BadRow(ValueError):
    """A row that cannot be counted."""


@dataclass
class Observed:
    """What one model did for one role, added up over the rows that were read.

    `tried` counts answers: one for an `ask`, and one per item a `map` run
    sent the model. `failures` maps the name of a failure to how many
    answers ended with it.
    """

    role: str
    model: str
    tried: int = 0
    passed: int = 0
    failures: dict[str, int] = field(default_factory=dict)

    @property
    def failed(self) -> int:
        return self.tried - self.passed


class OutcomesRead(NamedTuple):
    """What was read from the outcomes log."""

    # Role name to its models, in the order each was first seen.
    observed: dict[str, list[Observed]]
    # Rows that could not be counted.
    skipped: int
    # True when the path is not a regular file, so nothing was read.
    not_regular: bool


def _text(row: dict[str, Any], name: str) -> str:
    value = row.get(name)
    if not isinstance(value, str) or not value or len(value) > MAX_TEXT_CHARS:
        raise _BadRow(name)
    return value


def _count(value: object) -> int:
    # bool is an int, and True would count as one answer.
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= MAX_RECORDED:
        raise _BadRow("count")
    return value


def _timestamp(row: dict[str, Any]) -> datetime:
    try:
        stamp = datetime.fromisoformat(_text(row, "timestamp"))
    except ValueError:
        raise _BadRow("timestamp") from None
    # A naive time cannot be compared with the cutoff of --since.
    if stamp.tzinfo is None:
        raise _BadRow("timestamp")
    return stamp


def _map_counts(row: dict[str, Any]) -> tuple[int, int, dict[str, int]]:
    """The answers a `map` row reports: tried, passed, and failures by name."""
    tried, passed, failed = (
        _count(row.get("items")),
        _count(row.get("ok")),
        _count(row.get("failed")),
    )
    raw = row.get("failures")
    if not isinstance(raw, dict) or passed + failed != tried:
        raise _BadRow("counts")
    failures: dict[str, int] = {}
    for kind, count in raw.items():
        if not isinstance(kind, str) or not kind or len(kind) > MAX_TEXT_CHARS:
            raise _BadRow("failures")
        failures[kind] = _count(count)
    if sum(failures.values()) != failed:
        raise _BadRow("failures")
    return tried, passed, failures


def _parse(
    data: object, since: datetime | None
) -> tuple[str, str, int, int, dict[str, int]] | None:
    """One row as (role, model, tried, passed, failures). None when it is before `since`."""
    if not isinstance(data, dict):
        raise _BadRow("not an object")
    stamp = _timestamp(data)
    role, model, outcome = _text(data, "role"), _text(data, "model"), _text(data, "outcome")
    if not 1 <= _count(data.get("rung")) <= _MAX_RUNG:
        raise _BadRow("rung")
    command = data.get("command")
    if command == "ask":
        passed = int(outcome == OUTCOME_OK)
        tried, failures = 1, ({} if passed else {outcome: 1})
    elif command == "map":
        tried, passed, failures = _map_counts(data)
    else:
        raise _BadRow("command")
    if since is not None and stamp < since:
        return None
    return role, model, tried, passed, failures


def _read_text(path: Path) -> tuple[str | None, bool]:
    """The log's text, and whether the path is not a regular file. None when nothing was read."""
    try:
        raw = _read_ledger(path)
    except NotRegularFile:
        return None, True
    except OSError:
        return None, False
    if raw is None:
        return None, False
    try:
        return raw.decode("utf-8"), False
    except UnicodeDecodeError:
        return None, False


def load_outcomes(path: Path, since: datetime | None = None) -> OutcomesRead:
    """Read and add up the outcomes log. Never raises on its content.

    Forgiving, as `enmaas usage` is: it reports what it can. A missing file
    is an empty result. `since` drops rows older than it; a row is checked
    before its age is, so a bad old row is still counted as skipped.
    """
    content, not_regular = _read_text(path)
    if content is None:
        return OutcomesRead({}, 0, not_regular)

    found: dict[tuple[str, str], Observed] = {}
    skipped = 0
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parsed = _parse(json.loads(stripped), since)
        except (ValueError, RecursionError):
            # _BadRow and JSONDecodeError are ValueErrors. A deeply nested
            # row raises RecursionError in the decoder.
            skipped += 1
            continue
        if parsed is None:
            continue
        role, model, tried, passed, failures = parsed
        entry = found.setdefault((role, model), Observed(role, model))
        entry.tried += tried
        entry.passed += passed
        for kind, count in failures.items():
            entry.failures[kind] = entry.failures.get(kind, 0) + count

    observed: dict[str, list[Observed]] = {}
    for entry in found.values():
        observed.setdefault(entry.role, []).append(entry)
    return OutcomesRead(observed, skipped, False)


# Said under every report that shows a pass rate, so the number is not read
# as more than it is.
PASS_NOTE = "Passed means the answer passed its checks. It does not mean the answer was correct."
# How much of a failure name is shown. A name this tool wrote is a class name.
_KIND_CHARS = 64


def _in_ladder_order(route: Route | None, entries: list[Observed]) -> list[Observed]:
    """The role's entries with its ladder's models first, in ladder order, then the rest by name."""
    ladder = route.ladder if route is not None else ()
    place = {model: number for number, model in enumerate(ladder)}
    return sorted(entries, key=lambda e: (place.get(e.model, len(ladder)), e.model))


def _observed_lines(route: Route | None, entries: list[Observed]) -> list[str]:
    ladder = route.ladder if route is not None else ()
    lines: list[str] = []
    for entry in _in_ladder_order(route, entries):
        rung = f"{ladder.index(entry.model) + 1}." if entry.model in ladder else "-."
        rate = f" ({entry.passed * 100 // entry.tried}%)" if entry.tried else ""
        gone = "" if entry.model in ladder or route is None else "  (not in the ladder now)"
        label = "  observed  " if not lines else "            "
        lines.append(
            f"{label}{rung} {printable(entry.model)}: {entry.tried:,} tried, "
            f"{entry.passed:,} passed{rate}{gone}"
        )
        for kind, count in sorted(entry.failures.items()):
            if count:
                lines.append(f"               {printable(kind[:_KIND_CHARS])} {count:,}")
    return lines


def format_routes_observed(routes: dict[str, Route], observed: dict[str, list[Observed]]) -> str:
    """The routing table as text, with what the outcomes log shows for each role.

    A role in the log that the table no longer holds is listed after the
    table, so its numbers are not lost when a role is renamed or removed.
    With an empty log this is the table alone.
    """
    blocks = [
        "\n".join(route_lines(route) + _observed_lines(route, observed.get(route.name, [])))
        for route in routes.values()
    ]
    if not blocks:
        blocks = ["No roles are defined."]
    gone = sorted(role for role in observed if role not in routes)
    if gone:
        blocks.append("Observed for roles that are not in the table:")
        blocks += [
            "\n".join([printable(role), *_observed_lines(None, observed[role])]) for role in gone
        ]
    if observed:
        blocks.append(PASS_NOTE)
    return "\n\n".join(blocks)


def _observed_json(route: Route | None, entries: list[Observed]) -> list[dict[str, Any]]:
    ladder = route.ladder if route is not None else ()
    return [
        {
            "model": entry.model,
            "rung": ladder.index(entry.model) + 1 if entry.model in ladder else None,
            "tried": entry.tried,
            "passed": entry.passed,
            "failed": entry.failed,
            "failure_kinds": [
                {"kind": kind, "count": count}
                for kind, count in sorted(entry.failures.items())
                if count
            ],
        }
        for entry in _in_ladder_order(route, entries)
    ]


def routes_observed_json(
    routes: dict[str, Route], observed: dict[str, list[Observed]]
) -> list[dict[str, Any]]:
    """The routing table as a list, each role with an `observed` list.

    A role in the log that the table no longer holds is added at the end
    with the source `outcomes-log` and an empty ladder.
    """
    rows = [
        {**row, "observed": _observed_json(route, observed.get(route.name, []))}
        for row, route in zip(routes_json(routes), routes.values(), strict=True)
    ]
    for role in sorted(role for role in observed if role not in routes):
        rows.append(
            {
                "role": role,
                "source": "outcomes-log",
                "ladder": [],
                "pinned": False,
                "require": [],
                "evidence": "",
                "observed": _observed_json(None, observed[role]),
            }
        )
    return rows
