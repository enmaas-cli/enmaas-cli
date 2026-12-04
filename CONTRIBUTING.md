# Contributing

## Branch protection

This repository is public, so GitHub rulesets are available and `main` is
protected by one. Direct pushes to `main` are refused. The rules in force:

- require a pull request before merging
- dismiss stale approvals when new commits are pushed
- require the `check (3.11)`, `check (3.12)`, `check (3.13)`, `check (3.14)` and `install` status checks
- block force pushes and branch deletion

Approving reviews are not required, because a single maintainer would have to
bypass the rule on every merge, and a gate that is bypassed by habit protects
nothing. Review stays a convention. Raise the required approval count to one as
soon as a second maintainer can review.

The ruleset has no bypass actors. That is deliberate: the plugin this
repository ships registers a `PreToolUse` hook, so whoever controls `main`
controls code that runs in every consumer's agent session. The pull request and
the status checks are the control that protects them, and an owner-shaped hole
in it would protect them a good deal less.

Release tags are protected too, so a published tag cannot be moved after the
fact. Consumers that pin a tag and a commit SHA get the commit they pinned.

## Workflow

Branch, open a pull request, let CI run, merge when it is green.

CI runs lint, format, strict type checking and the test suite on Python 3.11,
3.12, 3.13 and 3.14, and runs the installer end to end in a throwaway home. The 3.11 job exists because that is the declared floor and the
version a colleague on an older distribution is most likely to have.

## Set up

You need Python 3.11 or newer, `git`, and [ripgrep](https://github.com/BurntSushi/ripgrep)
(`rg`). Then:

```bash
make setup
```

That makes `.venv` with the linter, the type checker and the test tools, using
`uv` when you have it and the `venv` module otherwise. You do not need to
activate it: every `make` target uses `.venv` when it is there.

ripgrep is needed by one test. The output guard asks ripgrep which files a search
would cover, and that test checks the answer. Without `rg` on your `PATH` the
test is skipped and the run says why. CI installs ripgrep, so the case always
runs there. Install it with `sudo apt install ripgrep`, `sudo dnf install
ripgrep` or `brew install ripgrep`.

## Before you push

```bash
make check
```

That runs `ruff check`, `ruff format --check`, `mypy` in strict mode, and
`pytest`. All four must pass. If you touched `install.sh`, its settings helper,
or anything it copies, also run `make check-install`; it installs into a throwaway home and checks every
step, including a second run and `--uninstall`. Run it without redirecting output: a chain of
checks whose failure is hidden is worse than no chain, and that mistake has
already been made once in this repository's history.

`make check` runs the tests in a scratch home with a short temporary directory,
and removes both afterwards. Two things follow that you would otherwise have to
arrange yourself:

- No test writes to your own enmaas state in `~/.local/state/enmaas/`.
- The tests do not depend on the length of `TMPDIR`. Some compare an error line
  that enmaas cuts to 200 characters and that holds a path under the temporary
  directory, so a long `TMPDIR` makes them fail.

If you run `pytest` yourself, arrange both:

```bash
scratch="$(mktemp -d /tmp/enmaas-test.XXXXXX)"
HOME="$scratch/home" XDG_STATE_HOME="$scratch/state" pytest --basetemp="$scratch/t"
```

## Working here with an AI assistant

If your assistant has the enmaas output guard installed, the guard is active in
this checkout too. It denies a read of a protected answer file, and it finds
protection records by the directory name `.enmaas-output`. Two rules keep the
checkout workable:

- Never commit a directory named `.enmaas-output`. It protects the files beside
  it in every clone, and the guard then denies every recursive search of the
  repository. A fixture that needs protection records keeps them under another
  name, and the test renames its copy. `tests/data/v0.7.1-map` is the example,
  and `tests/test_checkout_is_searchable.py` fails if one is committed.
- An answer file you make while trying the CLI protects itself where it lies. If
  searches of the checkout start being denied, look for an untracked
  `.enmaas-output` directory and remove it, or write your trial answers outside
  the checkout.

Installer settings edits live in `src/enmaas_cli/hostconfig.py`.
`scripts/install_helper.py` loads it by path without importing the CLI package.
The helper shares URL rules with `gateway.py` and keeps the installer messages.
`tests/test_hostconfig.py` checks complete files, refusals and repeated edits.
To measure its branch coverage:

```bash
python -m coverage run --branch --source=enmaas_cli.hostconfig -m pytest tests/test_hostconfig.py
python -m coverage report -m
```

Live tests hit the real gateway and need a credential. They are deselected by
default and never run in CI:

```bash
pytest -q -m live
```

## Things worth knowing

**Tests must not depend on your machine.** Two bugs here passed locally and
failed on a clean runner: a test that set the wrong environment variable name
and only worked because a real key happened to exist at the fallback path, and
a test that cleared a directory's execute bit, which behaves differently across
filesystems. If a test touches the environment, make it hermetic.

**The ledger records metadata only.** Never add prompt text, response text or
file paths to a usage event. A user should be able to share `usage.jsonl`
without disclosing what they were working on.

**No em dashes or en dashes** in prose, comments or docstrings.
