# Install enmaas

This guide takes about ten minutes. It covers a Linux or macOS machine with
Claude Code, Codex, pi, any of them together, or none.

## Before you start

You need:

- Python 3.11 or newer on your `PATH` as `python3`. Check with `python3 --version`.
- `git`.
- Nothing else, as a rule. The installer uses `uv` or `pipx` when you have one.
  When you have neither, it makes the command its own Python environment. On
  Debian and Ubuntu that needs one package first, because their Python comes
  without the part that makes environments: `sudo apt install python3-venv`.
  The installer tells you if it is missing.
- The gateway URL and an API key. Your organization gives you both. The gateway
  is an endpoint that serves the OpenAI or Anthropic API shape under `/v1`, such
  as EnMaaS. Steps 1, 2 and 5 work
  without the key. Steps 4 and 6 need it.
- Network access to GitHub. The repository is public, so `git clone` needs no
  account or credential.

Claude Code, Codex and pi are optional. The CLI works on its own. The installer sets up
the agent pieces for each host whose configuration directory exists (`~/.claude`,
`~/.codex`, `~/.pi/agent`). If you have installed a host but never started it, start it once
before step 2, or run the installer again afterwards.

## 1. Get the code

```bash
git clone https://github.com/enmaas-cli/enmaas-cli.git
cd enmaas-cli
```

## 2. Run the installer

```bash
./install.sh --gateway https://GATEWAY-HOST --key-file ~/.secrets/enmaas
```

Replace `GATEWAY-HOST` with the host your organization gave you. If you leave
`--gateway` out, the installer asks for the URL once. `--key-file` names the file
that will hold your key; the default is `~/.secrets/enmaas`, so you can leave it
out too.

It does five things and prints each one:

1. Installs the `enmaas` command with `uv tool install` (or `pipx`). With
   neither, it makes a Python environment at `~/.local/share/enmaas/venv`,
   installs the command into it, and links `~/.local/bin/enmaas` to it. It checks
   this first, so a machine that cannot install the command learns so before
   anything is written or asked.
2. Writes the gateway URL as `base_url` in `~/.config/enmaas/config.toml`, keeping anything else already in that file.
3. Copies the agent skill into `~/.claude/skills/enmaas/`, `~/.codex/skills/enmaas/` and `~/.pi/agent/skills/enmaas/`, for each host directory that exists. The skill is what teaches the assistant when to delegate and how to handle the results. For pi, a skill already at `~/.agents/skills/enmaas`, where pi reads skills too, is left as it is and no second copy is made.
4. Installs the output guard, a small `PreToolUse` hook, and registers it in `~/.claude/settings.json` and `~/.codex/config.toml`. Pi has no hook file, so there the guard is an extension, one file at `~/.pi/agent/extensions/enmaas-guard.ts`, that runs the same guard script. The guard denies the ordinary file reads an assistant makes on a full answer file, so the answer stays out of its context unless you allow it. It protects against accidental reads; it is not a sandbox. Step 6 shows what that looks like.
5. Checks the key file. If it is missing, the installer still finishes and tells you how to create it. It does not test the key itself; step 4 does.

Options:

| Flag | Effect |
|---|---|
| `--gateway URL` | The gateway URL. Written to the config file. Asked for once if omitted and not already configured. |
| `--key-file PATH` | Where your key is. Default `~/.secrets/enmaas`. A different path is recorded in the config file. |
| `--cli-only` | Install the command only. No skill, no guard. |
| `--skill-only` | Copy the skill and install the guard. No command. Add `--no-hook` for the skill alone. |
| `--no-hook` | Install the command and skill but skip the output guard. |
| `--dry-run` | Print what would happen and change nothing. It names each file it would change and the change, and never prints what the file already holds. |
| `--uninstall` | Remove the command, skill, guard and its registrations. |

The installer is safe to run again at any time. It reinstalls the parts you
selected and keeps every other setting, with one exception. When it registers
the guard in Claude Code's `settings.json`, it removes every `PreToolUse` hook
entry whose command contains the text `enmaas/guard/hooks/pre-tool-use.py`,
including one you wrote yourself. `--dry-run` does not name that entry. It
checks both host files before writing and refuses to touch one it cannot edit
safely.

