# Set up enmaas for the user

Read this when the user requests setup or when the command or guard is missing.
Complete the local setup yourself where authorized. Ask the user to enter their
key and to answer host trust prompts. Do not send them through a manual build.

## Check prerequisites first

Check, in this order, before running anything else: `python3 --version` is 3.11
or newer; `git` is on `PATH`; the host's configuration directory exists (`~/.claude` or `~/.codex`, or the
`CLAUDE_CONFIG_DIR` / `CODEX_HOME` override), because the installer skips a host
whose directory is absent.

The installer needs no `uv` or `pipx`: with neither, it makes the command its
own Python environment. If it stops with `Nothing here can install the enmaas
command`, it has changed nothing, and the message lists what to install. Show
the user that list and let them choose: each option installs software on their
machine, and one needs `sudo`.

## Install or update the CLI, skill and guard

There are two routes. Decide which one applies before running anything, because
they install different parts.

### When enmaas came from a plugin marketplace

If this skill was loaded from a plugin, the plugin already supplies the skill
and the output guard. Install the command only:

```bash
git clone https://github.com/enmaas-cli/enmaas-cli.git
cd enmaas-cli
./install.sh --cli-only --gateway URL
```

Do not run the installer without `--cli-only` in this case. The full run adds a
second skill directory and registers a second guard alongside the plugin's, and
the duplicates then have to be removed by hand.

To update, bump the plugin to a newer version for the skill and guard, and run
`./install.sh --cli-only` again in a refreshed clone for the command.

### When enmaas is installed on its own

Everything installs from a clone of `https://github.com/enmaas-cli/enmaas-cli`:

```bash
git clone https://github.com/enmaas-cli/enmaas-cli.git
cd enmaas-cli
./install.sh --gateway URL
```

To update an existing install, `git pull` in that clone and run `./install.sh`
again. A complete run leaves the command, the skill copy and the guard copy at
the same version; if it stops partway, fix what it reports and run it again. An
older CLI may lack `inspect`, `--version` or output markers.

### Both routes

Ask the user for the gateway URL before running the installer. It writes the
URL to the config file and cannot finish without one when it has no terminal to
ask on.

After it finishes, check `enmaas --version`, `enmaas --help` and
`enmaas inspect --help` on the assistant's `PATH` before proceeding.

## Connect the user's key

Credential lookup order is `--key-file`, then `ENMAAS_KEY`, then a `key_file`
set in the config file, then `~/.secrets/enmaas`. Preserve an existing working credential source.

For a new key file, create its parent directory and an empty file accessible
only to the user. Use directory mode 700 and file mode 600. Do not truncate an
existing file. Ask the user to paste their key in their editor and never in the
chat. The file should contain only the token, without quotes or whitespace.

Once the user has saved it, run `enmaas doctor`. It checks the whole setup,
changes nothing, and gives a fix for each problem: follow them from the top.
Then run `enmaas models`. This checks authentication and
lists models without a generation request. Do not print the key or include it in
diagnostic output. A failed listing is a connection or credential problem; it is
no evidence about whether a model request would succeed.

## Check the output guard

`install.sh` copies the guard to `~/.local/share/enmaas/guard/` (or
`$XDG_DATA_HOME/enmaas/guard/`) and registers
`python3 -I -S ".../guard/hooks/pre-tool-use.py"` as a `PreToolUse` hook in
`~/.claude/settings.json` and in `~/.codex/config.toml` (between
`# >>> enmaas guard` and `# <<< enmaas guard` marker lines). `CLAUDE_CONFIG_DIR`
and `CODEX_HOME` move those two files when set. The guard needs no
installed packages. The `python3` on the host's `PATH` must be 3.11 or newer.

Have the user open `/hooks` in Claude Code and confirm the enmaas `PreToolUse`
command is listed. Codex asks the user to review and trust the hook on first
start; a changed hook can require a fresh trust review. Follow any host request
to restart or reload. Do not add a second registration when one exists.

If the hook is absent, run `./install.sh` again from the clone and read its
output. Copying the skill alone does not load a hook. A working model listing
does not prove the guard is active.

Report which checks passed and any remaining user action. Do not claim setup is
complete while the command is missing, authentication fails, or the guard is
disabled or untrusted.
