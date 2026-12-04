"""`map --role`: a failed item is sent again, alone and then to the next model, in one run."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from enmaas_cli.cli import main
from enmaas_cli.outputs import write_output
from enmaas_cli.runner import resume_skips, spent_tokens

KEY = "sk-maprole-test-key-0000"
FLASH = "rits/deepseek-ai/DeepSeek-V4.1-Flash-1017"
GLM = "rits/zai-org/glm-5-3"
PAID = "gpt-6-sol"

CONFIG = f"""
[routes.verdict]
ladder = ["{FLASH}", "{GLM}"]
require = ["anchor"]

[routes.mixed]
ladder = ["{FLASH}", "{PAID}"]
require = ["anchor"]

[routes.costly]
ladder = ["{PAID}"]
"""

SINGLE = "TEXT: {text}"
BATCHED = "Classify.\n===PER ITEM===\nTEXT: {text}\n"
GOOD = "VERDICT: CLEAN"
BAD = "looks fine"
VERDICT = ["--require-text", "VERDICT:"]

# What the fake gateway is asked: the model, the item id, and whether the
# request was a batch. It answers with text, with a response that fails the
# whole request, or with None to leave the item out of a batched reply.
Answer = Callable[[str, str, bool], "str | httpx.Response | None"]

_BATCH_ITEM = re.compile(r"=== ITEM (\S+) ===\nTEXT: \S+")
_SINGLE_ITEM = re.compile(r"TEXT: (\S+)")


def reply(text: str, stop: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"finish_reason": stop, "message": {"content": text}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        },
    )


class Gateway:
    """A fake gateway that answers per model and item, and records every request."""

    def __init__(self, answer: Answer) -> None:
        self.answer = answer
        # (model, item ids, batched), one per request.
        self.calls: list[tuple[str, list[str], bool]] = []
        self.paths: list[str] = []
        self.prompts: list[str] = []

    def sent(self, model: str, *, batched: bool | None = None) -> list[list[str]]:
        return [
            ids
            for called, ids, was_batched in self.calls
            if called == model and batched in (None, was_batched)
        ]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body["model"]
        prompt = body["messages"][-1]["content"]
        self.paths.append(request.url.path)
        self.prompts.append(prompt)
        ids = _BATCH_ITEM.findall(prompt)
        if not ids:
            item_id = _SINGLE_ITEM.search(prompt)
            assert item_id is not None
            self.calls.append((model, [item_id.group(1)], False))
            answer = self.answer(model, item_id.group(1), False)
            return answer if isinstance(answer, httpx.Response) else reply(answer or "")
        self.calls.append((model, ids, True))
        parts: list[str] = []
        for item_id in ids:
            answer = self.answer(model, item_id, True)
            if isinstance(answer, httpx.Response):
                return answer
            if answer is not None:
                parts.append(f"=== ANSWER {item_id} ===\n{answer}\n")
        return reply("".join(parts))


class Run:
    """One `map --role` invocation in a private home, with its files."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path
        self.monkeypatch = monkeypatch
        self.state = tmp_path / "state" / "enmaas" / "runs"
        self.outdir = tmp_path / "out"
        self.config = tmp_path / "config.toml"
        self.config.write_text(CONFIG, encoding="utf-8")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
        monkeypatch.setenv("ENMAAS_KEY", KEY)
        monkeypatch.setenv("ENMAAS_BASE_URL", "https://gw.example.test")
        monkeypatch.delenv("ENMAAS_NO_USAGE_LOG", raising=False)
        # Kept from before the first patch, so a second run in one test
        # reaches its own gateway and not the first one.
        self.real_client = httpx.AsyncClient

    def map(
        self,
        gateway: Gateway,
        *extra: str,
        ids: list[str] | None = None,
        template: str = SINGLE,
        role: str | None = "verdict",
    ) -> int:
        items = self.root / "items.jsonl"
        items.write_text(
            "".join(json.dumps({"id": i, "text": i}) + "\n" for i in ids or ["a", "b", "c"]),
            encoding="utf-8",
        )
        template_file = self.root / "template.txt"
        template_file.write_text(template, encoding="utf-8")
        self.monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda *a, **kw: self.real_client(transport=httpx.MockTransport(gateway)),
        )
        argv = ["--config", str(self.config), "map", "--items", str(items)]
        argv += ["--template", str(template_file), "--outdir", str(self.outdir)]
        argv += ["--retries", "0", "--concurrency", "1"]
        argv += ["--role", role] if role is not None else []
        return main([*argv, *extra])

    def rows(self, name: str) -> list[dict[str, Any]]:
        path = self.state / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def index(self) -> list[dict[str, Any]]:
        text = (self.outdir / "results.jsonl").read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines()]

    def item_rows(self, item_id: str) -> list[tuple[str, int, str]]:
        return [
            (row["model"], row["rung"], row["status"])
            for row in self.index()
            if row.get("id") == item_id
        ]


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Run:
    return Run(tmp_path, monkeypatch)


