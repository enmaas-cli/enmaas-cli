"""`enmaas doctor`: check a setup end to end and say what to fix.

A new setup can be wrong in several places at once: no gateway URL, a key
in the wrong file, a default model the gateway does not have, a role whose
models it does not have, a guard that was never registered. Each of those
shows up later as a different error from a different command. This module
looks at all of them in one pass, in the order a person would fix them.

It reports and changes nothing. Every check is a function of plain values,
so the command line does the reading and the asking, and the checks can be
tested without a gateway. Nothing from the key or from a reply is printed.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .auth import printable
from .config import Config
from .dialect import has_known_dialect
from .hostconfig import GUARD_ID
from .routes import Route
from .routing import is_free

Status = Literal["ok", "warn", "fail", "skip"]

# How many catalog models to name when suggesting one.
_SUGGESTIONS = 5
# A settings file larger than this is not searched for the guard. A real one
# is a few kilobytes.
_MAX_SETTINGS_BYTES = 4 << 20


@dataclass(frozen=True)
class Check:
    """One line of the report: what was looked at, how it is, and the fix when it is not."""

    name: str
    status: Status
    detail: str
    fix: str | None = None


@dataclass
class Facts:
    """What the command line found out before any check runs.

    Each `*_error` is the message to show when that step failed. A step
    that depends on a failed one is not attempted: with no gateway URL
    there is no catalog to ask for, and its error stays None.
    """

    version: str
    python: str
    config_path: Path
    config: Config | None = None
    config_error: str | None = None
    gateway: str | None = None
    gateway_source: str | None = None
    gateway_error: str | None = None
    key_source: str | None = None
    key_warning: str | None = None
    key_error: str | None = None
    # Model ids the gateway lists. None when the catalog was not fetched.
    catalog: frozenset[str] | None = None
    catalog_error: str | None = None
    routes: dict[str, Route] = field(default_factory=dict)
    state_dir: Path = Path()
    state_writable: bool = True


def _shown(path: Path) -> str:
    """A path with the home directory written as ~, printable."""
    try:
        return printable("~/" + str(path.relative_to(Path.home())))
    except ValueError:
        return printable(str(path))


def _suggest(catalog: frozenset[str]) -> str:
    names = sorted(catalog)[:_SUGGESTIONS]
    more = f", and {len(catalog) - len(names)} more" if len(catalog) > len(names) else ""
    return ", ".join(printable(name) for name in names) + more


def _command(facts: Facts) -> Check:
    return Check("command", "ok", f"enmaas {facts.version}, Python {facts.python}")


def _config(facts: Facts) -> Check:
    path = _shown(facts.config_path)
    if facts.config_error is not None:
        return Check("config", "fail", facts.config_error, f"Fix {path}, then run this again.")
    if not facts.config_path.exists():
        return Check("config", "ok", f"no file at {path}, so the defaults apply")
    warnings = facts.config.warnings if facts.config is not None else []
    if warnings:
        return Check(
            "config", "warn", f"{path}: {printable(warnings[0])}", "Fix or remove that key."
        )
    return Check("config", "ok", path)


def _gateway(facts: Facts) -> Check:
    if facts.gateway_error is not None:
        # The full message names the same fixes as the line below it.
        unset = facts.gateway_error.startswith("no gateway URL configured")
        return Check(
            "gateway",
            "fail",
            "no gateway URL is set" if unset else facts.gateway_error,
            f'Add base_url = "https://GATEWAY-HOST" to {_shown(facts.config_path)}, '
            "or run ./install.sh --gateway https://GATEWAY-HOST.",
        )
    if facts.gateway is None:
        return Check("gateway", "skip", "not checked")
    return Check("gateway", "ok", f"{printable(facts.gateway)} (from {facts.gateway_source})")


def _key(facts: Facts) -> Check:
    if facts.key_error is not None:
        return Check(
            "key",
            "fail",
            facts.key_error,
            "Put the key your organization gave you in that file, on one line, "
            "readable only by you (chmod 600).",
        )
    if facts.key_source is None:
        return Check("key", "skip", "not checked")
    # The source is the name of the environment variable, or a file's path.
    where = facts.key_source
    where = _shown(Path(where)) if os.sep in where else f"${printable(where)}"
    if facts.key_warning is not None:
        return Check("key", "warn", f"found in {where}: {facts.key_warning}")
    return Check("key", "ok", f"found in {where}")


def _catalog(facts: Facts) -> Check:
    if facts.catalog_error is not None:
        return Check("catalog", "fail", facts.catalog_error)
    if facts.catalog is None:
        return Check("catalog", "skip", "not asked for: fix the gateway URL and the key first")
    if not facts.catalog:
        return Check("catalog", "warn", "the gateway answered and lists no models")
    return Check(
        "catalog", "ok", f"the gateway accepted the key and lists {len(facts.catalog)} models"
    )


def _dialect_known(model: str, config: Config) -> bool:
    return (
        has_known_dialect(model)
        or model in config.dialect_overrides
        or config.default_dialect is not None
    )


def _default_model(facts: Facts) -> Check:
    config = facts.config
    if config is None:
        return Check("default model", "skip", "not checked: the config file could not be read")
    model = printable(config.default_model)
    if facts.catalog and config.default_model not in facts.catalog:
        return Check(
            "default model",
            "fail",
            f"{model} is not a model this gateway has",
            f'Add default_model = "..." to {_shown(facts.config_path)} with one of: '
            f"{_suggest(facts.catalog)}. Until then, every call needs -m.",
        )
    if not _dialect_known(config.default_model, config):
        return Check(
            "default model",
            "fail",
            f"enmaas cannot tell which API shape {model} speaks",
            f'Add default_dialect = "openai" (or "anthropic") to {_shown(facts.config_path)}.',
        )
    checked = "" if facts.catalog else " (not checked against the catalog)"
    return Check("default model", "ok", f"{model}{checked}")


def _role(route: Route, facts: Facts) -> Check:
    name = f"role {route.name}"
    config = facts.config or Config()
    missing = [m for m in route.ladder if facts.catalog and m not in facts.catalog]
    if missing:
        return Check(
            name,
            "warn",
            f"the gateway does not have {', '.join(printable(m) for m in missing)}",
            f"To use this role, add a [routes.{route.name}] table to "
            f"{_shown(facts.config_path)} with models the gateway has.",
        )
    unknown = [m for m in route.ladder if not _dialect_known(m, config)]
    if unknown:
        return Check(
            name,
            "warn",
            f"enmaas cannot tell which API shape {printable(unknown[0])} speaks",
            f'Add default_dialect = "openai" (or "anthropic") to {_shown(facts.config_path)}.',
        )
    paid = [m for m in route.ladder if not is_free(m, config.prices)]
    if len(paid) == len(route.ladder):
        return Check(
            name,
            "warn",
            "none of its models is known to be free, so it runs only with --allow-paid",
            "Give a free model a price of zero under [prices] in the config file.",
        )
    models = "1 model" if route.pinned else f"{len(route.ladder)} models"
    skipped = f", {len(paid)} of them skipped unless --allow-paid" if paid else ""
    return Check(name, "ok", f"{models}{skipped}")


def _state(facts: Facts) -> Check:
    path = _shown(facts.state_dir)
    if facts.state_writable:
        return Check("state", "ok", f"{path} can be written")
    return Check(
        "state",
        "fail",
        f"{path} cannot be written, so no answer and no usage can be saved",
        "Fix its permissions, or free disk space.",
    )


def _mentions_guard(path: Path) -> bool:
    try:
        if path.stat().st_size > _MAX_SETTINGS_BYTES:
            return False
        return GUARD_ID in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


# The first line of the pi extension install.sh writes.
_PI_MARK = "// enmaas output guard for pi."


def _is_pi_extension(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return handle.readline(200).startswith(_PI_MARK)
    except OSError:
        return False


def _host(name: str, directory: Path, *, skill: bool, guard: bool) -> Check:
    """Whether one assistant has the skill and the guard the installer puts there."""
    if not directory.is_dir():
        return Check(name, "skip", f"not installed here (no {_shown(directory)})")
    if skill and guard:
        return Check(name, "ok", "the skill and the output guard are installed")
    absent = [
        part for part, present in (("the skill", skill), ("the output guard", guard)) if not present
    ]
    verb = "are" if len(absent) == 2 else "is"
    return Check(
        name,
        "warn",
        f"{' and '.join(absent)} {verb} not installed by the installer",
        "Run ./install.sh in a clone of enmaas-cli. If a plugin supplies them, this is fine.",
    )


def host_checks(env: Mapping[str, str], home: Path) -> list[Check]:
    """One check per assistant the installer knows."""
    claude = Path(env.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    codex = Path(env.get("CODEX_HOME") or home / ".codex")
    pi = Path(env.get("PI_CODING_AGENT_DIR") or home / ".pi" / "agent")

    def skill(directory: Path) -> bool:
        return (directory / "skills" / "enmaas" / "SKILL.md").is_file()

    return [
        _host(
            "Claude Code",
            claude,
            skill=skill(claude),
            guard=_mentions_guard(claude / "settings.json"),
        ),
        _host("Codex", codex, skill=skill(codex), guard=_mentions_guard(codex / "config.toml")),
        # Pi also reads skills from ~/.agents/skills, and its guard is an
        # extension file, not an entry in a settings file.
        _host(
            "pi",
            pi,
            skill=skill(pi) or skill(home / ".agents"),
            guard=_is_pi_extension(pi / "extensions" / "enmaas-guard.ts"),
        ),
    ]


def _ripgrep() -> Check:
    if shutil.which("rg") is not None:
        return Check("ripgrep", "ok", "on PATH")
    return Check(
        "ripgrep",
        "warn",
        "rg is not on PATH. The output guard then cannot tell which files a search skips, "
        "so it denies more searches than it needs to",
        "Install ripgrep: sudo apt install ripgrep, sudo dnf install ripgrep or "
        "brew install ripgrep.",
    )


def run_checks(
    facts: Facts, env: Mapping[str, str] | None = None, home: Path | None = None
) -> list[Check]:
    """Every check, in the order a person would fix them."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    checks = [
        _command(facts),
        _config(facts),
        _gateway(facts),
        _key(facts),
        _catalog(facts),
        _default_model(facts),
        *(_role(route, facts) for route in facts.routes.values()),
        _state(facts),
        *host_checks(env, home),
        _ripgrep(),
    ]
    return checks


