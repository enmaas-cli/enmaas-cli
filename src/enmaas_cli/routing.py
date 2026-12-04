"""Running a role: which models may be tried, when to move to the next, and the outcomes log.

routes.py reads the table. This module applies it to one command: it
picks the rungs a run may use, decides after each failure whether the next
model could do better, and writes one row per attempt to routing.jsonl.

That file is kept apart from the usage ledger on purpose. The ledger is
what a budget reads, and its reader refuses a row with a field it does not
know, so a new field there would hide spend from an older version. Nothing
reads routing.jsonl to make a decision, so a row that cannot be written is
a warning and never a failed command.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .auth import printable
from .checks import Checks
from .pricing import ModelPrice, price_for
from .routes import Route, effective_routes
from .usage import MAX_TEXT_CHARS, NotRegularFile, _is_disabled, _open_for_append

if TYPE_CHECKING:  # pragma: no cover
    # Types only: runner imports this module.
    from .runner import RungOutcome

ROUTING_FILE = "routing.jsonl"

OUTCOME_OK = "ok"
# A rung that was not tried because its model is not known to be free.
OUTCOME_SKIPPED = "skipped-paid"
# How a rung of a `map` run ended: some of its items failed, all of them
# failed, or the run never sent it an item.
OUTCOME_PARTIAL = "partial"
OUTCOME_FAILED = "failed"
OUTCOME_NOT_USED = "not-used"

# The flag that supplies each content check a role can require.
_CHECK_FLAGS = {
    "schema": "--schema",
    "max-chars": "--max-answer-chars",
    "anchor": "--require-text",
}

# Failures another model could avoid: the answer failed a check, or the
# reply held no usable answer.
_MOVES_UP = frozenset(
    {
        "ValidationError",
        "TruncatedAnswerError",
        "EmptyAnswerError",
        "AnswerTooLongError",
        "MissingTextError",
        "EmptyResponseError",
        "BadReplyError",
    }
)
# The gateway refused the key. Every model would be refused the same way.
_STOP_STATUS = frozenset({401, 403})


class RoleError(ValueError):
    """A role that cannot be run as asked. Raised before any request is sent."""


@dataclass(frozen=True)
class Attempt:
    """One rung of one run: its place in the ladder, its model and how it ended.

    `outcome` is OUTCOME_OK, OUTCOME_SKIPPED or the class name of the
    failure. Never a message: a message can quote a reply.
    """

    rung: int
    model: str
    outcome: str


@dataclass(frozen=True)
class Ladder:
    """The rungs one run may use, decided before any request."""

    role: str
    # The length of the role's whole ladder, skipped rungs included.
    total: int
    # (rung number, model), in order. Rung numbers start at 1.
    rungs: tuple[tuple[int, str], ...]
    skipped: tuple[Attempt, ...] = ()


def is_free(model: str, prices: dict[str, ModelPrice]) -> bool:
    """Whether the model is known to cost nothing.

    A model with no price is not known to be free. The gateway publishes no
    rates, so an unpriced model may cost anything.
    """
    price = price_for(model, prices)
    return price is not None and price.input_per_mtok == 0 and price.output_per_mtok == 0


def _find_route(role: str, configured: dict[str, Route]) -> Route:
    routes = effective_routes(configured)
    route = routes.get(role)
    if route is None:
        known = ", ".join(routes) or "none"
        raise RoleError(f"unknown role {printable(repr(role))}; the roles are: {known}")
    return route


def _supplied(checks: Checks, *, schema: bool) -> set[str]:
    supplied = set()
    if schema:
        supplied.add("schema")
    if checks.max_chars is not None:
        supplied.add("max-chars")
    if checks.require_text:
        supplied.add("anchor")
    return supplied


def plan_ladder(
    role: str,
    *,
    configured: dict[str, Route],
    prices: dict[str, ModelPrice],
    checks: Checks,
    schema: bool,
    allow_paid: bool,
) -> Ladder:
    """Decide which rungs a run of `role` may use. Raises RoleError when it cannot run.

    Checked here, before any request: the role exists, the caller supplied
    every check it requires, and at least one of its models may be used.
    """
    route = _find_route(role, configured)
    missing = [
        _CHECK_FLAGS[name] for name in route.require if name not in _supplied(checks, schema=schema)
    ]
    if missing:
        raise RoleError(
            f"role {route.name} requires {' and '.join(missing)}. Without it a wrong answer "
            "from the first model could not be detected."
        )
    rungs: list[tuple[int, str]] = []
    skipped: list[Attempt] = []
    for rung, model in enumerate(route.ladder, start=1):
        if allow_paid or is_free(model, prices):
            rungs.append((rung, model))
        else:
            skipped.append(Attempt(rung, model, OUTCOME_SKIPPED))
    if not rungs:
        raise RoleError(
            f"role {route.name} has no model that is known to be free. "
            "Pass --allow-paid to use its models."
        )
    return Ladder(
        role=route.name, total=len(route.ladder), rungs=tuple(rungs), skipped=tuple(skipped)
    )


def moves_up(error_kind: str | None, status: int | None) -> bool:
    """Whether a failure is one the next model could avoid.

    True for a failed check and for a reply with no usable answer. True for
    a request the gateway failed after its retries, the timeout at the
    gateway's ceiling included, because how long a model takes and what it
    accepts differ by model. False when the gateway refused the key, and
    for everything that is not about the model: a file that could not be
    written, or an error no handler expected.
    """
    if error_kind == "GatewayError":
        return status not in _STOP_STATUS
    return error_kind in _MOVES_UP


def routing_lines(ladder: Ladder, attempts: list[Attempt]) -> list[str]:
    """The receipt lines for a role: the rung that is reported, then every other rung.

    The last attempt that sent a request is the one the rest of the receipt
    describes. Each earlier one, and each skipped one, gets a `tried` line.
    """
    sent = [attempt for attempt in attempts if attempt.outcome != OUTCOME_SKIPPED]
    reported = sent[-1] if sent else None
    place = f"  (rung {reported.rung} of {ladder.total})" if reported is not None else ""
    lines = [f"  role      {ladder.role}{place}"]
    for attempt in attempts:
        if attempt is reported:
            continue
        outcome = (
            "skipped, not known to be free (pass --allow-paid)"
            if attempt.outcome == OUTCOME_SKIPPED
            else attempt.outcome
        )
        lines.append(f"  tried     {printable(attempt.model)}: {outcome}")
    return lines


def with_routing(receipt: str, ladder: Ladder, attempts: list[Attempt]) -> str:
    """A receipt with the role lines placed under its first line."""
    head, _, rest = receipt.partition("\n")
    return "\n".join([head, *routing_lines(ladder, attempts), *([rest] if rest else [])])


def routing_json(ladder: Ladder, attempts: list[Attempt]) -> dict[str, Any]:
    """The fields a role adds to a --json object."""
    sent = [attempt for attempt in attempts if attempt.outcome != OUTCOME_SKIPPED]
    return {
        "role": ladder.role,
        "rung": sent[-1].rung if sent else None,
        "rungs": ladder.total,
        "attempts": [
            {"rung": attempt.rung, "model": attempt.model, "outcome": attempt.outcome}
            for attempt in attempts
        ],
    }


def rung_outcome(rung: RungOutcome) -> str:
    """How one rung of a `map` run ended, from its item counts."""
    if not rung.failed:
        return OUTCOME_OK
    return OUTCOME_PARTIAL if rung.ok else OUTCOME_FAILED


def _map_attempts(
    ladder: Ladder, rungs: list[RungOutcome]
) -> list[tuple[Attempt, RungOutcome | None]]:
    """Every rung of the role's ladder, in ladder order, with what it did when it ran."""
    ran = {rung.number: rung for rung in rungs}
    models = {attempt.rung: attempt.model for attempt in ladder.skipped} | dict(ladder.rungs)
    skipped = {attempt.rung for attempt in ladder.skipped}
    attempts: list[tuple[Attempt, RungOutcome | None]] = []
    for number in sorted(models):
        rung = ran.get(number)
        if rung is not None:
            outcome = rung_outcome(rung)
        else:
            outcome = OUTCOME_SKIPPED if number in skipped else OUTCOME_NOT_USED
        attempts.append((Attempt(number, models[number], outcome), rung))
    return attempts


