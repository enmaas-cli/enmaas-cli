"""`enmaas doctor`: each thing a setup can get wrong is reported with its fix."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from enmaas_cli.cli import main
from enmaas_cli.doctor import Check, exit_code, format_report, summary

KEY = "sk-doctor-test-key-0000"
GATEWAY = "https://gw.example.test"
DEFAULT = "rits/zai-org/glm-5-3"

Handler = Callable[[httpx.Request], httpx.Response]


def catalog(*models: str) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": model} for model in models]})

    return handler


class Home:
    """A private home, so the report is about this test's files only."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path
        self.monkeypatch = monkeypatch
        self.config = tmp_path / ".config" / "enmaas" / "config.toml"
        self.key = tmp_path / ".secrets" / "enmaas"
        self.requests: list[httpx.Request] = []
        self.real_client = httpx.AsyncClient
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
        for name in (
            "ENMAAS_KEY",
            "ENMAAS_BASE_URL",
            "CLAUDE_CONFIG_DIR",
            "CODEX_HOME",
            "PI_CODING_AGENT_DIR",
        ):
            monkeypatch.delenv(name, raising=False)

    def set_up(self, config: str = "", *, key: bool = True) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(f'base_url = "{GATEWAY}"\n{config}', encoding="utf-8")
        if key:
            self.key.parent.mkdir(mode=0o700, exist_ok=True)
            self.key.write_text(KEY + "\n", encoding="utf-8")
            self.key.chmod(0o600)

    def doctor(self, handler: Handler | None = None, *extra: str) -> int:
        """Run doctor against a gateway that lists the default model, unless given another."""
        answer = handler if handler is not None else catalog(DEFAULT)

        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return answer(request)

        self.monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda *a, **kw: self.real_client(transport=httpx.MockTransport(record)),
        )
        return main(["doctor", *extra])


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Home:
    return Home(tmp_path, monkeypatch)


def report(capsys: pytest.CaptureFixture[str]) -> dict[str, dict[str, Any]]:
    obj = json.loads(capsys.readouterr().out)
    return {check["name"]: check for check in obj["checks"]}


# A setup that works


