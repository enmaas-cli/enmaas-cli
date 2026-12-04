"""Mechanical checks on one answer, beyond the schema.

Each check is deterministic: it reads the answer text, or how the reply
stopped, and nothing else. No model judges another model's output.

A failed check raises a subclass of schema.ValidationError, so every place
that already treats a schema failure as a failed answer treats these the
same way. Each failure has its own class, because the ledger records the
class name and a message can hold any word.

The schema check stays in schema.py and is called where it always was.
"""

from __future__ import annotations

from dataclasses import dataclass

from .auth import cut_redacted, printable, redact
from .schema import ValidationError

# The stop reasons that mean the reply ran into its token limit. The same
# two that dialect.py and the receipt read.
TRUNCATED_STOPS = frozenset({"length", "max_tokens"})

# How much of a required text a failure message quotes.
_QUOTED_CHARS = 60


class TruncatedAnswerError(ValidationError):
    """The reply stopped at its token limit, so the answer is cut short."""


class EmptyAnswerError(ValidationError):
    """The answer holds no text, or only whitespace."""


class AnswerTooLongError(ValidationError):
    """The answer holds more characters than the caller allowed."""


class MissingTextError(ValidationError):
    """The answer does not hold a text the caller required."""


@dataclass(frozen=True)
class Checks:
    """The checks one answer must pass. The default applies none.

    `max_chars` counts characters, not bytes. `require_text` is matched
    literally and with case: no pattern syntax. `truncation` fails an answer
    whose reply stopped at the token limit; without it, such an answer is
    kept and the receipt carries a warning. `nonempty` fails an answer with
    no text or only whitespace; without it, such an answer is kept as an
    empty file.
    """

    max_chars: int | None = None
    require_text: tuple[str, ...] = ()
    truncation: bool = False
    nonempty: bool = False

    @property
    def any(self) -> bool:
        return (
            self.max_chars is not None
            or bool(self.require_text)
            or self.truncation
            or self.nonempty
        )


NO_CHECKS = Checks()


def check_answer(text: str, checks: Checks, *, stop: str | None = None, key: str = "") -> None:
    """Raise for the first check the answer fails. Return None when it passes all.

    `stop` is the reply's stop reason. Pass None for one answer split out of
    a batched reply: the stop reason belongs to the whole reply, so it says
    nothing about a single item.

    The order is fixed, cheapest and most specific first. A cut-short answer
    is reported as truncated, not as missing a text it never reached.

    No message quotes the answer. A missing text is quoted from the caller's
    own flag, cut and made printable, with the key removed.
    """
    if checks.truncation and stop in TRUNCATED_STOPS:
        raise TruncatedAnswerError(f"answer was cut short at the token limit ({stop})")
    if checks.nonempty and not text.strip():
        raise EmptyAnswerError("answer is empty")
    if checks.max_chars is not None and len(text) > checks.max_chars:
        raise AnswerTooLongError(
            f"answer is {len(text):,} characters, over the limit of {checks.max_chars:,}"
        )
    for wanted in checks.require_text:
        if wanted not in text:
            shown = cut_redacted(redact(wanted, key), _QUOTED_CHARS)
            more = "..." if len(shown) < len(redact(wanted, key)) else ""
            raise MissingTextError(
                f"answer does not contain the required text {printable(repr(shown + more))}"
            )
