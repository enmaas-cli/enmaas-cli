"""What `enmaas routes` shows from the outcomes log."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from enmaas_cli.cli import main
from enmaas_cli.outcomes import PASS_NOTE, load_outcomes

FLASH = "rits/deepseek-ai/DeepSeek-V4.1-Flash-1017"
GLM = "rits/zai-org/glm-5-3"
NOW = datetime.now(UTC)

CONFIG = f"""
[routes.extract]
ladder = ["{FLASH}", "{GLM}"]
require = ["schema"]
"""


def ask_row(role: str, rung: int, model: str, outcome: str, when: datetime = NOW) -> dict[str, Any]:
    return {
        "timestamp": when.isoformat(),
        "command": "ask",
        "role": role,
        "rung": rung,
        "model": model,
        "outcome": outcome,
    }


def map_row(
    role: str,
    rung: int,
    model: str,
    ok: int,
    failures: dict[str, int],
    when: datetime = NOW,
) -> dict[str, Any]:
    failed = sum(failures.values())
    outcome = "ok" if not failed else ("partial" if ok else "failed")
    return {
        **ask_row(role, rung, model, outcome, when),
        "command": "map",
        "items": ok + failed,
        "ok": ok,
        "failed": failed,
        "failures": failures,
    }


class Home:
    """A private home with a config and an outcomes log."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path
        self.log = tmp_path / "state" / "enmaas" / "runs" / "routing.jsonl"
        self.config = tmp_path / "config.toml"
        self.config.write_text(CONFIG, encoding="utf-8")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def write(self, *rows: dict[str, Any] | str) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text(
            "".join((row if isinstance(row, str) else json.dumps(row)) + "\n" for row in rows),
            encoding="utf-8",
        )

    def routes(self, *extra: str) -> int:
        return main(["--config", str(self.config), "routes", *extra])


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Home:
    return Home(tmp_path, monkeypatch)


TABLE = (
    "extract  (config)\n"
    f"  1. {FLASH}\n"
    f"  2. {GLM}\n"
    "  requires  schema\n"
    "\n"
    "review-code  (packaged)  (pinned)\n"
    f"  1. {GLM}\n"
    "  evidence  two code review fixtures scored against hand-verified defects, 2026-11-18\n"
)


# With no log, the table is all there is


