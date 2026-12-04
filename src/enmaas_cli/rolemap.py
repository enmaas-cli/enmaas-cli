"""`map --role`: failed items are sent again, to the same model alone and then to the next.

A run is a list of stages. Each stage sends the items still pending to one
model. The first rung has two stages when the run batches: the groups, then
one request per item for whatever the groups failed. A batched reply that
cannot be split, or that leaves an item out, is a fault of the batch, so
the same model gets each of those items alone before a stronger model
does. Every later rung has one stage, one request per item.

Everything happens inside one invocation. An item that failed and went
back to the caller would cost the caller a turn to resume the run.

The index is append-only, and its readers take the latest row of an item,
so an item sent three times has three rows and the last one decides.
Charge rows are written exactly as a run without a role writes them.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from .budget import TokenBudget
from .client import CallSettings
from .dialect import Dialect, resolve_dialect
from .runner import (
    BudgetName,
    CircuitBreaker,
    MapJob,
    MapOutcome,
    Rung,
    RungOutcome,
    SendResult,
    _outcome,
    _Plan,
    _prepare,
    _RunState,
    _start,
    _warn_thinking_off,
    send_stage,
    spent_tokens,
)

# What a rung records for an item whose failure carries no note. No path
# writes one today; the name keeps the count honest if one ever does.
_UNKNOWN = "Error"


@dataclass(frozen=True)
class _Stage:
    """One pass over the pending items: a rung, its plan and its group size."""

    rung: Rung
    plan: _Plan
    size: int


@dataclass
class _RungStats:
    """What one rung has done so far."""

    rung: Rung
    dialect: Dialect
    # Item id to "ok" or the class name of its failure. The last row wins.
    last: dict[str, str] = field(default_factory=dict)
    requests: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    charged: int = 0
    elapsed: float = 0.0

    def add(self, result: SendResult) -> None:
        self.requests += 1
        self.charged += result.charge
        if result.usage is not None:
            self.input_tokens += result.usage.input_tokens or 0
            self.cached_tokens += result.usage.cached_tokens or 0
            self.output_tokens += result.usage.output_tokens or 0
            self.reasoning_tokens += result.usage.reasoning_tokens or 0
        for row in result.rows:
            item_id = str(row["id"])
            if row["status"] == "ok":
                self.last[item_id] = "ok"
            else:
                note = result.notes.get(item_id)
                self.last[item_id] = note.kind if note is not None else _UNKNOWN

    def outcome(self) -> RungOutcome:
        failures = Counter(kind for kind in self.last.values() if kind != "ok")
        return RungOutcome(
            number=self.rung.number,
            model=self.rung.model,
            dialect=self.dialect,
            items=len(self.last),
            ok=len(self.last) - sum(failures.values()),
            failed=sum(failures.values()),
            failures=dict(sorted(failures.items())),
            requests=self.requests,
            input_tokens=self.input_tokens,
            cached_tokens=self.cached_tokens,
            output_tokens=self.output_tokens,
            reasoning_tokens=self.reasoning_tokens,
            charged=self.charged,
            elapsed=self.elapsed,
        )


def _stages(plan: _Plan) -> list[_Stage]:
    """The passes a run makes, in order.

    `plan` is the first rung's. Each rung gets its own plan, with its own
    model, dialect and reasoning setting, and a tag that puts the rung and
    the model on every item row it writes.
    """
    stages: list[_Stage] = []
    # A request for one item is sent the shared instructions and that item's
    # part, without the line that marks where a batch splits.
    alone = plan.preamble + plan.per_item if plan.batch > 1 else plan.template
    for position, rung in enumerate(plan.job.rungs):
        dialect = resolve_dialect(rung.model, rung.dialect)
        job = replace(plan.job, model=rung.model, thinking=rung.thinking, dialect=rung.dialect)
        rung_plan = replace(
            plan, job=job, dialect=dialect, tag={"model": rung.model, "rung": rung.number}
        )
        if position:
            # The first rung's note was printed when the run was prepared.
            _warn_thinking_off(job, dialect)
        elif plan.batch > 1:
            stages.append(_Stage(rung, rung_plan, plan.batch))
        stages.append(_Stage(rung, replace(rung_plan, template=alone), 1))
    return stages


def _still_pending(
    pending: list[dict[str, Any]], results: list[SendResult]
) -> tuple[list[dict[str, Any]], bool]:
    """The items the next stage should send, and whether any of them failed here.

    An item goes on when it was never sent, because the stage stopped
    first, or when it failed in a way another attempt could avoid. An item
    that failed any other way is finished: a file that cannot be written
    and a refused key fail the same on every model.
    """
    sent: set[str] = set()
    movable: set[str] = set()
    for result in results:
        for row in result.rows:
            item_id = str(row["id"])
            sent.add(item_id)
            note = result.notes.get(item_id)
            if note is not None and note.movable:
                movable.add(item_id)
    left = [item for item in pending if str(item["id"]) not in sent or str(item["id"]) in movable]
    return left, bool(movable)


def _recheck_ceilings(run: _RunState) -> None:
    """Stop the run on a ceiling that was crossed while the breaker held the stop reason.

    The first cause wins while a stage runs, so a request that tripped the
    breaker and crossed a budget recorded only the breaker. Once the
    breaker's stop is lifted, the budget's has to be looked at again, or
    the next stage would send before anything noticed.
    """
    limits: tuple[tuple[BudgetName, TokenBudget | None], ...] = (
        ("per_run", run.budget),
        ("rolling", run.rolling_budget),
    )
    for name, limit in limits:
        if limit is not None and limit.should_abort():
            run.abort_reason = "budget"
            run.tripped_budget = name
            return


def _settle_tally(plan: _Plan, run: _RunState, final: dict[str, dict[str, Any]]) -> None:
    """Count each item once, by its last row.

    While the stages ran, the tally counted every row, so an item that
    failed twice and then passed was two failures and a success. The token
    counts and the charge are left alone: every request was billed.
    """
    failures = [
        (str(item["id"]), str(final[str(item["id"])]["error"]))
        for item in plan.pending
        if str(item["id"]) in final and final[str(item["id"])]["status"] != "ok"
    ]
    run.tally.attempted = len(final)
    run.tally.failed = len(failures)
    run.tally.ok = len(final) - len(failures)
    run.tally.failures = failures


async def _climb(
    client: httpx.AsyncClient, settings: CallSettings, plan: _Plan, run: _RunState
) -> list[RungOutcome]:
    """Run the stages until nothing is pending, a stage stops the run, or none are left."""
    stages = _stages(plan)
    stats: dict[int, _RungStats] = {}
    final: dict[str, dict[str, Any]] = {}
    pending = list(plan.pending)
    for position, stage in enumerate(stages):
        if not pending or run.abort_reason is not None:
            break
        # Each stage judges its own model and send mode. Failures carried
        # over from the stage before would trip it before it had a chance.
        run.breaker = CircuitBreaker()
        rung_stats = stats.setdefault(stage.rung.number, _RungStats(stage.rung, stage.plan.dialect))
        results: list[SendResult] = []
        started = time.monotonic()
        await send_stage(client, settings, stage.plan, run, pending, stage.size, results)
        rung_stats.elapsed += time.monotonic() - started
        for result in results:
            rung_stats.add(result)
            for row in result.rows:
                final[str(row["id"])] = row
        pending, any_movable = _still_pending(pending, results)
        if run.abort_reason == "breaker" and position < len(stages) - 1 and any_movable:
            # The stage is failing, and in a way the next one could avoid.
            # What it did not send goes on with what it failed, so a model
            # that fails everything is not asked hundreds more times.
            run.abort_reason = None
            _recheck_ceilings(run)
    _settle_tally(plan, run, final)
    # A rung that was stopped before any reply has nothing to report.
    return [rung_stats.outcome() for rung_stats in stats.values() if rung_stats.requests]


async def run_role_job(
    client: httpx.AsyncClient, settings: CallSettings, job: MapJob
) -> MapOutcome:
    """Set up a map run with a role, send its items and report the outcome."""
    plan = _prepare(job)
    prior_spend = spent_tokens(job.outdir) if job.resume else 0
    run = _start(job, settings.key, prior_spend)
    started = time.monotonic()
    rungs = await _climb(client, settings, plan, run)
    outcome = _outcome(plan, run, prior_spend, time.monotonic() - started)
    outcome.rungs = rungs
    return outcome
