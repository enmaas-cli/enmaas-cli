"""The answer checks: the module, and --max-answer-chars and --require-text on ask and map."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from enmaas_cli.checks import (
    NO_CHECKS,
    AnswerTooLongError,
    Checks,
    EmptyAnswerError,
    MissingTextError,
    TruncatedAnswerError,
    check_answer,
)
from enmaas_cli.cli import main
from enmaas_cli.runner import run_map
from enmaas_cli.schema import ValidationError

KEY = "sk-checks-test-key-0000"
MODEL = "rits/zai-org/glm-5-3"


# The module


def test_no_checks_passes_any_answer() -> None:
    assert not NO_CHECKS.any
    check_answer("", NO_CHECKS, stop="length")
    check_answer("x" * 10_000, NO_CHECKS)


@pytest.mark.parametrize(
    "checks",
    [
        Checks(max_chars=1),
        Checks(require_text=("a",)),
        Checks(truncation=True),
        Checks(nonempty=True),
    ],
)
def test_each_check_counts_as_a_check(checks: Checks) -> None:
    assert checks.any


def test_every_failure_is_a_validation_error() -> None:
    """So each place that fails an answer on a schema fails it on these too."""
    for failure in (
        TruncatedAnswerError,
        EmptyAnswerError,
        AnswerTooLongError,
        MissingTextError,
    ):
        assert issubclass(failure, ValidationError)


def test_an_answer_at_the_limit_passes_and_one_over_fails() -> None:
    checks = Checks(max_chars=5)
    check_answer("12345", checks)
    with pytest.raises(AnswerTooLongError, match="6 characters, over the limit of 5"):
        check_answer("123456", checks)


def test_length_is_counted_in_characters_not_bytes() -> None:
    answer = "é" * 5
    assert len(answer.encode("utf-8")) == 10
    check_answer(answer, Checks(max_chars=5))


def test_the_length_message_does_not_quote_the_answer() -> None:
    with pytest.raises(AnswerTooLongError) as caught:
        check_answer("PRIVATE ANSWER", Checks(max_chars=3))
    assert "PRIVATE" not in str(caught.value)


def test_a_required_text_is_found_anywhere_in_the_answer() -> None:
    check_answer("intro\nVERDICT: CLEAN\n", Checks(require_text=("VERDICT:",)))


def test_a_missing_required_text_fails_and_is_named() -> None:
    with pytest.raises(MissingTextError, match="required text 'VERDICT:'"):
        check_answer("looks fine to me", Checks(require_text=("VERDICT:",)))


def test_every_required_text_must_be_present() -> None:
    checks = Checks(require_text=("VERDICT:", "FILES:"))
    check_answer("VERDICT: x\nFILES: y", checks)
    with pytest.raises(MissingTextError, match="'FILES:'"):
        check_answer("VERDICT: x", checks)


@pytest.mark.parametrize("wanted", [".*", "[a-z]+", "a|b", "(", "\\d"])
def test_a_required_text_is_matched_literally(wanted: str) -> None:
    """No pattern syntax: text that would match as a pattern must not pass."""
    with pytest.raises(MissingTextError):
        check_answer("abc 123", Checks(require_text=(wanted,)))
    check_answer(f"abc {wanted} 123", Checks(require_text=(wanted,)))


def test_a_required_text_is_matched_with_case() -> None:
    with pytest.raises(MissingTextError):
        check_answer("verdict: clean", Checks(require_text=("VERDICT:",)))


def test_the_missing_text_message_is_bounded_inert_and_redacted() -> None:
    wanted = f"{KEY} line\none\x1b[2J " + "x" * 200
    with pytest.raises(MissingTextError) as caught:
        check_answer("PRIVATE ANSWER", Checks(require_text=(wanted,)), key=KEY)
    message = str(caught.value)
    assert KEY not in message
    assert "\x1b" not in message
    assert "\n" not in message
    assert "PRIVATE" not in message
    assert message.endswith("...'")
    assert len(message) < 160


@pytest.mark.parametrize("stop", ["length", "max_tokens"])
def test_a_cut_short_answer_fails_only_when_truncation_is_checked(stop: str) -> None:
    check_answer("partial", NO_CHECKS, stop=stop)
    with pytest.raises(TruncatedAnswerError, match=stop):
        check_answer("partial", Checks(truncation=True), stop=stop)


@pytest.mark.parametrize("stop", ["stop", "end_turn", None])
def test_a_complete_answer_passes_the_truncation_check(stop: str | None) -> None:
    check_answer("whole", Checks(truncation=True), stop=stop)


@pytest.mark.parametrize("answer", ["", " ", "\n\t \n"])
def test_an_empty_answer_fails_only_when_nonempty_is_checked(answer: str) -> None:
    check_answer(answer, NO_CHECKS)
    with pytest.raises(EmptyAnswerError, match="answer is empty"):
        check_answer(answer, Checks(nonempty=True))


def test_an_answer_with_text_passes_the_nonempty_check() -> None:
    check_answer(" x ", Checks(nonempty=True))


def test_truncation_is_reported_before_a_text_the_answer_never_reached() -> None:
    checks = Checks(truncation=True, max_chars=3, require_text=("VERDICT:",))
    with pytest.raises(TruncatedAnswerError):
        check_answer("partial", checks, stop="length")
    with pytest.raises(AnswerTooLongError):
        check_answer("partial", checks, stop="stop")


# ask


def _reply(text: str, stop: str = "stop") -> dict[str, Any]:
    return {
        "choices": [{"finish_reason": stop, "message": {"content": text}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2},
    }


def _ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any], *extra: str
) -> int:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("ENMAAS_KEY", KEY)
    monkeypatch.setenv("ENMAAS_BASE_URL", "https://gw.example.test")
    monkeypatch.delenv("ENMAAS_NO_USAGE_LOG", raising=False)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: real_client(
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=reply))
        ),
    )
    argv = ["--config", str(tmp_path / "none.toml"), "ask", "-m", MODEL, "--dialect", "openai"]
    argv += ["-p", "hi", "--retries", "0", "-o", str(tmp_path / "answer.md"), *extra]
    return main(argv)


def _ledger_rows(tmp_path: Path) -> list[dict[str, Any]]:
    ledger = tmp_path / "state" / "enmaas" / "runs" / "usage.jsonl"
    return [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]


def test_ask_passes_an_answer_that_meets_both_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _ask(
        tmp_path,
        monkeypatch,
        _reply("VERDICT: CLEAN"),
        "--max-answer-chars",
        "14",
        "--require-text",
        "VERDICT:",
    )
    assert code == 0
    assert capsys.readouterr().out.startswith("enmaas ask ok\n")
    assert _ledger_rows(tmp_path)[0]["status"] == "ok"


@pytest.mark.parametrize(
    ("extra", "kind", "message"),
    [
        (["--max-answer-chars", "5"], "AnswerTooLongError", "over the limit of 5"),
        (["--require-text", "VERDICT:"], "MissingTextError", "required text 'VERDICT:'"),
        (
            ["--require-text", "fine", "--require-text", "FILES:"],
            "MissingTextError",
            "required text 'FILES:'",
        ),
    ],
)
def test_ask_fails_an_answer_that_fails_a_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    extra: list[str],
    kind: str,
    message: str,
) -> None:
    assert _ask(tmp_path, monkeypatch, _reply("looks fine to me"), *extra) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("enmaas ask FAILED\n")
    assert message in captured.err
    # The failed answer is kept for inspection, as after a schema failure.
    assert (tmp_path / "answer.md").read_text(encoding="utf-8") == "looks fine to me"
    rows = _ledger_rows(tmp_path)
    assert len(rows) == 1
    assert rows[0]["status"] == "error"
    assert rows[0]["error_kind"] == kind
    # The reply was billed, so the charge is kept.
    assert rows[0]["charge"] == 7


def test_ask_json_reports_a_failed_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = _ask(tmp_path, monkeypatch, _reply("too long"), "--max-answer-chars", "3", "--json")
    assert code == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "error"
    assert "over the limit of 3" in result["error"]


def test_a_schema_failure_is_still_recorded_as_validation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The ledger kind for a schema failure must not change with the new checks."""
    schema = tmp_path / "schema.json"
    schema.write_text(json.dumps({"type": "array"}), encoding="utf-8")
    code = _ask(
        tmp_path, monkeypatch, _reply('{"a": 1}'), "--schema", str(schema), "--require-text", "a"
    )
    assert code == 1
    capsys.readouterr()
    assert _ledger_rows(tmp_path)[0]["error_kind"] == "ValidationError"


