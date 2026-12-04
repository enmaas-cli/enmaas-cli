"""The routing table: the packaged file, the [routes] config table and `enmaas routes`."""

import json
from importlib import resources
from pathlib import Path

import pytest

from enmaas_cli.cli import main
from enmaas_cli.config import ConfigError, load_config
from enmaas_cli.routes import (
    CONTENT_CHECKS,
    Route,
    RouteError,
    effective_routes,
    format_routes,
    packaged_routes,
    parse_routes,
    routes_json,
)

GLM = "rits/zai-org/glm-5-3"
FLASH = "rits/deepseek-ai/DeepSeek-V4.1-Flash-1017"


def write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


# The packaged table


def test_the_packaged_table_is_a_package_resource() -> None:
    """Read the way an installed wheel reads it, not by a path in the checkout."""
    assert resources.files("enmaas_cli").joinpath("routes.toml").is_file()


def test_the_packaged_table_holds_the_measured_role() -> None:
    routes = packaged_routes()
    assert routes["review-code"] == Route(
        name="review-code",
        ladder=(GLM,),
        require=(),
        evidence=routes["review-code"].evidence,
        source="packaged",
    )
    assert routes["review-code"].evidence


def test_every_packaged_role_states_its_evidence() -> None:
    for route in packaged_routes().values():
        assert route.evidence, route.name


# Parsing


def test_a_role_with_one_model_is_pinned() -> None:
    routes = parse_routes({"draft": {"ladder": [GLM]}}, source="config")
    assert routes["draft"].pinned
    assert routes["draft"].source == "config"
    assert routes["draft"].require == ()
    assert routes["draft"].evidence == ""


def test_a_role_with_two_models_and_a_content_check_is_not_pinned() -> None:
    routes = parse_routes(
        {"extract": {"ladder": [FLASH, GLM], "require": ["schema"], "evidence": "none yet"}},
        source="config",
    )
    assert routes["extract"].ladder == (FLASH, GLM)
    assert routes["extract"].require == ("schema",)
    assert not routes["extract"].pinned


@pytest.mark.parametrize("check", CONTENT_CHECKS)
def test_each_content_check_can_be_required(check: str) -> None:
    routes = parse_routes({"r": {"ladder": [FLASH, GLM], "require": [check]}}, source="config")
    assert routes["r"].require == (check,)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("glm", "must be a table of roles"),
        ({"r": "glm"}, r"\[routes.r\] must be a table"),
        ({"r": {}}, "needs a ladder"),
        ({"r": {"ladder": []}}, "needs a ladder"),
        ({"r": {"ladder": GLM}}, "needs a ladder"),
        ({"r": {"ladder": [3]}}, "not a model id"),
        ({"r": {"ladder": [""]}}, "not a model id"),
        ({"r": {"ladder": ["two words"]}}, "not a model id"),
        ({"r": {"ladder": ["bell\x07"]}}, "not a model id"),
        ({"r": {"ladder": [GLM, GLM], "require": ["schema"]}}, "same model more than once"),
        ({"r": {"ladder": [GLM], "require": "schema"}}, "require must be a list"),
        ({"r": {"ladder": [GLM], "require": ["judge"]}}, "unknown check"),
        ({"r": {"ladder": [GLM], "require": [["schema"]]}}, "unknown check"),
        ({"r": {"ladder": [GLM], "require": ["schema", "schema"]}}, "same check more than once"),
        ({"r": {"ladder": [GLM], "evidence": 3}}, "evidence must be a string"),
        ({"r": {"ladder": [GLM], "laddr": [FLASH]}}, r"unknown key\(s\) in \[routes.r\]: laddr"),
        ({"r": {"ladder": [FLASH, GLM]}}, "at least one content check"),
        ({"r": {"ladder": [FLASH, GLM], "require": []}}, "at least one content check"),
        ({"Review": {"ladder": [GLM]}}, "role name"),
        ({"a b": {"ladder": [GLM]}}, "role name"),
        ({"-a": {"ladder": [GLM]}}, "role name"),
        ({"a--b": {"ladder": [GLM]}}, "role name"),
        ({"": {"ladder": [GLM]}}, "role name"),
    ],
)
def test_a_table_that_cannot_be_used_is_rejected(value: object, message: str) -> None:
    with pytest.raises(RouteError, match=message):
        parse_routes(value, source="config")


def test_a_rejected_value_is_printed_inert() -> None:
    """A control character in a config value must not reach the terminal."""
    with pytest.raises(RouteError) as caught:
        parse_routes({"r": {"ladder": ["a\x1b[2Jb"]}}, source="config")
    assert "\x1b" not in str(caught.value)


# The config


def test_a_config_without_routes_has_none(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path, "concurrency = 2\n"))
    assert config.routes == {}
    assert config.warnings == []