def test_without_a_log_routes_prints_the_table_alone(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.routes() == 0
    captured = capsys.readouterr()
    assert captured.out == TABLE
    assert captured.err == ""
    assert PASS_NOTE not in captured.out


def test_without_a_log_every_role_has_an_empty_observed_list(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.routes("--json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert [(row["role"], row["observed"]) for row in rows] == [
        ("extract", []),
        ("review-code", []),
    ]


# Adding up


def test_ask_and_map_rows_are_added_up_per_role_and_model(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write(
        ask_row("extract", 1, FLASH, "ValidationError"),
        ask_row("extract", 2, GLM, "ok"),
        ask_row("extract", 1, FLASH, "ok"),
        map_row("extract", 1, FLASH, 46, {"ValidationError": 3, "MissingAnswer": 1}),
        map_row("extract", 2, GLM, 4, {}),
        ask_row("review-code", 1, GLM, "TruncatedAnswerError"),
    )
    assert home.routes() == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "extract  (config)\n"
        f"  1. {FLASH}\n"
        f"  2. {GLM}\n"
        "  requires  schema\n"
        f"  observed  1. {FLASH}: 52 tried, 47 passed (90%)\n"
        "               MissingAnswer 1\n"
        "               ValidationError 4\n"
        f"            2. {GLM}: 5 tried, 5 passed (100%)\n"
        "\n"
        "review-code  (packaged)  (pinned)\n"
        f"  1. {GLM}\n"
        "  evidence  two code review fixtures scored against hand-verified defects, 2026-11-18\n"
        f"  observed  1. {GLM}: 1 tried, 0 passed (0%)\n"
        "               TruncatedAnswerError 1\n"
        "\n"
        f"{PASS_NOTE}\n"
    )
    assert captured.err == ""


def test_the_json_carries_the_same_numbers(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.write(
        ask_row("extract", 1, FLASH, "ValidationError"),
        map_row("extract", 1, FLASH, 46, {"ValidationError": 3, "MissingAnswer": 1}),
        ask_row("extract", 2, GLM, "ok"),
    )
    assert home.routes("--json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["role"] == "extract"
    assert rows[0]["observed"] == [
        {
            "model": FLASH,
            "rung": 1,
            "tried": 51,
            "passed": 46,
            "failed": 5,
            "failure_kinds": [
                {"kind": "MissingAnswer", "count": 1},
                {"kind": "ValidationError", "count": 4},
            ],
        },
        {"model": GLM, "rung": 2, "tried": 1, "passed": 1, "failed": 0, "failure_kinds": []},
    ]


def test_models_are_listed_in_ladder_order_whatever_order_the_log_has(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write(ask_row("extract", 2, GLM, "ok"), ask_row("extract", 1, FLASH, "ok"))
    assert home.routes("--json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert [entry["model"] for entry in rows[0]["observed"]] == [FLASH, GLM]


# The table changed since the log was written


def test_a_model_that_left_the_ladder_keeps_its_numbers(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write(ask_row("extract", 1, "rits/old-model", "ok"), ask_row("extract", 2, GLM, "ok"))
    assert home.routes() == 0
    out = capsys.readouterr().out
    assert f"  observed  2. {GLM}: 1 tried, 1 passed (100%)\n" in out
    assert (
        "            -. rits/old-model: 1 tried, 1 passed (100%)  (not in the ladder now)\n" in out
    )


def test_a_role_that_left_the_table_is_listed_after_it(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write(ask_row("old-role", 1, GLM, "ok"), ask_row("old-role", 1, GLM, "BadReplyError"))
    assert home.routes() == 0
    out = capsys.readouterr().out
    assert out == (
        TABLE + "\n"
        "Observed for roles that are not in the table:\n"
        "\n"
        "old-role\n"
        f"  observed  -. {GLM}: 2 tried, 1 passed (50%)\n"
        "               BadReplyError 1\n"
        "\n"
        f"{PASS_NOTE}\n"
    )

    assert home.routes("--json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[-1] == {
        "role": "old-role",
        "source": "outcomes-log",
        "ladder": [],
        "pinned": False,
        "require": [],
        "evidence": "",
        "observed": [
            {
                "model": GLM,
                "rung": None,
                "tried": 2,
                "passed": 1,
                "failed": 1,
                "failure_kinds": [{"kind": "BadReplyError", "count": 1}],
            }
        ],
    }


# --since


def test_since_counts_only_recent_rows(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    old = NOW - timedelta(days=40)
    home.write(
        ask_row("extract", 1, FLASH, "ValidationError", old),
        ask_row("extract", 1, FLASH, "ok", NOW - timedelta(days=2)),
    )
    assert home.routes("--since", "30") == 0
    assert f"  observed  1. {FLASH}: 1 tried, 1 passed (100%)\n" in capsys.readouterr().out
    assert home.routes() == 0
    assert f"  observed  1. {FLASH}: 2 tried, 1 passed (50%)\n" in capsys.readouterr().out


@pytest.mark.parametrize("value", ["0", "-3", "soon"])
def test_since_must_be_a_positive_number_of_days(home: Home, value: str) -> None:
    with pytest.raises(SystemExit) as caught:
        home.routes("--since", value)
    assert caught.value.code == 1


# The file is not trusted


GOOD = ask_row("extract", 1, FLASH, "ok")


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        "[1, 2]",
        '"text"',
        json.dumps({**GOOD, "timestamp": "yesterday"}),
        json.dumps({**GOOD, "timestamp": "2026-12-04T10:00:00"}),
        json.dumps({**GOOD, "timestamp": 5}),
        json.dumps({**GOOD, "command": "record"}),
        json.dumps({k: v for k, v in GOOD.items() if k != "command"}),
        json.dumps({**GOOD, "role": ""}),
        json.dumps({**GOOD, "role": 3}),
        json.dumps({**GOOD, "role": "r" * 2000}),
        json.dumps({**GOOD, "model": None}),
        json.dumps({**GOOD, "outcome": ["ok"]}),
        json.dumps({**GOOD, "rung": 0}),
        json.dumps({**GOOD, "rung": True}),
        json.dumps({**GOOD, "rung": "1"}),
        json.dumps({**GOOD, "rung": 10**9}),
        # A map row whose counts do not add up.
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "items": 9}),
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "ok": -2}),
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "ok": 2.0}),
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "failed": True, "items": 3}),
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "failures": {"E": 5}}),
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "failures": {"E": -1, "F": 2}}),
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "failures": [1]}),
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "failures": {"": 1}}),
        json.dumps({**map_row("extract", 1, FLASH, 2, {"E": 1}), "items": 10**30}),
        json.dumps({k: v for k, v in map_row("extract", 1, FLASH, 2, {}).items() if k != "items"}),
        "[" * 100_000,
    ],
)
def test_a_row_that_cannot_be_counted_is_skipped_and_reported(
    home: Home, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    home.write(GOOD, bad, GOOD)
    assert home.routes() == 0
    captured = capsys.readouterr()
    assert f"  observed  1. {FLASH}: 2 tried, 2 passed (100%)\n" in captured.out
    assert "warning: 1 rows of " in captured.err
    assert "could not be read and were skipped" in captured.err


def test_a_bad_old_row_is_still_reported_with_since(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write(GOOD, "not json")
    assert home.routes("--since", "1") == 0
    assert "warning: 1 rows of " in capsys.readouterr().err


def test_values_from_the_log_are_printed_inert(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write(
        ask_row(
            "evil\x1b[2Jrole\nreview-code  (packaged)", 1, "model\x1b]52;c;x\x07", "Kind\nforged"
        ),
    )
    assert home.routes() == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "\x07" not in out
    # No line of the log's making. After the table: a blank line, the
    # heading, a blank line, the role, its two lines, a blank line, the note.
    assert out.count("\n") == TABLE.count("\n") + 8


def test_a_long_failure_name_is_cut(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.write(ask_row("extract", 1, FLASH, "K" * 500))
    assert home.routes() == 0
    out = capsys.readouterr().out
    assert "               " + "K" * 64 + " 1\n" in out
    assert "K" * 65 not in out


def test_a_log_that_is_a_link_is_not_read(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    elsewhere = home.root / "elsewhere.jsonl"
    elsewhere.write_text(json.dumps(GOOD) + "\n", encoding="utf-8")
    home.log.parent.mkdir(parents=True)
    home.log.symlink_to(elsewhere)
    assert home.routes() == 0
    captured = capsys.readouterr()
    assert captured.out == TABLE
    assert "is not a regular file, so no outcomes were read from it" in captured.err


def test_a_log_that_is_not_utf8_reads_as_empty(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.log.parent.mkdir(parents=True)
    home.log.write_bytes(b"\xff\xfe\x00")
    assert home.routes() == 0
    assert capsys.readouterr().out == TABLE


def test_reading_the_log_does_not_change_it(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.write(GOOD, "not json")
    before = home.log.read_bytes()
    assert home.routes() == 0
    assert home.log.read_bytes() == before
    capsys.readouterr()


# The reader on its own


def test_a_missing_log_is_an_empty_result(tmp_path: Path) -> None:
    assert load_outcomes(tmp_path / "state" / "routing.jsonl") == ({}, 0, False)


def test_a_model_that_only_failed_has_a_rate_of_zero(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write(map_row("extract", 1, FLASH, 0, {"GatewayError": 3}))
    assert home.routes() == 0
    assert f"  observed  1. {FLASH}: 3 tried, 0 passed (0%)\n" in capsys.readouterr().out


def test_a_map_row_with_no_items_adds_nothing_and_shows_no_rate(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.write(map_row("extract", 1, FLASH, 0, {}))
    assert home.routes() == 0
    assert f"  observed  1. {FLASH}: 0 tried, 0 passed\n" in capsys.readouterr().out
