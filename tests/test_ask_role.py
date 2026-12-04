"""`ask --role`: the role's models are tried in order, inside one command."""

from __future__ import annotations

import asyncio
import json
import re
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from enmaas_cli.cli import main
from enmaas_cli.routing import moves_up

KEY = "sk-role-test-key-0000"
FLASH = "rits/deepseek-ai/DeepSeek-V4.1-Flash-1017"
GLM = "rits/zai-org/glm-5-3"
PAID = "gpt-6-sol"

Handler = Callable[[httpx.Request], httpx.Response]

# Two free models, and a marker the answer must hold.
CONFIG = f"""
[routes.verdict]
ladder = ["{FLASH}", "{GLM}"]
require = ["anchor"]

[routes.extract]
ladder = ["{FLASH}", "{GLM}"]
require = ["schema"]

[routes.short]
ladder = ["{FLASH}", "{GLM}"]
require = ["max-chars"]

[routes.mixed]
ladder = ["{FLASH}", "{PAID}"]
require = ["anchor"]

[routes.costly]
ladder = ["{PAID}"]
"""


def reply(text: str, stop: str = "stop", tokens: tuple[int, int] = (5, 2)) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"finish_reason": stop, "message": {"content": text}}],
            "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]},
        },
    )


class Gateway:
    """A fake gateway that answers by model and records every request."""

    def __init__(self, answers: dict[str, httpx.Response | Handler]) -> None:
        self.answers = answers
        self.requests: list[httpx.Request] = []

    @property
    def models(self) -> list[str]:
        return [json.loads(request.content)["model"] for request in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers[json.loads(request.content)["model"]]
        return answer(request) if callable(answer) else answer


class Run:
    """One `ask --role` invocation in a private home, with its files."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path
        self.monkeypatch = monkeypatch
        self.state = tmp_path / "state" / "enmaas" / "runs"
        self.output = tmp_path / "answer.md"
        self.config = tmp_path / "config.toml"
        self.config.write_text(CONFIG, encoding="utf-8")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
        monkeypatch.setenv("ENMAAS_KEY", KEY)
        monkeypatch.setenv("ENMAAS_BASE_URL", "https://gw.example.test")
        monkeypatch.delenv("ENMAAS_NO_USAGE_LOG", raising=False)

    def ask(self, gateway: Gateway, role: str, *extra: str) -> int:
        real_client = httpx.AsyncClient
        self.monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda *a, **kw: real_client(transport=httpx.MockTransport(gateway)),
        )
        argv = ["--config", str(self.config), "ask", "--role", role, "-p", "hi"]
        argv += ["--retries", "0", "-o", str(self.output), *extra]
        return main(argv)

    def rows(self, name: str) -> list[dict[str, Any]]:
        path = self.state / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def outcomes(self) -> list[tuple[int, str, str]]:
        return [(row["rung"], row["model"], row["outcome"]) for row in self.rows("routing.jsonl")]


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Run:
    return Run(tmp_path, monkeypatch)


def masked(text: str, run: Run) -> str:
    text = text.replace(str(run.root), "<TMP>")
    return re.sub(r"elapsed   \d+\.\d+s", "elapsed   <ELAPSED>", text)


VERDICT = ["--require-text", "VERDICT:"]


# The first model answers


def test_a_first_rung_that_passes_sends_one_request(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({FLASH: reply("VERDICT: CLEAN")})
    assert run.ask(gateway, "verdict", *VERDICT) == 0
    assert gateway.models == [FLASH]
    captured = capsys.readouterr()
    assert masked(captured.out, run) == (
        "enmaas ask ok\n"
        "  role      verdict  (rung 1 of 2)\n"
        f"  model     {FLASH}  (openai dialect)\n"
        "  output    <TMP>/answer.md  (14 B)\n"
        "  tokens    in 5   out 2\n"
        "  elapsed   <ELAPSED>\n"
        "  preview   VERDICT: CLEAN\n"
    )
    assert captured.err == ""
    assert run.outcomes() == [(1, FLASH, "ok")]
    assert [row["model"] for row in run.rows("usage.jsonl")] == [FLASH]


def test_a_pinned_role_from_the_package_runs_its_one_model(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({GLM: reply("no defects")})
    assert run.ask(gateway, "review-code") == 0
    assert gateway.models == [GLM]
    assert "  role      review-code  (rung 1 of 1)\n" in capsys.readouterr().out


def test_a_pinned_role_fails_an_empty_answer(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    """Without a role an empty answer is kept as an empty file. Under one it fails."""
    assert run.ask(Gateway({GLM: reply("")}), "review-code") == 1
    assert "  error     answer is empty" in capsys.readouterr().err
    assert run.outcomes() == [(1, GLM, "EmptyAnswerError")]


def test_a_pinned_role_that_fails_has_no_other_model_to_try(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({GLM: reply("partial", stop="length")})
    assert run.ask(gateway, "review-code") == 1
    assert gateway.models == [GLM]
    captured = capsys.readouterr()
    assert "  role      review-code  (rung 1 of 1)\n" in captured.err
    assert "tried" not in captured.err
    assert "cut short at the token limit (length)" in captured.err
    assert run.outcomes() == [(1, GLM, "TruncatedAnswerError")]


# A failure the next model could avoid moves up


def _schema(run: Run) -> list[str]:
    path = run.root / "schema.json"
    path.write_text(json.dumps({"type": "object", "required": ["answer"]}), encoding="utf-8")
    return ["--schema", str(path)]


@pytest.mark.parametrize(
    ("role", "first", "good", "flags", "kind"),
    [
        ("verdict", reply("looks fine"), "VERDICT: CLEAN", "verdict", "MissingTextError"),
        ("extract", reply("not json"), '{"answer": "y"}', "schema", "ValidationError"),
        ("extract", reply('{"other": 1}'), '{"answer": "y"}', "schema", "ValidationError"),
        ("short", reply("x" * 11), "short", "short", "AnswerTooLongError"),
        (
            "verdict",
            reply("VERDICT: CL", stop="length"),
            "VERDICT: CLEAN",
            "verdict",
            "TruncatedAnswerError",
        ),
        ("verdict", reply("", stop="length"), "VERDICT: CLEAN", "verdict", "EmptyResponseError"),
        ("verdict", reply(""), "VERDICT: CLEAN", "verdict", "EmptyAnswerError"),
        ("verdict", reply(" \n "), "VERDICT: CLEAN", "verdict", "EmptyAnswerError"),
        (
            "verdict",
            httpx.Response(200, text="<html>not json</html>"),
            "VERDICT: CLEAN",
            "verdict",
            "BadReplyError",
        ),
        (
            "verdict",
            httpx.Response(200, json={"usage": {}}),
            "VERDICT: CLEAN",
            "verdict",
            "BadReplyError",
        ),
        ("verdict", httpx.Response(500, text="down"), "VERDICT: CLEAN", "verdict", "GatewayError"),
        ("verdict", httpx.Response(504, text="slow"), "VERDICT: CLEAN", "verdict", "GatewayError"),
        ("verdict", httpx.Response(429, text="busy"), "VERDICT: CLEAN", "verdict", "GatewayError"),
        (
            "verdict",
            httpx.Response(404, text="no such model"),
            "VERDICT: CLEAN",
            "verdict",
            "GatewayError",
        ),
        (
            "verdict",
            httpx.Response(400, text="prompt is too long for this model"),
            "VERDICT: CLEAN",
            "verdict",
            "GatewayError",
        ),
    ],
)
def test_a_failed_first_rung_is_answered_by_the_second(
    run: Run,
    capsys: pytest.CaptureFixture[str],
    role: str,
    first: httpx.Response,
    good: str,
    flags: str,
    kind: str,
) -> None:
    extra = {
        "verdict": VERDICT,
        "schema": _schema(run),
        "short": ["--max-answer-chars", "10"],
    }[flags]
    gateway = Gateway({FLASH: first, GLM: reply(good)})
    assert run.ask(gateway, role, *extra) == 0
    assert gateway.models == [FLASH, GLM]
    captured = capsys.readouterr()
    assert captured.out.startswith(
        f"enmaas ask ok\n  role      {role}  (rung 2 of 2)\n  tried     {FLASH}: {kind}\n"
        f"  model     {GLM}  (openai dialect)\n"
    )
    assert captured.err == ""
    # Only the answer that passed is at the output path.
    assert run.output.read_text(encoding="utf-8") == good
    assert run.outcomes() == [(1, FLASH, kind), (2, GLM, "ok")]


def test_a_transport_error_moves_up(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    gateway = Gateway({FLASH: refuse, GLM: reply("VERDICT: CLEAN")})
    assert run.ask(gateway, "verdict", *VERDICT) == 0
    assert gateway.models == [FLASH, GLM]
    assert run.outcomes() == [(1, FLASH, "GatewayError"), (2, GLM, "ok")]


def test_each_rung_has_its_own_ledger_event_with_its_own_charge(run: Run) -> None:
    gateway = Gateway(
        {FLASH: reply("looks fine", tokens=(100, 20)), GLM: reply("VERDICT: X", tokens=(7, 3))}
    )
    assert run.ask(gateway, "verdict", *VERDICT) == 0
    events = run.rows("usage.jsonl")
    assert [(e["model"], e["status"], e["error_kind"], e["charge"]) for e in events] == [
        (FLASH, "error", "MissingTextError", 120),
        (GLM, "ok", None, 10),
    ]
    # Today's row format: nothing about the role reaches the ledger a budget reads.
    for event in events:
        assert not {"role", "rung", "outcome"} & set(event)


# Every model fails


def test_when_every_rung_fails_the_last_failure_is_the_result(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({FLASH: reply("first try"), GLM: reply("second try")})
    assert run.ask(gateway, "verdict", *VERDICT) == 1
    assert gateway.models == [FLASH, GLM]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert masked(captured.err, run) == (
        "enmaas ask FAILED\n"
        "  role      verdict  (rung 2 of 2)\n"
        f"  tried     {FLASH}: MissingTextError\n"
        f"  model     {GLM}  (openai dialect)\n"
        "  output    <TMP>/answer.md\n"
        "  error     answer does not contain the required text 'VERDICT:'\n"
    )
    # The last rung's answer is kept for inspection. The first rung's never
    # reached the output path.
    assert run.output.read_text(encoding="utf-8") == "second try"
    assert run.outcomes() == [(1, FLASH, "MissingTextError"), (2, GLM, "MissingTextError")]
    assert [row["status"] for row in run.rows("usage.jsonl")] == ["error", "error"]


def test_a_failed_check_then_a_gateway_failure_leaves_no_answer_file(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({FLASH: reply("first try"), GLM: httpx.Response(500, text="down")})
    assert run.ask(gateway, "verdict", *VERDICT) == 1
    assert not run.output.exists()
    assert "  error     500: down" in capsys.readouterr().err


# A failure no other model could avoid stops the ladder


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_stops_on_the_rung_it_hit(
    run: Run, capsys: pytest.CaptureFixture[str], status: int
) -> None:
    gateway = Gateway({FLASH: httpx.Response(status, text="bad key"), GLM: reply("VERDICT: X")})
    assert run.ask(gateway, "verdict", *VERDICT) == 1
    assert gateway.models == [FLASH]
    captured = capsys.readouterr()
    assert "  role      verdict  (rung 1 of 2)\n" in captured.err
    assert f"  error     {status}: bad key" in captured.err
    assert run.outcomes() == [(1, FLASH, "GatewayError")]


def test_a_file_that_cannot_be_written_stops_the_ladder(
    run: Run, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def write(path: Path, text: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("enmaas_cli.ask.write_output", write)
    gateway = Gateway({FLASH: reply("VERDICT: X"), GLM: reply("VERDICT: X")})
    assert run.ask(gateway, "verdict", *VERDICT) == 1
    assert gateway.models == [FLASH]
    assert run.outcomes() == [(1, FLASH, "OSError")]
    capsys.readouterr()


@pytest.mark.parametrize(
    ("kind", "status", "expected"),
    [
        ("ValidationError", None, True),
        ("TruncatedAnswerError", None, True),
        ("EmptyAnswerError", None, True),
        ("AnswerTooLongError", None, True),
        ("MissingTextError", None, True),
        ("EmptyResponseError", None, True),
        ("BadReplyError", None, True),
        ("GatewayError", None, True),
        ("GatewayError", 400, True),
        ("GatewayError", 404, True),
        ("GatewayError", 429, True),
        ("GatewayError", 500, True),
        ("GatewayError", 504, True),
        ("GatewayError", 401, False),
        ("GatewayError", 403, False),
        ("OSError", None, False),
        ("RuntimeError", None, False),
        (None, None, False),
    ],
)
def test_which_failures_move_up(kind: str | None, status: int | None, expected: bool) -> None:
    assert moves_up(kind, status) is expected


# Spend


def test_a_rung_not_known_to_be_free_is_skipped(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({FLASH: reply("looks fine"), PAID: reply("VERDICT: X")})
    assert run.ask(gateway, "mixed", *VERDICT) == 1
    assert gateway.models == [FLASH]
    captured = capsys.readouterr()
    assert masked(captured.err, run) == (
        "enmaas ask FAILED\n"
        "  role      mixed  (rung 1 of 2)\n"
        f"  tried     {PAID}: skipped, not known to be free (pass --allow-paid)\n"
        f"  model     {FLASH}  (openai dialect)\n"
        "  output    <TMP>/answer.md\n"
        "  error     answer does not contain the required text 'VERDICT:'\n"
    )
    # The skipped rung sent nothing, so it has no row in either file.
    assert run.outcomes() == [(1, FLASH, "MissingTextError")]
    assert len(run.rows("usage.jsonl")) == 1


def test_allow_paid_uses_the_paid_rung(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    gateway = Gateway({FLASH: reply("looks fine"), PAID: reply("VERDICT: X")})
    assert run.ask(gateway, "mixed", *VERDICT, "--allow-paid") == 0
    assert gateway.models == [FLASH, PAID]
    assert run.outcomes() == [(1, FLASH, "MissingTextError"), (2, PAID, "ok")]
    capsys.readouterr()


def test_a_configured_zero_price_makes_a_model_free(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    run.config.write_text(
        CONFIG + f'\n[prices."{PAID}"]\ninput = 0\noutput = 0\n', encoding="utf-8"
    )
    gateway = Gateway({PAID: reply("anything")})
    assert run.ask(gateway, "costly") == 0
    assert gateway.models == [PAID]
    capsys.readouterr()


def test_a_role_with_no_free_model_sends_nothing(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({})
    assert run.ask(gateway, "costly") == 1
    assert gateway.requests == []
    assert "no model that is known to be free. Pass --allow-paid" in capsys.readouterr().err
    assert run.rows("usage.jsonl") == []
    assert run.outcomes() == []


def _budget(run: Run, tokens: int) -> None:
    run.config.write_text(
        CONFIG + f"\n[budget]\nwindow_days = 30\ntokens = {tokens}\n", encoding="utf-8"
    )


def test_a_budget_crossed_on_one_rung_stops_before_the_next(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    _budget(run, 100)
    gateway = Gateway({FLASH: reply("looks fine", tokens=(90, 30)), GLM: reply("VERDICT: X")})
    assert run.ask(gateway, "verdict", *VERDICT) == 3
    assert gateway.models == [FLASH]
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(
        "  role      verdict  (rung 1 of 2)\nenmaas ask refused\n  budget    "
    )
    assert run.outcomes() == [(1, FLASH, "MissingTextError")]
    assert not run.output.exists()


def test_a_budget_stop_between_rungs_prints_one_json_object(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    _budget(run, 100)
    gateway = Gateway({FLASH: reply("looks fine", tokens=(90, 30)), GLM: reply("VERDICT: X")})
    assert run.ask(gateway, "verdict", *VERDICT, "--json") == 3
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "refused"
    assert result["budget"]["rolling"] == {"ceiling": 100, "spent": 120}


def test_a_budget_with_room_lets_the_ladder_go_on(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    _budget(run, 1000)
    gateway = Gateway({FLASH: reply("looks fine"), GLM: reply("VERDICT: X")})
    assert run.ask(gateway, "verdict", *VERDICT) == 0
    assert gateway.models == [FLASH, GLM]
    capsys.readouterr()


# Each rung is sent the way its own model needs


def test_each_rung_gets_its_own_dialect_and_reasoning_default(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    run.config.write_text(
        CONFIG + f'\n[dialect_overrides]\n"{PAID}" = "anthropic"\n', encoding="utf-8"
    )
    anthropic = httpx.Response(
        200,
        json={
            "content": [{"type": "text", "text": "VERDICT: X"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 5, "output_tokens": 2},
        },
    )
    gateway = Gateway({FLASH: reply("looks fine"), PAID: anthropic})
    assert run.ask(gateway, "mixed", *VERDICT, "--allow-paid") == 0
    first, second = gateway.requests
    assert first.url.path == "/v1/chat/completions"
    assert second.url.path == "/v1/messages"
    # A rits model is sent with reasoning turned off. A frontier model is
    # left to manage its own, so its body carries no such setting.
    first_body = json.loads(first.content)
    second_body = json.loads(second.content)
    plain = {"model", "messages", "max_tokens", "max_completion_tokens"}
    assert set(first_body) - plain
    assert not set(second_body) - plain
    assert f"  model     {PAID}  (anthropic dialect)\n" in capsys.readouterr().out


# Refused before any request


def _refused(run: Run, capsys: pytest.CaptureFixture[str], role: str, *extra: str) -> str:
    gateway = Gateway({})
    assert run.ask(gateway, role, *extra) == 1
    assert gateway.requests == []
    assert not run.state.exists() or not (run.state / "usage.jsonl").exists()
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err


def test_an_unknown_role_names_the_roles(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    err = _refused(run, capsys, "reviw-code")
    assert "unknown role 'reviw-code'; the roles are: costly, extract, mixed, review-code" in err


@pytest.mark.parametrize(
    ("role", "flag"),
    [("verdict", "--require-text"), ("extract", "--schema"), ("short", "--max-answer-chars")],
)
def test_a_role_refuses_to_run_without_its_required_check(
    run: Run, capsys: pytest.CaptureFixture[str], role: str, flag: str
) -> None:
    assert f"role {role} requires {flag}." in _refused(run, capsys, role)


def test_a_role_error_with_json_is_the_error_object(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.ask(Gateway({}), "nope", "--json") == 1
    assert json.loads(capsys.readouterr().out)["status"] == "error"


def test_role_and_model_together_are_refused(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        run.ask(Gateway({}), "verdict", "-m", GLM)
    assert caught.value.code == 1
    assert "not allowed with argument" in capsys.readouterr().err


def test_allow_paid_without_a_role_is_refused(
    run: Run, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({})
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **kw: real_client(transport=httpx.MockTransport(gateway))
    )
    argv = ["--config", str(run.config), "ask", "-m", GLM, "-p", "hi", "--allow-paid"]
    assert main(argv) == 1
    assert gateway.requests == []
    assert "--allow-paid needs --role" in capsys.readouterr().err


# The command without a role is unchanged


def test_without_a_role_one_model_is_tried_and_nothing_is_logged(
    run: Run, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({FLASH: reply("partial", stop="length")})
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **kw: real_client(transport=httpx.MockTransport(gateway))
    )
    argv = ["--config", str(run.config), "ask", "-m", FLASH, "-p", "hi", "--retries", "0"]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert "  role  " not in out
    assert "warning   output truncated at the token limit (length)" in out
    assert not (run.state / "routing.jsonl").exists()


# The --json object


def test_json_adds_the_role_fields_to_the_ask_object(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    gateway = Gateway({FLASH: reply("looks fine"), PAID: reply("VERDICT: X")})
    assert run.ask(gateway, "mixed", *VERDICT, "--json") == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "error"
    assert result["model"] == FLASH
    assert result["role"] == "mixed"
    assert result["rung"] == 1
    assert result["rungs"] == 2
    assert result["attempts"] == [
        {"rung": 2, "model": PAID, "outcome": "skipped-paid"},
        {"rung": 1, "model": FLASH, "outcome": "MissingTextError"},
    ]


def test_json_for_a_second_rung_answer(run: Run, capsys: pytest.CaptureFixture[str]) -> None:
    gateway = Gateway({FLASH: reply("looks fine"), GLM: reply("VERDICT: X")})
    assert run.ask(gateway, "verdict", *VERDICT, "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["status"], result["model"], result["rung"]) == ("ok", GLM, 2)
    assert result["path"] == str(run.output)
    assert [a["outcome"] for a in result["attempts"]] == ["MissingTextError", "ok"]


# The outcomes log


def test_an_outcome_row_holds_six_fields_and_nothing_of_the_work(run: Run) -> None:
    gateway = Gateway({FLASH: reply("PRIVATE ANSWER"), GLM: reply("VERDICT: PRIVATE")})
    assert run.ask(gateway, "verdict", *VERDICT) == 0
    rows = run.rows("routing.jsonl")
    assert [sorted(row) for row in rows] == [
        ["command", "model", "outcome", "role", "rung", "timestamp"]
    ] * 2
    assert {row["command"] for row in rows} == {"ask"}
    assert {row["role"] for row in rows} == {"verdict"}
    text = (run.state / "routing.jsonl").read_text(encoding="utf-8")
    assert "PRIVATE" not in text
    assert str(run.root) not in text
    assert KEY not in text


def test_the_outcomes_log_is_private(run: Run) -> None:
    assert run.ask(Gateway({FLASH: reply("VERDICT: X")}), "verdict", *VERDICT) == 0
    mode = stat.S_IMODE((run.state / "routing.jsonl").stat().st_mode)
    assert mode == 0o600


def test_no_usage_log_turns_the_outcomes_log_off_too(
    run: Run, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ENMAAS_NO_USAGE_LOG", "1")
    assert run.ask(Gateway({FLASH: reply("VERDICT: X")}), "verdict", *VERDICT) == 0
    assert not (run.state / "routing.jsonl").exists()
    assert "routing outcome" not in capsys.readouterr().err


def test_an_outcomes_log_that_cannot_be_written_only_warns(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing reads this file to decide anything, so the answer still stands."""
    run.state.mkdir(parents=True)
    target = run.root / "elsewhere.jsonl"
    (run.state / "routing.jsonl").symlink_to(target)
    assert run.ask(Gateway({FLASH: reply("VERDICT: X")}), "verdict", *VERDICT) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("enmaas ask ok\n")
    assert "warning: the routing outcome was not recorded:" in captured.err
    assert "is not a regular file" in captured.err
    assert not target.exists()


# A stop signal


def test_a_stop_during_the_second_rung_keeps_what_the_first_recorded(
    run: Run, capsys: pytest.CaptureFixture[str]
) -> None:
    def cancel(request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError

    gateway = Gateway({FLASH: reply("looks fine", tokens=(40, 10)), GLM: cancel})
    assert run.ask(gateway, "verdict", *VERDICT) == 1
    assert "interrupted" in capsys.readouterr().err
    events = run.rows("usage.jsonl")
    assert [(e["model"], e["charge"]) for e in events] == [(FLASH, 50)]
    assert run.outcomes() == [(1, FLASH, "MissingTextError")]
