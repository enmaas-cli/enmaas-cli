"""Hints on the failures a new setup runs into, and the default dialect."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from enmaas_cli.cli import main
from enmaas_cli.config import load_config
from enmaas_cli.hints import (
    NOT_FOUND,
    REFUSED,
    UNREACHABLE,
    failure_class,
    hint,
    message_class,
    shared_class,
)

KEY = "sk-hints-test-key-0000"
GATEWAY = "https://gw.example.test"
DEFAULT = "rits/zai-org/glm-5-3"

Handler = Callable[[httpx.Request], httpx.Response]

OK = {
    "choices": [{"finish_reason": "stop", "message": {"content": "fine"}}],
    "usage": {"prompt_tokens": 5, "completion_tokens": 2},
}


def missing(request: httpx.Request) -> httpx.Response:
    return httpx.Response(404, json={"error": {"message": "no such model"}})


def refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("All connection attempts failed")


# Which failures get a hint


@pytest.mark.parametrize(
    ("status", "kind", "expected"),
    [
        (404, "GatewayError", NOT_FOUND),
        (401, "GatewayError", REFUSED),
        (403, "GatewayError", REFUSED),
        (None, "GatewayError", UNREACHABLE),
        (500, "GatewayError", None),
        (429, "GatewayError", None),
        (400, "GatewayError", None),
        (None, "ValidationError", None),
        (None, "EmptyResponseError", None),
        (404, "BadReplyError", None),
        (None, None, None),
    ],
)
def test_the_class_of_a_failed_request(
    status: int | None, kind: str | None, expected: str | None
) -> None:
    assert failure_class(status, kind) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ('404: {"error": "no such model"}', NOT_FOUND),
        ("401: bad key", REFUSED),
        ("403: forbidden", REFUSED),
        ("transport error: ConnectError: refused", UNREACHABLE),
        ("500: down", None),
        ("answer does not contain the required text 'VERDICT:'", None),
        ("response is not valid JSON: Expecting value: line 1", None),
        ("no answer for a in the batched reply", None),
        ("", None),
    ],
)
def test_the_class_of_a_recorded_failure(message: str, expected: str | None) -> None:
    assert message_class(message) == expected


def test_a_run_gets_one_hint_only_when_every_failure_is_alike() -> None:
    assert shared_class(["404: a", "404: b"]) == NOT_FOUND
    assert shared_class(["404: a", "500: b"]) is None
    assert shared_class(["404: a", "answer is empty"]) is None
    assert shared_class(["500: a", "500: b"]) is None
    assert shared_class([]) is None


def test_no_class_means_no_hint() -> None:
    assert hint(None, model="m", base_url=GATEWAY) is None


def test_the_missing_model_hint_names_the_fix_for_how_the_model_was_chosen() -> None:
    named = hint(NOT_FOUND, model="acme/gone", base_url=GATEWAY)
    defaulted = hint(NOT_FOUND, model=DEFAULT, base_url=GATEWAY, model_defaulted=True)
    role = hint(NOT_FOUND, model=DEFAULT, base_url=GATEWAY, role="review-code")
    assert named is not None and defaulted is not None and role is not None
    for text in (named, defaulted, role):
        assert "Run `enmaas models`" in text
    assert "no model named acme/gone" in named
    assert named.endswith("Then pass one of them with -m.")
    assert "is the built-in default. Set default_model in the config file" in defaulted
    assert "add a [routes.review-code] table with its own ladder" in role


def test_the_unreachable_hint_names_the_gateway() -> None:
    text = hint(UNREACHABLE, model="m", base_url=GATEWAY)
    assert text is not None
    assert f"No answer from the gateway at {GATEWAY}." in text
    assert "base_url in the config file or $ENMAAS_BASE_URL" in text


def test_a_hint_prints_a_model_name_inert() -> None:
    text = hint(NOT_FOUND, model="bad\x1b[2Jname\nforged", base_url=GATEWAY)
    assert text is not None
    assert "\x1b" not in text and "\n" not in text


# The commands


class Home:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path
        self.monkeypatch = monkeypatch
        self.config = tmp_path / "config.toml"
        self.config.write_text("", encoding="utf-8")
        self.real_client = httpx.AsyncClient
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
        monkeypatch.setenv("ENMAAS_KEY", KEY)
        monkeypatch.setenv("ENMAAS_BASE_URL", GATEWAY)

    def run(self, handler: Handler, *argv: str) -> int:
        self.requests: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        self.monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda *a, **kw: self.real_client(transport=httpx.MockTransport(record)),
        )
        return main(["--config", str(self.config), *argv])

    def map_args(self, *extra: str) -> list[str]:
        items = self.root / "items.jsonl"
        items.write_text('{"id": "a", "t": "x"}\n{"id": "b", "t": "y"}\n', encoding="utf-8")
        template = self.root / "template.txt"
        template.write_text("T {t}", encoding="utf-8")
        argv = ["map", "--items", str(items), "--template", str(template)]
        return [*argv, "--outdir", str(self.root / "out"), "--retries", "0", *extra]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Home:
    return Home(tmp_path, monkeypatch)


def test_the_first_ask_on_another_gateway_says_what_to_change(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    """The built-in default model belongs to one gateway. Elsewhere the first call is a 404."""
    assert home.run(missing, "ask", "-p", "hi", "--retries", "0") == 1
    err = capsys.readouterr().err
    assert f"  model     {DEFAULT}  (default)  (openai dialect)\n" in err
    assert "  error     404: " in err
    assert (
        f"  hint      A 404 usually means the gateway has no model named {DEFAULT}. "
        "Run `enmaas models` to list the models it has. "
        f"{DEFAULT} is the built-in default. Set default_model in the config file to one "
        "of the listed models, or pass one with -m.\n"
    ) in err


def test_the_json_object_carries_the_hint(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    assert home.run(missing, "ask", "-p", "hi", "--retries", "0", "--json") == 1
    obj = json.loads(capsys.readouterr().out)
    assert obj["status"] == "error"
    assert obj["hint"].startswith("A 404 usually means the gateway has no model named")


def test_a_shipped_role_on_another_gateway_says_how_to_give_it_models(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.run(missing, "ask", "--role", "review-code", "-p", "hi", "--retries", "0") == 1
    err = capsys.readouterr().err
    assert "add a [routes.review-code] table with its own ladder to the config file." in err


def test_an_unreachable_gateway_is_named(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    assert home.run(refuse, "ask", "-p", "hi", "--retries", "0") == 1
    err = capsys.readouterr().err
    assert f"  hint      No answer from the gateway at {GATEWAY}." in err


def test_models_names_an_unreachable_gateway(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.run(refuse, "models") == 1
    err = capsys.readouterr().err
    assert err.startswith("error: All connection attempts failed. No answer from the gateway at")
    assert GATEWAY in err


def test_models_json_keeps_the_error_object_shape(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.run(refuse, "models", "--json") == 1
    obj = json.loads(capsys.readouterr().out)
    assert set(obj) == {"status", "error"}
    assert GATEWAY in obj["error"]


def test_models_with_no_catalog_points_at_the_base_url(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.run(missing, "models") == 1
    err = capsys.readouterr().err
    assert "has no /v1/models. Check that base_url is the gateway root, without /v1" in err
    assert "no model named" not in err


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_says_to_check_the_key(
    home: Home, capsys: pytest.CaptureFixture[str], status: int
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="denied")

    assert home.run(handler, "ask", "-p", "hi", "--retries", "0") == 1
    assert "  hint      The gateway refused the key." in capsys.readouterr().err


def test_a_failure_with_no_clear_fix_has_no_hint(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="down")

    assert home.run(handler, "ask", "-p", "hi", "--retries", "0") == 1
    assert "  hint  " not in capsys.readouterr().err
    assert home.run(handler, "ask", "-p", "hi", "--retries", "0", "--json") == 1
    assert "hint" not in json.loads(capsys.readouterr().out)


def test_a_success_has_no_hint(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=OK)

    assert home.run(handler, "ask", "-p", "hi", "--json") == 0
    assert "hint" not in json.loads(capsys.readouterr().out)


def test_map_gives_one_hint_when_every_item_failed_the_same_way(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.run(missing, *home.map_args("-m", "acme/gone", "--dialect", "openai")) == 2
    out = capsys.readouterr().out
    assert out.count("  hint      ") == 1
    assert "no model named acme/gone" in out
    assert out.index("  failure   b") < out.index("  hint      ")


def test_map_json_carries_the_hint(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    argv = home.map_args("-m", "acme/gone", "--dialect", "openai", "--json")
    assert home.run(missing, *argv) == 2
    assert "no model named acme/gone" in json.loads(capsys.readouterr().out)["hint"]


def test_map_gives_no_hint_when_the_failures_differ(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "T x" in request.content.decode():
            return httpx.Response(404, text="gone")
        return httpx.Response(500, text="down")

    assert home.run(handler, *home.map_args("-m", "acme/gone", "--dialect", "openai")) == 2
    assert "  hint  " not in capsys.readouterr().out


# The default dialect


def test_an_unknown_model_name_says_how_to_settle_the_dialect(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    assert home.run(missing, "ask", "-m", "acme/small-1", "-p", "hi") == 1
    err = capsys.readouterr().err
    # Whole, not cut: the fix is the point of the message.
    assert err.strip().endswith(
        'add default_dialect = "openai" to the config file to settle it for every such model.'
    )
    assert home.requests == []


@pytest.mark.parametrize(
    ("dialect", "path"), [("openai", "/v1/chat/completions"), ("anthropic", "/v1/messages")]
)
def test_the_default_dialect_sends_an_unknown_model_name(
    home: Home, capsys: pytest.CaptureFixture[str], dialect: str, path: str
) -> None:
    home.config.write_text(f'default_dialect = "{dialect}"\n', encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/messages":
            body: dict[str, Any] = {
                "content": [{"type": "text", "text": "fine"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 5, "output_tokens": 2},
            }
            return httpx.Response(200, json=body)
        return httpx.Response(200, json=OK)

    assert home.run(handler, "ask", "-m", "acme/small-1", "-p", "hi") == 0
    assert [request.url.path for request in home.requests] == [path]
    assert f"  model     acme/small-1  ({dialect} dialect)\n" in capsys.readouterr().out


def test_the_default_dialect_does_not_change_a_model_the_rules_know(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.config.write_text('default_dialect = "anthropic"\n', encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=OK)

    assert home.run(handler, "ask", "-m", "gpt-6-sol", "-p", "hi") == 0
    assert [request.url.path for request in home.requests] == ["/v1/chat/completions"]
    capsys.readouterr()


def test_the_flag_and_a_model_override_win_over_the_default(
    home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    home.config.write_text(
        'default_dialect = "anthropic"\n[dialect_overrides]\n"acme/a" = "openai"\n',
        encoding="utf-8",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=OK)

    assert home.run(handler, "ask", "-m", "acme/a", "-p", "hi") == 0
    assert home.run(handler, "ask", "-m", "acme/b", "--dialect", "openai", "-p", "hi") == 0
    assert [request.url.path for request in home.requests] == ["/v1/chat/completions"]
    capsys.readouterr()


def test_the_default_dialect_applies_to_map(home: Home, capsys: pytest.CaptureFixture[str]) -> None:
    home.config.write_text('default_dialect = "openai"\n', encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=OK)

    assert home.run(handler, *home.map_args("-m", "acme/small-1")) == 0
    capsys.readouterr()


@pytest.mark.parametrize("value", ['"grpc"', "3", "true", '["openai"]'])
def test_a_default_dialect_that_is_not_one_is_ignored_with_a_warning(
    tmp_path: Path, value: str
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(f"default_dialect = {value}\n", encoding="utf-8")
    config = load_config(path)
    assert config.default_dialect is None
    assert any("default_dialect must be" in warning for warning in config.warnings)


def test_no_default_dialect_is_the_default(tmp_path: Path) -> None:
    assert load_config(tmp_path / "absent.toml").default_dialect is None