def masked(text: str, run: Run) -> str:
    text = text.replace(str(run.root), "<TMP>")
    return re.sub(r"elapsed   \d+\.\d+s", "elapsed   <ELAPSED>", text)


def only_glm_passes(*failing: str) -> Answer:
    """Flash fails the named items, or every item when none is named. GLM passes all."""

    def answer(model: str, item_id: str, batched: bool) -> str:
        if model == FLASH and (not failing or item_id in failing):
            return BAD
        return GOOD

    return answer


# Every item passes on the first model


def test_items_that_pass_on_the_first_rung_never_reach_the_second(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(lambda model, item_id, batched: GOOD)
    assert run.map(gateway, *VERDICT) == 0
    assert gateway.sent(FLASH) == [["a"], ["b"], ["c"]]
    assert gateway.sent(GLM) == []
    assert masked(capsys.readouterr().out, run) == (
        "enmaas map ok\n"
        "  role      verdict\n"
        f"  rung 1    {FLASH}: 3 sent, 3 ok, 0 failed\n"
        f"  rung 2    {GLM}: not used\n"
        "  batch     1  (default: template has no ===PER ITEM===)\n"
        "  items     3 total: 3 attempted, 3 ok, 0 failed, 0 skipped\n"
        "  outdir    <TMP>/out\n"
        "  index     <TMP>/out/results.jsonl\n"
        "  tokens    in 15   out 6\n"
        "  elapsed   <ELAPSED>\n"
    )
    assert run.item_rows("a") == [(FLASH, 1, "ok")]


# A failed item moves up


def test_a_failed_item_is_answered_by_the_next_model_in_the_same_run(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(only_glm_passes("b"))
    assert run.map(gateway, *VERDICT) == 0
    assert gateway.sent(FLASH) == [["a"], ["b"], ["c"]]
    assert gateway.sent(GLM) == [["b"]]
    out = masked(capsys.readouterr().out, run)
    assert out.startswith(
        "enmaas map ok\n"
        "  role      verdict\n"
        f"  rung 1    {FLASH}: 3 sent, 2 ok, 1 failed\n"
        f"  rung 2    {GLM}: 1 sent, 1 ok, 0 failed\n"
    )
    # Counted once, by its last row: the item passed.
    assert "  items     3 total: 3 attempted, 3 ok, 0 failed, 0 skipped\n" in out
    assert "failure" not in out
    assert run.item_rows("b") == [(FLASH, 1, "error"), (GLM, 2, "ok")]
    assert (run.outdir / "b.md").read_text(encoding="utf-8") == GOOD


@pytest.mark.parametrize(
    "first",
    [
        BAD,
        "",
        httpx.Response(500, text="down"),
        httpx.Response(504, text="slow"),
        httpx.Response(404, text="no such model"),
        httpx.Response(200, text="<html>"),
        reply("VERDICT: CL", stop="length"),
    ],
)
def test_each_kind_of_failure_another_model_could_avoid_moves_up(
    run: Run, capsys: pytest.CaptureFixture[str], first: str | httpx.Response
) -> None:
    gateway = Gateway(lambda model, item_id, batched: first if model == FLASH else GOOD)
    assert run.map(gateway, *VERDICT, ids=["a"]) == 0
    assert gateway.sent(GLM) == [["a"]]
    capsys.readouterr()


def test_an_item_every_model_fails_is_one_failure_with_the_last_error(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(model: str, item_id: str, batched: bool) -> str | httpx.Response:
        if item_id != "b":
            return GOOD
        return BAD if model == FLASH else httpx.Response(500, text="glm is down")

    gateway = Gateway(answer)
    assert run.map(gateway, *VERDICT) == 2
    out = masked(capsys.readouterr().out, run)
    assert "  items     3 total: 3 attempted, 2 ok, 1 failed, 0 skipped\n" in out
    assert out.count("  failure   ") == 1
    assert "  failure   b  500: glm is down" in out
    assert not (run.outdir / "b.md").exists()
    assert run.item_rows("b") == [(FLASH, 1, "error"), (GLM, 2, "error")]


# A failure no other model could avoid is final


def test_an_answer_file_that_cannot_be_written_is_not_sent_again(
    run: Run, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def write(path: Path, text: str) -> None:
        if path.name == "b.md":
            raise OSError("disk full")
        write_output(path, text)

    monkeypatch.setattr("enmaas_cli.runner.write_output", write)
    gateway = Gateway(lambda model, item_id, batched: GOOD)
    assert run.map(gateway, *VERDICT) == 2
    assert gateway.sent(GLM) == []
    assert "  failure   b  disk full" in capsys.readouterr().out


def test_a_refused_key_stops_the_run_and_no_other_model_is_asked(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(lambda model, item_id, batched: httpx.Response(401, text="bad key"))
    ids = [f"i{n:02}" for n in range(30)]
    assert run.map(gateway, *VERDICT, ids=ids) == 3
    # The breaker stops the first rung after six, and nothing it failed
    # could go differently on another model.
    assert len(gateway.sent(FLASH)) == 6
    assert gateway.sent(GLM) == []
    out = capsys.readouterr().out
    assert out.startswith("enmaas map ABORTED (too many failures)\n")
    assert "            24 not attempted\n" in out


# Batches


def test_an_item_a_batched_reply_leaves_out_is_sent_alone_to_the_same_model(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(model: str, item_id: str, batched: bool) -> str | None:
        return None if batched and item_id == "b" else GOOD

    gateway = Gateway(answer)
    assert run.map(gateway, *VERDICT, template=BATCHED) == 0
    assert gateway.sent(FLASH, batched=True) == [["a", "b", "c"]]
    assert gateway.sent(FLASH, batched=False) == [["b"]]
    assert gateway.sent(GLM) == []
    out = capsys.readouterr().out
    # One rung, and the item is counted by its last row on it.
    assert f"  rung 1    {FLASH}: 3 sent, 3 ok, 0 failed\n" in out
    assert run.item_rows("b") == [(FLASH, 1, "error"), (FLASH, 1, "ok")]


def test_a_batch_that_fails_whole_is_sent_again_one_item_at_a_time(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(model: str, item_id: str, batched: bool) -> str | httpx.Response:
        return httpx.Response(500, text="down") if batched else GOOD

    gateway = Gateway(answer)
    assert run.map(gateway, *VERDICT, template=BATCHED) == 0
    assert gateway.sent(FLASH, batched=False) == [["a"], ["b"], ["c"]]
    assert gateway.sent(GLM) == []
    capsys.readouterr()


def test_an_item_that_fails_in_a_batch_and_alone_moves_to_the_next_model_alone(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(only_glm_passes("b"))
    assert run.map(gateway, *VERDICT, template=BATCHED) == 0
    assert gateway.sent(FLASH, batched=True) == [["a", "b", "c"]]
    assert gateway.sent(FLASH, batched=False) == [["b"]]
    # Never batched above the first rung.
    assert gateway.sent(GLM, batched=True) == []
    assert gateway.sent(GLM, batched=False) == [["b"]]
    assert run.item_rows("b") == [(FLASH, 1, "error"), (FLASH, 1, "error"), (GLM, 2, "ok")]
    # An item sent alone gets the shared instructions and its own part,
    # without the line that marks where a batch splits.
    assert gateway.prompts[1:] == ["Classify.\nTEXT: b\n"] * 2
    capsys.readouterr()


# The circuit breaker


def test_a_rung_that_fails_everything_hands_its_unsent_items_to_the_next(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(only_glm_passes())
    ids = [f"i{n:02}" for n in range(30)]
    assert run.map(gateway, *VERDICT, ids=ids) == 0
    # Six failures in a row stop the rung. The other 24 were never sent to it.
    assert len(gateway.sent(FLASH)) == 6
    assert len(gateway.sent(GLM)) == 30
    out = capsys.readouterr().out
    assert out.startswith("enmaas map ok\n")
    assert f"  rung 1    {FLASH}: 6 sent, 0 ok, 6 failed\n" in out
    assert f"  rung 2    {GLM}: 30 sent, 30 ok, 0 failed\n" in out
    assert "  items     30 total: 30 attempted, 30 ok, 0 failed, 0 skipped\n" in out


def test_a_breaker_trip_on_the_last_rung_stops_the_run(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(lambda model, item_id, batched: BAD)
    ids = [f"i{n:02}" for n in range(30)]
    assert run.map(gateway, *VERDICT, ids=ids) == 3
    assert len(gateway.sent(FLASH)) == 6
    assert len(gateway.sent(GLM)) == 6
    out = capsys.readouterr().out
    assert out.startswith("enmaas map ABORTED (too many failures)\n")
    assert "  items     30 total: 6 attempted, 0 ok, 6 failed, 0 skipped\n" in out
    assert "            24 not attempted\n" in out


# Spend


def test_a_rung_not_known_to_be_free_is_skipped(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(lambda model, item_id, batched: BAD if model == FLASH else GOOD)
    assert run.map(gateway, *VERDICT, role="mixed", ids=["a"]) == 2
    assert gateway.sent(PAID) == []
    out = capsys.readouterr().out
    assert f"  rung 2    {PAID}: skipped, not known to be free (pass --allow-paid)\n" in out


def test_allow_paid_uses_the_paid_rung(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    gateway = Gateway(lambda model, item_id, batched: BAD if model == FLASH else GOOD)
    assert run.map(gateway, *VERDICT, "--allow-paid", role="mixed", ids=["a"]) == 0
    assert gateway.sent(PAID) == [["a"]]
    capsys.readouterr()


def test_a_token_budget_crossed_on_one_rung_stops_before_the_next(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(only_glm_passes())
    # Each request costs 7. The third crosses 20.
    assert run.map(gateway, *VERDICT, "--token-budget", "20") == 3
    assert len(gateway.sent(FLASH)) == 3
    assert gateway.sent(GLM) == []
    out = capsys.readouterr().out
    assert out.startswith("enmaas map stopped on budget\n")
    assert "  budget    21 of 20 tokens, this run  <-- stopped here\n" in out


def test_a_budget_crossed_by_the_request_that_trips_the_breaker_still_stops_the_run(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    """The breaker's stop is lifted to move up. The budget's must not be lost with it."""
    gateway = Gateway(only_glm_passes())
    ids = [f"i{n:02}" for n in range(30)]
    # Six requests at 7 each: the sixth trips the breaker and reaches 42.
    assert run.map(gateway, *VERDICT, "--token-budget", "42", ids=ids) == 3
    assert len(gateway.sent(FLASH)) == 6
    assert gateway.sent(GLM) == []
    assert capsys.readouterr().out.startswith("enmaas map stopped on budget\n")


# The ledger, the index and the outcomes log agree


def test_each_model_has_its_own_event_and_the_charges_add_up(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(only_glm_passes("b"))
    assert run.map(gateway, *VERDICT, "--json") == 0
    result = json.loads(capsys.readouterr().out)
    events = run.rows("usage.jsonl")
    assert [
        (e["model"], e["items_total"], e["items_ok"], e["items_failed"], e["charge"])
        for e in events
    ] == [(FLASH, 3, 2, 1, 21), (GLM, 1, 1, 0, 7)]
    assert [(e["status"], e["error_kind"]) for e in events] == [
        ("ok", "PartialFailure"),
        ("ok", None),
    ]
    # Today's row format: nothing about the role reaches the ledger a budget reads.
    for event in events:
        assert not {"role", "rung", "outcome"} & set(event)
    charge_rows = [row["charge"] for row in run.index() if row.get("type") == "request"]
    assert sum(charge_rows) == sum(e["charge"] for e in events) == 28
    assert spent_tokens(run.outdir) == 28
    assert result["tokens"] == {"input": 20, "output": 8}
    assert sum(e["input_tokens"] for e in events) == 20


def test_the_outcomes_log_has_one_row_per_rung_with_counts(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(only_glm_passes("b", "c"))
    assert run.map(gateway, *VERDICT) == 0
    rows = run.rows("routing.jsonl")
    assert [{k: v for k, v in row.items() if k != "timestamp"} for row in rows] == [
        {
            "command": "map",
            "role": "verdict",
            "rung": 1,
            "model": FLASH,
            "outcome": "partial",
            "items": 3,
            "ok": 1,
            "failed": 2,
            "failures": {"MissingTextError": 2},
        },
        {
            "command": "map",
            "role": "verdict",
            "rung": 2,
            "model": GLM,
            "outcome": "ok",
            "items": 2,
            "ok": 2,
            "failed": 0,
            "failures": {},
        },
    ]
    capsys.readouterr()


def test_the_open_run_record_is_removed_when_the_run_ends(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.map(Gateway(only_glm_passes("b")), *VERDICT) == 0
    records = run.state / "open-runs.jsonl"
    assert not records.exists() or records.read_text(encoding="utf-8").strip() == ""
    capsys.readouterr()


def test_json_adds_the_role_fields_to_the_map_object(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(lambda model, item_id, batched: BAD if item_id == "b" else GOOD)
    assert run.map(gateway, *VERDICT, "--json", role="mixed") == 2
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "partial"
    assert result["model"] is None
    assert (result["ok"], result["failed"], result["attempted"]) == (2, 1, 3)
    assert result["role"] == "mixed"
    assert result["rungs"] == 2
    assert result["attempts"] == [
        {
            "rung": 1,
            "model": FLASH,
            "outcome": "partial",
            "items": 3,
            "ok": 2,
            "failed": 1,
            "failure_kinds": [{"kind": "MissingTextError", "count": 1}],
        },
        {
            "rung": 2,
            "model": PAID,
            "outcome": "skipped-paid",
            "items": 0,
            "ok": 0,
            "failed": 0,
            "failure_kinds": [],
        },
    ]


# Resume


def test_resume_sends_only_the_failed_item_and_starts_it_at_the_first_rung(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    first = Gateway(lambda model, item_id, batched: BAD if item_id == "b" else GOOD)
    assert run.map(first, *VERDICT) == 2
    # The rows a role adds keys to are read as before.
    assert resume_skips(run.outdir) == {"a", "c"}
    assert spent_tokens(run.outdir) == 28

    second = Gateway(only_glm_passes("b"))
    assert run.map(second, *VERDICT, "--resume") == 0
    assert second.sent(FLASH) == [["b"]]
    assert second.sent(GLM) == [["b"]]
    out = capsys.readouterr().out
    assert "  items     3 total: 1 attempted, 1 ok, 0 failed, 2 skipped\n" in out
    assert resume_skips(run.outdir) == {"a", "b", "c"}
    assert spent_tokens(run.outdir) == 42


def test_a_stop_during_the_second_rung_keeps_what_the_first_recorded(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    def answer(model: str, item_id: str, batched: bool) -> str:
        if model == GLM:
            raise asyncio.CancelledError
        return BAD if item_id == "b" else GOOD

    gateway = Gateway(answer)
    assert run.map(gateway, *VERDICT) == 3
    out = capsys.readouterr().out
    assert out.startswith("enmaas map interrupted\n")
    assert "  items     3 total: 3 attempted, 2 ok, 1 failed, 0 skipped\n" in out
    # The second rung was stopped before any reply, so it has nothing to report.
    assert f"  rung 2    {GLM}: not used\n" in out
    events = run.rows("usage.jsonl")
    assert [(e["model"], e["charge"], e["error_kind"]) for e in events] == [
        (FLASH, 21, "Interrupted")
    ]
    # A resume finishes the item.
    assert run.map(Gateway(only_glm_passes("b")), *VERDICT, "--resume") == 0
    assert resume_skips(run.outdir) == {"a", "b", "c"}
    capsys.readouterr()


# Each rung is sent the way its own model needs


def test_each_rung_gets_its_own_dialect(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    run.config.write_text(
        CONFIG + f'\n[dialect_overrides]\n"{PAID}" = "anthropic"\n', encoding="utf-8"
    )
    anthropic = httpx.Response(
        200,
        json={
            "content": [{"type": "text", "text": GOOD}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 5, "output_tokens": 2},
        },
    )
    gateway = Gateway(lambda model, item_id, batched: BAD if model == FLASH else anthropic)
    assert run.map(gateway, *VERDICT, "--allow-paid", role="mixed", ids=["a"]) == 0
    assert gateway.paths == ["/v1/chat/completions", "/v1/messages"]
    assert [e["dialect"] for e in run.rows("usage.jsonl")] == ["openai", "anthropic"]
    capsys.readouterr()


# Refused before any request


@pytest.mark.parametrize(
    ("role", "extra", "message"),
    [
        ("nope", VERDICT, "unknown role 'nope'; the roles are: costly, mixed, review-code"),
        ("verdict", [], "role verdict requires --require-text."),
        ("costly", [], "no model that is known to be free. Pass --allow-paid"),
        (None, ["--allow-paid"], "--allow-paid needs --role"),
    ],
)
def test_a_run_that_cannot_start_sends_nothing(
    run: Run,
    capsys: pytest.CaptureFixture[str],
    role: str | None,
    extra: list[str],
    message: str,
) -> None:
    gateway = Gateway(lambda model, item_id, batched: GOOD)
    assert run.map(gateway, *extra, role=role) == 1
    assert gateway.calls == []
    assert message in capsys.readouterr().err
    assert not run.outdir.exists()
    assert run.rows("usage.jsonl") == []
    assert run.rows("open-runs.jsonl") == []


def test_role_and_model_together_are_refused(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        run.map(Gateway(lambda model, item_id, batched: GOOD), *VERDICT, "-m", GLM)
    assert caught.value.code == 1
    assert "not allowed with argument" in capsys.readouterr().err


# The command without a role is unchanged


def test_without_a_role_a_failed_item_stays_failed_and_rows_keep_their_keys(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway(lambda model, item_id, batched: BAD if item_id == "b" else GOOD)
    assert run.map(gateway, *VERDICT, "-m", FLASH, role=None) == 2
    assert gateway.sent(FLASH) == [["a"], ["b"], ["c"]]
    out = capsys.readouterr().out
    assert f"  model     {FLASH}\n" in out
    assert "  role  " not in out
    for row in run.index():
        assert not {"model", "rung"} & set(row)
    assert len(run.rows("usage.jsonl")) == 1
    assert run.rows("routing.jsonl") == []


def test_requests_sent_side_by_side_end_with_the_same_counts(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = [f"i{n:02}" for n in range(40)]
    failing = ids[::4]
    gateway = Gateway(only_glm_passes(*failing))
    assert run.map(gateway, *VERDICT, "--concurrency", "8", "--json", ids=ids) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["ok"], result["failed"], result["attempted"]) == (40, 0, 40)
    assert sorted(i for [i] in gateway.sent(GLM)) == failing
    events = run.rows("usage.jsonl")
    charge_rows = [row["charge"] for row in run.index() if row.get("type") == "request"]
    assert sum(charge_rows) == sum(e["charge"] for e in events) == 7 * 50