The installer honours `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `PI_CODING_AGENT_DIR` and
an absolute `XDG_DATA_HOME` if you have set them. The paths in this guide are the defaults.

## 3. Add your key

If you already have the key file (`~/.secrets/enmaas`, or the path you gave
`--key-file`), skip this step.

Create the key file with owner-only permissions, then paste the key into it with
your editor. One line, no quotes, no trailing space. If you passed `--key-file
PATH` in step 2, use that path in place of `~/.secrets/enmaas` below; the CLI
reads the path from the config file and does not fall back to the default.

```bash
mkdir -p -m 700 ~/.secrets
[ -f ~/.secrets/enmaas ] || install -m 600 /dev/null ~/.secrets/enmaas
vi ~/.secrets/enmaas        # or any editor
```

The CLI looks for the key in this order: `--key-file PATH` placed before the
subcommand (as in `enmaas --key-file PATH models`), then `ENMAAS_KEY` in the
environment, then a `key_file` set in the config file, then `~/.secrets/enmaas`.
The default file is the recommended place because every tool and every assistant
session then finds it without any setup.

## 4. Check that it works

```bash
enmaas doctor
```

It checks the whole setup and changes nothing: the config file, the gateway
URL, the key, whether the gateway accepts the key, whether the gateway has the
default model and each role's models, and whether each assistant has the skill
and the guard. Each problem comes with its fix:

```
enmaas doctor
  ok    command           enmaas 0.9.0, Python 3.12.3
  ok    config            ~/.config/enmaas/config.toml
  ok    gateway           https://GATEWAY-HOST (from the config file)
  FAIL  key               no EnMaaS key found: pass --key-file, set $ENMAAS_KEY, or create /home/you/.secrets/enmaas
                          fix: Put the key your organization gave you in that file, on one line, readable only by you (chmod 600).
  --    catalog           not asked for: fix the gateway URL and the key first
```

It asks the gateway for its list of models and makes no model call. Fix what it
reports from the top, and run it again until it reports no problem. A `warn`
line is worth reading and does not stop you.

Then make one small call:

```bash
echo "Reply with the single word OK." | enmaas ask
```

You should see a receipt like this:

```
enmaas ask ok
  model     rits/zai-org/glm-5-3  (default)  (openai dialect)
  output    /home/you/.local/state/enmaas/runs/2026-11-07T18-02-11-9f3a/response.md  (3 B)
  tokens    in 14   out 2
  elapsed   0.9s
  preview   OK
```

If your gateway is not EnMaaS, this call fails with a 404, because the default
model belongs to EnMaaS. The receipt's `hint` line says what to do: pick a model
from `enmaas models` and set it as `default_model` in
`~/.config/enmaas/config.toml`. The [reference](docs/reference.md#another-gateway)
lists the three settings another gateway needs.

The default model is free. The answer went to the file on the `output` line. That
is how every call works: the file holds the answer, the receipt tells you where.
Run directories under `~/.local/state/enmaas/runs/` are removed after 30 days.
Pass `-o PATH` to keep an answer somewhere permanent.

## 5. Finish the host setup

### Claude Code

Start a new Claude Code session, or restart the one you have open, so it reloads
settings. Type `/hooks` and confirm a `PreToolUse` entry whose command runs
`python3 -I -S` on `.../enmaas/guard/hooks/pre-tool-use.py`. The skill loads on its own from
`~/.claude/skills/enmaas/`.

### Codex

Start Codex. It asks you to review and trust the new hook the first time. Approve
it once. If it does not ask, open `~/.codex/config.toml` and confirm the block
between the `# >>> enmaas guard` and `# <<< enmaas guard` lines is present.

### Pi

Run `/reload` in an open pi session, or start a new one. Pi loads the extension
from `~/.pi/agent/extensions/` and the skill from `~/.pi/agent/skills/`. If the
guard script is missing, pi shows a warning when a session starts and the guard
is not active: run `./install.sh` again.

The extension blocks a tool call when the guard denies it, and also when the
guard cannot be run or does not answer in five seconds. A read that was not
checked does not go through.

## 6. Your first delegation

In Claude Code, Codex or pi, from the `enmaas-cli` directory, ask for something that
fits the tool: work that is independent per item, needs no tool calls, and is
useful as a file. For example:

> Use enmaas to summarise docs/reference.md into /tmp/reference-summary.md.

The assistant runs `enmaas ask`, gets a receipt, and tells you where the answer
is. When it tries to read the whole file back, the guard denies the read with a
message that starts `enmaas containment:`. It can preview up to 2,000 characters
with `enmaas inspect PATH`. If you want the assistant to read the whole file, run
this in your own terminal:

```bash
enmaas allow-read /tmp/reference-summary.md
```

That permission stays until the next enmaas call that targets the same path.

For bulk work, the assistant uses `enmaas map` with one output file per item. The
[README](README.md) has a three-item example you can paste, and the
[reference](docs/reference.md) has every flag.

## Update

```bash
cd enmaas-cli
git pull
./install.sh
```

