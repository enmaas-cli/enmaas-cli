"""What to do about a failure, for the failures a new setup runs into.

A gateway's own error says what went wrong on its side. It cannot say what
to change on this one: which file holds the model name, or which command
lists the models that do exist. These hints do. Each one is for a failure
that has a likely cause and one clear fix. A failure with no hint gets none.

A hint is built from values this tool holds, never from a reply.
"""

from __future__ import annotations

from .auth import printable

# The failures a hint knows.
NOT_FOUND = "not-found"
REFUSED = "refused"
UNREACHABLE = "unreachable"

_CLASS_BY_STATUS = {404: NOT_FOUND, 401: REFUSED, 403: REFUSED}


def failure_class(status: int | None, error_kind: str | None) -> str | None:
    """Which hint a failed request calls for, or None.

    `status` is the HTTP status of a request the gateway refused. A gateway
    failure with no status never reached the gateway, or got no answer.
    """
    if error_kind != "GatewayError":
        return None
    if status is None:
        return UNREACHABLE
    return _CLASS_BY_STATUS.get(status)


def message_class(message: str) -> str | None:
    """The same, read from a recorded failure message.

    A `map` run keeps each item's failure as text. The text of a gateway
    failure starts with the status and a colon, or with `transport error:`,
    and both are written by this tool, so the start can be relied on.
    """
    head, _, _ = message.partition(":")
    if head == "transport error":
        return UNREACHABLE
    return _CLASS_BY_STATUS.get(int(head)) if head.isdigit() else None


def shared_class(messages: list[str]) -> str | None:
    """The class every message has, or None when they differ or there are none."""
    classes = {message_class(message) for message in messages}
    return classes.pop() if len(classes) == 1 else None


def _model_fix(model: str, *, model_defaulted: bool, role: str | None) -> str:
    if role is not None:
        return (
            f"Then give the role models this gateway has: add a [routes.{role}] table "
            "with its own ladder to the config file."
        )
    if model_defaulted:
        return (
            f"{model} is the built-in default. Set default_model in the config file to "
            "one of the listed models, or pass one with -m."
        )
    return "Then pass one of them with -m."


def hint(
    failure: str | None,
    *,
    model: str,
    base_url: str,
    model_defaulted: bool = False,
    role: str | None = None,
) -> str | None:
    """One or two sentences on what to do about a failure of this class, or None."""
    model = printable(model)
    if failure == NOT_FOUND:
        return (
            f"A 404 usually means the gateway has no model named {model}. "
            "Run `enmaas models` to list the models it has. "
            + _model_fix(model, model_defaulted=model_defaulted, role=role)
        )
    if failure == REFUSED:
        return (
            "The gateway refused the key. Check the key file against the key you were "
            "given, and that this key may use the model."
        )
    if failure == UNREACHABLE:
        return (
            f"No answer from the gateway at {printable(base_url)}. Check base_url in the "
            "config file or $ENMAAS_BASE_URL, and your network or VPN."
        )
    return None