_MARKS = {"ok": "ok  ", "warn": "warn", "fail": "FAIL", "skip": "--  "}


def summary(checks: list[Check]) -> str:
    """One line: how many problems and warnings."""
    problems = sum(check.status == "fail" for check in checks)
    warnings = sum(check.status == "warn" for check in checks)
    if not problems and not warnings:
        return "Everything checked is in order."

    def count(number: int, word: str) -> str:
        return f"{number} {word}{'' if number == 1 else 's'}"

    parts = [
        count(number, word)
        for number, word in ((problems, "problem"), (warnings, "warning"))
        if number
    ]
    tail = " Fix the problems from the top: a later one is often caused by an earlier one."
    return " and ".join(parts) + "." + (tail if problems > 1 else "")


def format_report(checks: list[Check]) -> str:
    """The report as text."""
    width = max(len(check.name) for check in checks)
    lines = ["enmaas doctor"]
    for check in checks:
        lines.append(f"  {_MARKS[check.status]}  {check.name:<{width}}  {check.detail}")
        if check.fix is not None:
            lines.append(f"        {'':<{width}}  fix: {check.fix}")
    lines += ["", summary(checks)]
    return "\n".join(lines)


def report_json(checks: list[Check]) -> dict[str, Any]:
    """The report as one object."""
    return {
        "status": "fail" if exit_code(checks) else "ok",
        "problems": sum(check.status == "fail" for check in checks),
        "warnings": sum(check.status == "warn" for check in checks),
        "checks": [
            {"name": check.name, "status": check.status, "detail": check.detail, "fix": check.fix}
            for check in checks
        ],
    }


def exit_code(checks: list[Check]) -> int:
    """1 when any check failed. A warning does not fail the command."""
    return int(any(check.status == "fail" for check in checks))