def test_a_working_setup_reports_no_problem_and_exits_0(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    assert home.doctor() == 0
    out = capsys.readouterr().out
    assert out.startswith("enmaas doctor\n")
    assert "FAIL" not in out
    assert f"  ok    gateway           {GATEWAY} (from the config file)\n" in out
    assert "  ok    key               found in ~/.secrets/enmaas\n" in out
    assert "  ok    catalog           the gateway accepted the key and lists 1 models\n" in out
    assert f"  ok    default model     {DEFAULT}\n" in out
    assert "  ok    role review-code  1 model\n" in out


def test_the_report_never_shows_the_key(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.set_up()
    assert home.doctor() == 0
    assert home.doctor(catalog(DEFAULT), "--json") == 0
    assert KEY not in capsys.readouterr().out


def test_doctor_changes_nothing(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.set_up()
    before = sorted(str(path) for path in home.root.rglob("*"))
    assert home.doctor() == 0
    assert sorted(str(path) for path in home.root.rglob("*")) == before
    # It asks for the catalog and sends no prompt.
    assert {request.method for request in home.requests} == {"GET"}
    capsys.readouterr()


# A new machine


def test_a_machine_with_nothing_set_up_gets_the_two_first_fixes(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.doctor() == 1
    out = capsys.readouterr().out
    assert "  ok    config            no file at ~/.config/enmaas/config.toml" in out
    assert "  FAIL  gateway           no gateway URL is set\n" in out
    assert 'fix: Add base_url = "https://GATEWAY-HOST" to ~/.config/enmaas/config.toml' in out
    assert "  FAIL  key               no EnMaaS key found" in out
    assert "  --    catalog           not asked for: fix the gateway URL and the key first\n" in out
    assert out.rstrip().endswith(
        "Fix the problems from the top: a later one is often caused by an earlier one."
    )
    assert home.requests == []


def test_a_missing_key_alone_sends_nothing(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.set_up(key=False)
    assert home.doctor(catalog(DEFAULT), "--json") == 1
    checks = report(capsys)
    assert checks["gateway"]["status"] == "ok"
    assert checks["key"]["status"] == "fail"
    assert checks["catalog"]["status"] == "skip"
    assert home.requests == []


def test_the_gateway_url_from_the_environment_is_named(
    home: Home, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    monkeypatch.setenv("ENMAAS_BASE_URL", "https://other.example.test")
    monkeypatch.setenv("ENMAAS_KEY", KEY)
    assert home.doctor() == 0
    out = capsys.readouterr().out
    assert "https://other.example.test (from $ENMAAS_BASE_URL)" in out
    assert "found in $ENMAAS_KEY" in out


# The config


def test_a_config_that_cannot_be_read_is_reported_not_fatal(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every other command stops on this. Doctor is the one that says what is wrong."""
    home.set_up("[budget]\nwindow_days = 30\n")
    assert home.doctor(catalog(DEFAULT), "--json") == 1
    checks = report(capsys)
    assert checks["config"]["status"] == "fail"
    assert "[budget] needs both window_days and tokens" in checks["config"]["detail"]


def test_an_ignored_config_key_is_a_warning(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.set_up("concurency = 8\n")
    assert home.doctor(catalog(DEFAULT), "--json") == 0
    check = report(capsys)["config"]
    assert check["status"] == "warn"
    assert "concurency" in check["detail"]


# The gateway


def test_an_unreachable_gateway_is_named(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("All connection attempts failed")

    home.set_up()
    assert home.doctor(refuse, "--json") == 1
    check = report(capsys)["catalog"]
    assert check["status"] == "fail"
    assert f"No answer from the gateway at {GATEWAY}" in check["detail"]


def test_a_refused_key_is_reported(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.set_up()
    assert home.doctor(lambda request: httpx.Response(401, text="no"), "--json") == 1
    check = report(capsys)["catalog"]
    assert check["status"] == "fail"
    assert "The gateway refused the key" in check["detail"]


def test_a_gateway_that_serves_one_api_shape_is_enough(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    def openai_only(request: httpx.Request) -> httpx.Response:
        if "x-api-key" in request.headers:
            return httpx.Response(401, text="this gateway takes a bearer token")
        return httpx.Response(200, json={"data": [{"id": DEFAULT}]})

    home.set_up()
    assert home.doctor(openai_only, "--json") == 0
    assert report(capsys)["catalog"]["status"] == "ok"


# Another gateway


def test_a_default_model_the_gateway_lacks_fails_with_models_to_choose_from(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    models = [f"acme/m{n}" for n in range(8)]
    assert home.doctor(catalog(*models), "--json") == 1
    checks = report(capsys)
    check = checks["default model"]
    assert check["status"] == "fail"
    assert check["detail"] == f"{DEFAULT} is not a model this gateway has"
    assert "acme/m0, acme/m1, acme/m2, acme/m3, acme/m4, and 3 more" in check["fix"]
    assert "default_model" in check["fix"]
    role = checks["role review-code"]
    assert role["status"] == "warn"
    assert "[routes.review-code]" in role["fix"]


def test_a_model_name_with_no_known_dialect_fails_until_one_is_set(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up('default_model = "acme/small"\n')
    assert home.doctor(catalog("acme/small", DEFAULT), "--json") == 1
    check = report(capsys)["default model"]
    assert check["status"] == "fail"
    assert 'default_dialect = "openai"' in check["fix"]

    home.set_up('default_model = "acme/small"\ndefault_dialect = "openai"\n')
    assert home.doctor(catalog("acme/small", DEFAULT), "--json") == 0
    assert report(capsys)["default model"]["status"] == "ok"


def test_a_role_with_no_free_model_is_a_warning(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up('[routes.review-code]\nladder = ["gpt-6-sol"]\n')
    assert home.doctor(catalog(DEFAULT, "gpt-6-sol"), "--json") == 0
    check = report(capsys)["role review-code"]
    assert check["status"] == "warn"
    assert "--allow-paid" in check["detail"]


def test_a_role_with_a_paid_last_model_says_it_is_skipped(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up(f'[routes.extract]\nladder = ["{DEFAULT}", "gpt-6-sol"]\nrequire = ["schema"]\n')
    assert home.doctor(catalog(DEFAULT, "gpt-6-sol"), "--json") == 0
    check = report(capsys)["role extract"]
    assert check["status"] == "ok"
    assert check["detail"] == "2 models, 1 of them skipped unless --allow-paid"


# The assistants


def test_an_assistant_that_is_not_installed_is_not_a_problem(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    assert home.doctor(catalog(DEFAULT), "--json") == 0
    checks = report(capsys)
    assert checks["Claude Code"]["status"] == "skip"
    assert checks["Codex"]["status"] == "skip"
    assert checks["pi"]["status"] == "skip"


def test_an_assistant_without_the_skill_or_the_guard_is_a_warning(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    (home.root / ".claude").mkdir()
    (home.root / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    assert home.doctor(catalog(DEFAULT), "--json") == 0
    check = report(capsys)["Claude Code"]
    assert check["status"] == "warn"
    assert check["detail"] == "the skill and the output guard are not installed by the installer"
    assert "./install.sh" in check["fix"]


def test_an_assistant_with_both_is_ok_and_honours_its_directory_override(
    home: Home, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    claude = home.root / "elsewhere"
    (claude / "skills" / "enmaas").mkdir(parents=True)
    (claude / "skills" / "enmaas" / "SKILL.md").write_text("skill", encoding="utf-8")
    command = "python3 -I -S /x/.local/share/enmaas/guard/hooks/pre-tool-use.py"
    settings = {"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": command}]}]}}
    (claude / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    assert home.doctor(catalog(DEFAULT), "--json") == 0
    check = report(capsys)["Claude Code"]
    assert check["status"] == "ok"

    (claude / "skills" / "enmaas" / "SKILL.md").unlink()
    assert home.doctor(catalog(DEFAULT), "--json") == 0
    assert report(capsys)["Claude Code"]["detail"] == "the skill is not installed by the installer"


def _pi_extension(home: Home, first_line: str) -> Path:
    path = home.root / ".pi" / "agent" / "extensions" / "enmaas-guard.ts"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(first_line + "\nexport default function () {}\n", encoding="utf-8")
    return path


def test_pi_with_the_extension_and_the_skill_is_ok(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    _pi_extension(home, "// enmaas output guard for pi. Installed by enmaas install.sh.")
    skill = home.root / ".pi" / "agent" / "skills" / "enmaas"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("skill", encoding="utf-8")
    assert home.doctor(None, "--json") == 0
    assert report(capsys)["pi"]["status"] == "ok"


def test_pi_finds_the_skill_in_the_shared_agents_directory(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    _pi_extension(home, "// enmaas output guard for pi.")
    shared = home.root / ".agents" / "skills" / "enmaas"
    shared.mkdir(parents=True)
    (shared / "SKILL.md").write_text("skill", encoding="utf-8")
    assert home.doctor(None, "--json") == 0
    assert report(capsys)["pi"]["status"] == "ok"


def test_a_file_at_the_extension_path_that_is_not_the_guard_does_not_count(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    _pi_extension(home, "// something else")
    assert home.doctor(None, "--json") == 0
    check = report(capsys)["pi"]
    assert check["status"] == "warn"
    assert check["detail"] == "the skill and the output guard are not installed by the installer"


def test_pi_honours_its_directory_override(
    home: Home, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home.set_up()
    elsewhere = home.root / "pi-elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(elsewhere))
    assert home.doctor(None, "--json") == 0
    assert report(capsys)["pi"]["status"] == "warn"


# The report itself


def test_the_json_report_counts_and_lists_every_check(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.doctor(catalog(DEFAULT), "--json") == 1
    obj = json.loads(capsys.readouterr().out)
    assert obj["status"] == "fail"
    assert obj["problems"] == 2
    assert [check["name"] for check in obj["checks"]][:6] == [
        "command",
        "config",
        "gateway",
        "key",
        "catalog",
        "default model",
    ]
    for check in obj["checks"]:
        assert set(check) == {"name", "status", "detail", "fix"}
        assert check["status"] in {"ok", "warn", "fail", "skip"}


def test_a_warning_does_not_fail_the_command() -> None:
    checks = [Check("a", "ok", "fine"), Check("b", "warn", "hmm", "do this")]
    assert exit_code(checks) == 0
    assert summary(checks) == "1 warning."
    assert format_report(checks) == (
        "enmaas doctor\n  ok    a  fine\n  warn  b  hmm\n           fix: do this\n\n1 warning."
    )


def test_the_summary_counts() -> None:
    ok, warn, fail = Check("a", "ok", ""), Check("b", "warn", ""), Check("c", "fail", "")
    assert summary([ok]) == "Everything checked is in order."
    assert summary([fail]) == "1 problem."
    assert summary([fail, warn, warn]) == "1 problem and 2 warnings."
    assert summary([fail, fail]).startswith("2 problems. Fix the problems from the top")
    assert exit_code([ok, fail]) == 1