def map_routing_lines(ladder: Ladder, rungs: list[RungOutcome]) -> list[str]:
    """The receipt lines for a `map` run with a role: the role, then one line per rung."""
    lines = [f"  role      {ladder.role}"]
    for attempt, rung in _map_attempts(ladder, rungs):
        if rung is not None:
            did = f"{rung.items} sent, {rung.ok} ok, {rung.failed} failed"
        elif attempt.outcome == OUTCOME_SKIPPED:
            did = "skipped, not known to be free (pass --allow-paid)"
        else:
            did = "not used"
        lines.append(f"  rung {attempt.rung:<4} {printable(attempt.model)}: {did}")
    return lines


def map_routing_json(ladder: Ladder, rungs: list[RungOutcome]) -> dict[str, Any]:
    """The fields a role adds to the `map --json` object."""
    return {
        "role": ladder.role,
        "rungs": ladder.total,
        "attempts": [
            {
                "rung": attempt.rung,
                "model": attempt.model,
                "outcome": attempt.outcome,
                "items": rung.items if rung is not None else 0,
                "ok": rung.ok if rung is not None else 0,
                "failed": rung.failed if rung is not None else 0,
                "failure_kinds": [
                    {"kind": kind, "count": count}
                    for kind, count in (rung.failures.items() if rung is not None else ())
                ],
            }
            for attempt, rung in _map_attempts(ladder, rungs)
        ],
    }


def map_attempt_rows(rungs: list[RungOutcome]) -> list[tuple[Attempt, dict[str, Any]]]:
    """The outcomes log rows for a `map` run: one per rung that sent a request.

    Counts, not one row per item. `failures` maps each failure name to the
    number of items that ended the rung with it.
    """
    return [
        (
            Attempt(rung.number, rung.model, rung_outcome(rung)),
            {"items": rung.items, "ok": rung.ok, "failed": rung.failed, "failures": rung.failures},
        )
        for rung in rungs
        if rung.requests
    ]


def write_attempt(
    path: Path,
    *,
    command: str,
    role: str,
    attempt: Attempt,
    counts: dict[str, Any] | None = None,
) -> str | None:
    """Append one attempt to the outcomes log. Returns why it was not written, or None.

    `counts` adds the item counts of a `map` rung to the row.

    The row holds no prompt, no answer and no path. The file is opened by
    the rules the usage ledger uses: created private, never through a link,
    and only when it is a regular file. ENMAAS_NO_USAGE_LOG turns it off
    with the ledger.
    """
    if _is_disabled():
        return None
    row = {
        "timestamp": datetime.now(UTC).isoformat(),
        "command": command,
        "role": role,
        "rung": attempt.rung,
        "model": attempt.model[:MAX_TEXT_CHARS],
        "outcome": attempt.outcome[:MAX_TEXT_CHARS],
        **(counts or {}),
    }
    try:
        # The close is inside the guarded region, as in usage.write_event: a
        # buffered write only reaches the disk on close.
        with os.fdopen(_open_for_append(path), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except NotRegularFile:
        return f"{printable(str(path))} is not a regular file"
    except OSError as exc:
        return type(exc).__name__
    return None