A complete run leaves the command, the skill copy and the guard copy at the same
version. If the run stops partway, fix what it reports and run it again.

## Remove

```bash
./install.sh --uninstall
```

This removes the command, the skill copies, the guard, its two registrations and
the pi extension.
A command the installer put in its own environment is removed with that
environment and its link.
The `PreToolUse` list in `settings.json` keeps any other hooks you had, except a
hook whose command contains the text `enmaas/guard/hooks/pre-tool-use.py`. That
hook is removed too, even if you wrote it yourself, and `--dry-run` does not
name it. If the guard was the only one, an empty list is left so nothing else in the file moves. Your key file, your config file and your past answers stay where
they are. Delete
`~/.secrets/enmaas`, `~/.config/enmaas/` and `~/.local/state/enmaas/` (or
`$XDG_STATE_HOME/enmaas/`) yourself if you want them gone.

## If something fails

| What you see | What it means | What to do |
|---|---|---|
| `The guard runs under the python3 on PATH, which is Python 3.9...` | The guard runs under whatever `python3` your shell finds, and that one is too old. | Put Python 3.11 or newer first on your `PATH`, or run `./install.sh --no-hook` to go without the guard. |
| `Nothing here can install the enmaas command` | There is no `uv`, no `pipx`, and this `python3` cannot make an environment or is older than 3.11. Nothing was changed. | Do one of the things the message lists, then rerun. The quickest is `curl -LsSf https://astral.sh/uv/install.sh \| sh`, which needs no Python packages. On Debian and Ubuntu, `sudo apt install python3-venv` also works. |
| `~/.local/bin/enmaas exists and this installer did not create it` | With no `uv` or `pipx`, the installer links the command there, and something else already is. | Remove that file if you do not need it, or install `uv` or `pipx`, then rerun. |
| `The enmaas command is installed, but your shell will not find it yet` | `~/.local/bin` is not on your `PATH`. | Add `export PATH="$HOME/.local/bin:$PATH"` to `~/.bashrc` or `~/.zshrc` and open a new shell. |
| `~/.pi/agent/extensions/enmaas-guard.ts exists and this installer did not write it` | A file with the extension's name is already there, and its first line is not the installer's. Nothing was changed. | Move it away or rename it, then run the installer again. |
| `enmaas guard is not active: ... was not found` when a pi session starts | The pi extension is installed and the guard script it runs is not. | Run `./install.sh` again. |
| `enmaas guard: timed out checking this tool call` or `enmaas guard: could not run` in pi | The extension could not get an answer from the guard script, so it blocked the call. | Check that `python3` is on the `PATH` pi runs with. Run `enmaas doctor`. |
| `Claude Code: not installed here, skipping` or the same for Codex or pi | That host's configuration directory does not exist yet. | Start the host once, then run `./install.sh` again. |
| `enmaas: command not found` | `~/.local/bin` is not on your `PATH`. | Add it to your shell profile, or run `uv tool update-shell` and open a new shell. |
| `no EnMaaS key found` or `key file does not exist` | Step 3 is missing. | Create the key file at the path the message names, as shown in step 3. |
| `no gateway URL configured` | The config file has no `base_url` and `ENMAAS_BASE_URL` is unset. | Run `./install.sh --gateway https://GATEWAY-HOST`, or add `base_url = "https://GATEWAY-HOST"` to `~/.config/enmaas/config.toml`. |
| `gateway URL is not valid (...)` from `enmaas` | The configured URL or `ENMAAS_BASE_URL` is not a plain `http://` or `https://` address with a host. The reason is in the brackets. | Fix `base_url` in `~/.config/enmaas/config.toml`, or rerun `./install.sh --gateway https://GATEWAY-HOST`. |
| `Gateway URL has no host name`, `must not have a query (?) or a fragment (#)`, or another `Gateway URL ...` line from the installer | The URL you passed cannot be used. The message says why. | Pass the gateway root, such as `https://GATEWAY-HOST`, with no query, fragment or user name. |
| `the enmaas guard block was edited by hand` or `the enmaas guard is registered in config.toml without the enmaas markers` | `~/.codex/config.toml` holds a guard registration the installer did not write as is. | Delete that `[[hooks.PreToolUse]]` table by hand, keep any other hook in its own table outside the markers, then run the installer again. |
| `Could not confirm that enmaas-cli is removed` | `--uninstall` could not list installed tools with `uv` or `pipx`. | Read the tool's error above the line, fix it, and run `./install.sh --uninstall` again. |
| `Could not put the previous copy back at ...` | A skill or guard swap failed and the rollback failed too. The message names where the backup is. | Move the backup to the named path by hand, then run the installer again. |
| `No gateway URL. Run this again with --gateway URL, or set base_url in ~/.config/enmaas/config.toml.` | The installer ran without a terminal to ask on, and no URL was configured. | Pass `--gateway https://GATEWAY-HOST`. |
| `404: ...` with `hint      A 404 usually means the gateway has no model named ...` | The gateway does not have that model. On a gateway other than EnMaaS, the built-in default model is the usual cause. | Run `enmaas models`, then set `default_model` in `~/.config/enmaas/config.toml` or pass `-m`. See [Another gateway](docs/reference.md#another-gateway). |
| `cannot determine dialect for model ...` | The model's name does not start with a prefix enmaas knows, so it cannot tell which API shape to use. | Add `default_dialect = "openai"` (or `"anthropic"`) to `~/.config/enmaas/config.toml`, or pass `--dialect`. |
| `No answer from the gateway at ...` | The gateway could not be reached. | Check `base_url` in `~/.config/enmaas/config.toml` or `$ENMAAS_BASE_URL`, and your network or VPN. |
| `has no /v1/models. Check that base_url is the gateway root` | `base_url` points somewhere that is not the gateway root. | Remove a trailing `/v1` or any other path from `base_url`. |
| HTTP 401 or 403 from `enmaas models` | The key is wrong or expired. A key pasted with a space, a tab, a second line or a non-ASCII character does not get this far: it is refused before any request with `holds a character that cannot be sent in a header`. | Check the key against the one you were given. Request a new key if it still fails. |
| `/hooks` in Claude Code shows no enmaas entry | Settings were not reloaded, or the file was not written. | Restart Claude Code. If still missing, run `./install.sh` again and read its output. It refuses to write a `settings.json` that is not valid JSON and tells you so. |
| Codex never asked to trust the hook | Config was not reloaded. | Restart Codex. Check `~/.codex/config.toml` for the guard block. |
| `enmaas containment: ...` when the assistant reads a file | The guard is working. The file is a protected answer. | Let the assistant use `enmaas inspect PATH`, or run `enmaas allow-read PATH` yourself. |
| `enmaas containment: hook could not check tool input (SomeError)` | The guard could not run or could not parse the event. The name in brackets says which. | For a `FileNotFoundError` or `ImportError`, run `./install.sh` again. For a `ValueError`, the host sent an event the guard did not expect; report it with the full message. |
| `the enmaas guard marker lines appear inside other content`, `the text between the enmaas guard markers is not the block this installer writes`, or `removing the enmaas guard block would leave invalid TOML` | The guard block in `config.toml` was edited by hand, or text was added inside it. | Open `~/.codex/config.toml`, delete everything from `# >>> enmaas guard` to `# <<< enmaas guard`, then run the installer again. It changes nothing until every check passes. |
| `is a symbolic link to ..., which does not exist`, `is read-only`, or `Cannot write to ..., which is needed for ...` | A settings path points nowhere, or the installer cannot write where it needs to. | Fix the link or the permission, then run the installer again. |
| `holds NaN or Infinity` or `is not valid JSON (duplicate key ...)` | `settings.json` contains a value or a repeated key that a rewrite would silently change. | Fix the file by hand, then run the installer again. |
| `--uninstall` exits 1 and shows a `uv` or `pipx` error | The CLI is installed but the tool could not remove it. | Read the tool's error above the line, fix it, and run `./install.sh --uninstall` again. |
| `the usage ledger ... cannot be written, so the token budget cannot be tracked` | A `[budget]` is configured and the state directory or `usage.jsonl` in it is read-only, the disk is full, or the ledger is at the file size limit (`ulimit -f`). No request was sent. | Fix the permission, free disk space, or raise the limit. To run without a budget, remove the `[budget]` table from `~/.config/enmaas/config.toml`. |
| `the usage ledger ... could not be read: ... is not a regular file` (exit 3) | A `[budget]` is configured and `usage.jsonl` in the state directory is a symbolic link, a FIFO or anything else that is not a regular file. enmaas never reads or writes through such a path. No request was sent. | Remove the link or FIFO. To keep the rows of a ledger that was a link, move its target to the ledger path as a regular file. |
| `exhausted max_tokens (... output tokens, stop=...) during reasoning` | The model spent its output budget thinking. | Add `--thinking off`, or shorten the prompt. On the hosted free models, raising `--max-tokens` was measured to make no difference. |

Run `enmaas doctor` first: it finds most of the setup problems in this table in
one pass. If none of these match, open an issue in this repository with the full command and
the full output. Do not include your key.
