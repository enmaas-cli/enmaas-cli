<p align="center">
  <img src="docs/img/flow.svg" alt="How enmaas works: an assistant or a person runs enmaas, which sends the prompt to the EnMaaS gateway, writes the answer to a file and returns only a receipt" width="100%">
</p>

<h1 align="center">enmaas</h1>

<p align="center">
  Delegate bulk and one-shot model work to the Red Hat EnMaaS gateway.<br>
  Answers go to files. Your assistant sees a receipt.
</p>

<p align="center">
  <a href="https://github.com/enmaas-cli/enmaas-cli/actions/workflows/check.yml"><img src="https://github.com/enmaas-cli/enmaas-cli/actions/workflows/check.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue" alt="Python 3.11 to 3.14">
  <img src="https://img.shields.io/badge/license-Apache--2.0-green" alt="Apache 2.0">
  <img src="https://img.shields.io/badge/works%20with-Claude%20Code%20%C2%B7%20Codex-8A2BE2" alt="Works with Claude Code and Codex">
</p>

---

**enmaas** is a command line tool and an agent skill. You, or your coding
assistant, hand it work that is independent per item and needs no tool calls:
classify a few hundred findings, read a long document once, get a second opinion
from another model. It sends the work to a gateway that serves the OpenAI or
Anthropic API shape under `/v1`, writes each answer to a file, and prints a
short receipt. The full answer stays out of the conversation that asked for it.

- **Small context.** A long file is summarised without its text entering the
  session.
- **Cheap bulk work.** `enmaas map` sends items on their own, several at once.
  The default model is free.
- **A guard.** A hook for Claude Code and Codex, and an extension for pi, denies
  what it recognizes as a read of a delegated answer.
- **A ledger.** `enmaas usage` shows what you spent. A token budget can refuse a
  run before it starts.

## What is new in 0.9.0

- **Roles.** `enmaas ask --role NAME` and `enmaas map --role NAME` name a kind
  of work in place of a model. When an answer fails a check, the next model of
  the role is tried inside the same command, so a failure does not come back to
  you to send again. One role ships, `review-code`, and you can define your own.
  This is new, and only one role has a measurement behind it.
- **Answer checks.** `--max-answer-chars` and `--require-text` fail an answer
  that is too long or lacks a marker, beside `--schema`.
- **`enmaas doctor`.** One command checks the whole setup and gives a fix for
  each problem.
- **Any gateway.** A first call that fails says what to change, and
  `default_dialect` handles model names enmaas does not know.
- **pi.** The installer sets up the skill and the guard for pi, beside Claude
  Code and Codex.
- **A first install that works.** The installer no longer needs `uv` or `pipx`.

Read the [changelog](CHANGELOG.md), including its
[Known limits](CHANGELOG.md#known-limits), before you rely on a role or on the
guard.

## Install

```bash
git clone https://github.com/enmaas-cli/enmaas-cli.git
cd enmaas-cli
./install.sh --gateway https://GATEWAY-HOST --key-file ~/.secrets/enmaas
```

The installer sets up the command, the gateway URL, the skill and the guard for
whichever of Claude Code, Codex and pi it finds. Put your key in `~/.secrets/enmaas`
and run `enmaas doctor`, which checks the setup and says what to fix. The
[install guide](INSTALL.md) has every step.

From a Claude Code plugin marketplace that lists this repository:

```
/plugin install enmaas --marketplace <owner>/<repo>
```

The plugin provides the skill and the guard. Add the command separately:

```bash
./install.sh --cli-only --gateway https://GATEWAY-HOST
```

## Use

```bash
# One answer, written to a file
enmaas ask -f docs/reference.md -o /tmp/summary.md -p "Summarise this in ten bullet points."

# One answer file per item
printf '%s\n' '{"id": "a", "n": 7}' '{"id": "b", "n": 12}' > items.jsonl
printf 'Answer EVEN or ODD for each item.\n===PER ITEM===\nNUMBER: {n}\n' > template.txt
enmaas map --items items.jsonl --template template.txt --outdir out

# A role in place of a model: a failed answer goes to the role's next model
enmaas ask --role review-code -f change.diff -p "Review this diff for defects."
enmaas routes                    # the roles, their models and how they have done

enmaas inspect out/a.md          # a bounded preview
enmaas allow-read out/a.md       # you, in your terminal: grant a full read
enmaas usage --since 30          # what you have spent
```

<p align="center">
  <img src="docs/img/receipt.svg" alt="A map receipt: model, batch size, twelve items attempted and ok, output directory, index file, tokens and elapsed time" width="80%">
</p>

`-m MODEL` is optional. The built-in default, `rits/zai-org/glm-5-3`, is free. It
is an EnMaaS model: on another gateway, set `default_model` as the
[reference](docs/reference.md#another-gateway) shows.

## The output guard

<p align="center">
  <img src="docs/img/guard.svg" alt="The guard denies an assistant's attempt to read a protected answer file; enmaas inspect shows a bounded prefix; a person can grant a full read with enmaas allow-read" width="100%">
</p>

The guard denies what it recognizes as a read of a protected answer file,
through the hosts' file tools and the common shell readers. It allows a command
it does not recognize. It guards against accidental reads by a well-behaved
assistant. It is not a sandbox: an assistant that writes its own program to open
the file, or copies the file first, is outside what it checks. Coverage is in
[output protection](skills/enmaas/references/output-protection.md). Open gaps
are in [Known limits](CHANGELOG.md#known-limits).

## Documentation

| | |
|---|---|
| [Install guide](INSTALL.md) | Install, update, remove, troubleshoot |
| [Reference](docs/reference.md) | Every command, flag, config key and exit code |
| [Skill](skills/enmaas/SKILL.md) | What the assistant is told to delegate |
| [Output protection](skills/enmaas/references/output-protection.md) | What the guard covers |
| [Changelog](CHANGELOG.md) | What changed in each release, and known limits |
| [Contributing](CONTRIBUTING.md) | How changes land |
| [Security](SECURITY.md) | How to report a problem |

## Development

```bash
make setup            # .venv with the dev tools; no need to activate it
make check            # ruff, format, mypy strict, pytest in a scratch home
make check-install    # installs into a throwaway HOME and checks every step
make live             # free hosted models; needs ENMAAS_BASE_URL and a key
```

## License

Apache 2.0. See [LICENSE](LICENSE). Maintained by eparenti.