def test_ask_without_a_role_keeps_a_cut_short_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Truncation stays a warning here, with or without the other checks."""
    code = _ask(
        tmp_path, monkeypatch, _reply("partial", stop="length"), "--max-answer-chars", "100"
    )
    assert code == 0
    assert "warning   output truncated at the token limit (length)" in capsys.readouterr().out


@pytest.mark.parametrize(
    "extra",
    [
        ["--max-answer-chars", "0"],
        ["--max-answer-chars", "-1"],
        ["--max-answer-chars", "many"],
        ["--require-text", ""],
    ],
)
def test_a_bad_check_flag_is_refused_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    with pytest.raises(SystemExit) as caught:
        _ask(tmp_path, monkeypatch, _reply("unused"), *extra)
    assert caught.value.code == 1
    assert not (tmp_path / "state").exists()


# map


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _item_rows(outdir: Path) -> dict[str, dict[str, Any]]:
    rows = [json.loads(line) for line in (outdir / "results.jsonl").read_text().splitlines()]
    return {row["id"]: row for row in rows if row.get("type") != "request"}


async def _map(
    tmp_path: Path,
    template: str,
    handler: Callable[[httpx.Request], httpx.Response],
    checks: Checks,
) -> tuple[Any, dict[str, dict[str, Any]]]:
    items = tmp_path / "items.jsonl"
    items.write_text('{"id": "good", "text": "g"}\n{"id": "bad", "text": "b"}\n', encoding="utf-8")
    template_file = tmp_path / "template.txt"
    template_file.write_text(template, encoding="utf-8")
    outdir = tmp_path / "out"
    async with _client(handler) as client:
        outcome = await run_map(
            client=client,
            base_url="https://g.test",
            key=KEY,
            model=MODEL,
            items_path=items,
            template_path=template_file,
            outdir=outdir,
            concurrency=1,
            retries=0,
            timeout=5,
            thinking=False,
            max_tokens=100,
            dialect="openai",
            resume=False,
            checks=checks,
        )
    return outcome, _item_rows(outdir)


def _prompt(request: httpx.Request) -> str:
    return str(json.loads(request.content)["messages"][-1]["content"])


async def test_map_fails_only_the_item_whose_answer_fails_a_check(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        text = "VERDICT: CLEAN" if "ITEM g" in _prompt(request) else "looks fine"
        return httpx.Response(200, json=_reply(text))

    outcome, rows = await _map(tmp_path, "ITEM {text}", handler, Checks(require_text=("VERDICT:",)))
    assert (outcome.ok, outcome.failed) == (1, 1)
    assert outcome.exit_code == 2
    assert rows["good"]["status"] == "ok"
    assert rows["bad"]["status"] == "error"
    assert "required text 'VERDICT:'" in rows["bad"]["error"]
    # A failed item leaves no answer file, so --resume sends it again.
    assert (tmp_path / "out" / "good.md").exists()
    assert not (tmp_path / "out" / "bad.md").exists()
    # Both replies were billed.
    assert outcome.charged == 14


async def test_map_checks_each_answer_of_a_batched_reply(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        text = "=== ANSWER good ===\nshort\n=== ANSWER bad ===\nfar too long an answer\n"
        return httpx.Response(200, json=_reply(text))

    outcome, rows = await _map(
        tmp_path, "Classify.\n===PER ITEM===\nTEXT: {text}\n", handler, Checks(max_chars=5)
    )
    assert outcome.batch == 10
    assert (outcome.ok, outcome.failed) == (1, 1)
    assert rows["good"]["status"] == "ok"
    assert "over the limit of 5" in rows["bad"]["error"]
    assert not (tmp_path / "out" / "bad.md").exists()


async def test_map_without_a_role_keeps_a_cut_short_answer(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_reply("partial", stop="length"))

    outcome, _ = await _map(tmp_path, "ITEM {text}", handler, Checks(max_chars=100))
    assert (outcome.ok, outcome.failed) == (2, 0)


def test_the_map_command_takes_the_check_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("ENMAAS_KEY", KEY)
    monkeypatch.setenv("ENMAAS_BASE_URL", "https://gw.example.test")
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **kw: real_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=_reply("looks fine"))
            )
        ),
    )
    items = tmp_path / "items.jsonl"
    items.write_text('{"id": "one", "text": "t"}\n', encoding="utf-8")
    template = tmp_path / "template.txt"
    template.write_text("ITEM {text}", encoding="utf-8")
    argv = ["--config", str(tmp_path / "none.toml"), "map", "-m", MODEL, "--dialect", "openai"]
    argv += ["--items", str(items), "--template", str(template), "--outdir", str(tmp_path / "out")]
    argv += ["--retries", "0", "--json"]

    assert main([*argv, "--require-text", "VERDICT:", "--max-answer-chars", "50"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["failed"] == 1
    assert "required text 'VERDICT:'" in result["failures"][0]["error"]