def test_the_config_reads_its_roles(tmp_path: Path) -> None:
    config = load_config(
        write_config(
            tmp_path,
            f'[routes.extract]\nladder = ["{FLASH}", "{GLM}"]\nrequire = ["schema"]\n',
        )
    )
    assert config.routes["extract"].ladder == (FLASH, GLM)
    assert config.routes["extract"].source == "config"
    assert config.warnings == []


@pytest.mark.parametrize(
    "text",
    [
        'routes = "glm"\n',
        "[routes.extract]\n",
        f'[routes.extract]\nladder = ["{FLASH}", "{GLM}"]\n',
        f'[routes.extract]\nladder = ["{GLM}"]\nmodel = "x"\n',
    ],
)
def test_a_malformed_routes_table_stops_the_config_loading(tmp_path: Path, text: str) -> None:
    """Fatal, as [budget] is. A dropped role would send work to another model."""
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, text))


def test_a_configured_role_replaces_the_packaged_one_whole() -> None:
    configured = parse_routes(
        {"review-code": {"ladder": ["gpt-6-sol"]}},
        source="config",
    )
    route = effective_routes(configured)["review-code"]
    assert route.ladder == ("gpt-6-sol",)
    assert route.source == "config"
    # Not inherited from the packaged role.
    assert route.evidence == ""


def test_a_configured_role_is_added_beside_the_packaged_ones() -> None:
    configured = parse_routes({"draft": {"ladder": [GLM]}}, source="config")
    routes = effective_routes(configured)
    assert list(routes) == sorted(routes)
    assert routes["draft"].source == "config"
    assert routes["review-code"].source == "packaged"


def test_no_configured_roles_leaves_the_packaged_table() -> None:
    assert effective_routes({}) == dict(sorted(packaged_routes().items()))


# Output


def test_the_text_marks_source_pinning_and_order() -> None:
    routes = parse_routes(
        {
            "extract": {"ladder": [FLASH, GLM], "require": ["schema", "anchor"], "evidence": "e1"},
            "draft": {"ladder": [GLM]},
        },
        source="config",
    )
    assert format_routes(routes) == (
        "extract  (config)\n"
        f"  1. {FLASH}\n"
        f"  2. {GLM}\n"
        "  requires  schema, anchor\n"
        "  evidence  e1\n"
        "\n"
        "draft  (config)  (pinned)\n"
        f"  1. {GLM}"
    )


def test_the_text_prints_evidence_inert() -> None:
    routes = parse_routes(
        {"draft": {"ladder": [GLM], "evidence": "line one\nforged  (packaged)\x1b[2J"}},
        source="config",
    )
    text = format_routes(routes)
    assert "\x1b" not in text
    assert len(text.splitlines()) == 3


def test_an_empty_table_says_so() -> None:
    assert format_routes({}) == "No roles are defined."


def test_the_json_carries_every_field() -> None:
    routes = parse_routes(
        {"extract": {"ladder": [FLASH, GLM], "require": ["schema"], "evidence": "e1"}},
        source="config",
    )
    assert routes_json(routes) == [
        {
            "role": "extract",
            "source": "config",
            "ladder": [FLASH, GLM],
            "pinned": False,
            "require": ["schema"],
            "evidence": "e1",
        }
    ]


# The command


def test_routes_needs_no_gateway_and_no_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("ENMAAS_KEY", raising=False)
    assert main(["--config", str(tmp_path / "absent.toml"), "routes"]) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("review-code  (packaged)  (pinned)\n")
    assert f"  1. {GLM}\n" in captured.out
    assert captured.err == ""


def test_routes_shows_configured_roles(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = write_config(
        tmp_path,
        f'[routes.extract]\nladder = ["{FLASH}", "{GLM}"]\nrequire = ["schema"]\n'
        '[routes.review-code]\nladder = ["gpt-6-sol"]\n',
    )
    assert main(["--config", str(config), "routes", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [(row["role"], row["source"], row["ladder"]) for row in rows] == [
        ("extract", "config", [FLASH, GLM]),
        ("review-code", "config", ["gpt-6-sol"]),
    ]


def test_routes_with_a_malformed_table_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path, f'[routes.extract]\nladder = ["{FLASH}", "{GLM}"]\n')
    assert main(["--config", str(config), "routes"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "at least one content check" in captured.err


def test_routes_json_with_a_malformed_table_prints_the_error_object(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path, "[routes.extract]\n")
    assert main(["--config", str(config), "routes", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "error"


@pytest.mark.parametrize("command", [["usage"], ["routes"]])
def test_a_malformed_routes_table_stops_other_commands_too(
    tmp_path: Path, command: list[str]
) -> None:
    """One rule for the whole file: no command runs on a config it cannot trust."""
    config = write_config(tmp_path, 'routes = "glm"\n')
    assert main(["--config", str(config), *command]) == 1
