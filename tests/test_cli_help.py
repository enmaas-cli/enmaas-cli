"""Every flag says what it does, and a bare `enmaas` shows the way in."""

from __future__ import annotations

import argparse

import pytest

from enmaas_cli.cli import build_parser, main


def _commands() -> dict[str, argparse.ArgumentParser]:
    parser = build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("the parser has no commands")


def test_every_command_has_a_one_line_description() -> None:
    parser = build_parser()
    listed = {
        choice.dest: choice.help
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
        for choice in action._choices_actions
    }
    assert set(listed) == set(_commands())
    assert all(listed.values()), listed


@pytest.mark.parametrize("command", sorted(_commands()))
def test_every_flag_of_a_command_has_help_text(command: str) -> None:
    missing = [
        "/".join(action.option_strings) or action.dest
        for action in _commands()[command]._actions
        if not action.help
    ]
    assert missing == [], f"`enmaas {command} --help` shows these with no description"


def test_every_global_flag_has_help_text() -> None:
    missing = [
        "/".join(action.option_strings)
        for action in build_parser()._actions
        if action.option_strings and not action.help
    ]
    assert missing == []


def test_enmaas_with_no_command_prints_the_whole_help_and_exits_1(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as caught:
        main([])
    assert caught.value.code == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("usage: enmaas ")
    # The commands, and where to start.
    for command in _commands():
        assert f"    {command} " in captured.err
    assert "first steps:" in captured.err
    assert "enmaas models" in captured.err
    assert "the following arguments are required" not in captured.err


def test_an_unknown_command_is_still_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["frobnicate"])
    assert caught.value.code == 1
    assert "invalid choice" in capsys.readouterr().err
