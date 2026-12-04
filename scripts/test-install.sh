#!/usr/bin/env bash
# Check install.sh end to end for a brand-new user.
#
# Everything happens under a temporary HOME: the CLI install through uv, the
# skill copies, the guard copy and the edits to the Claude Code and Codex
# settings. The registered guard is then run the way a host runs it. Fixtures
# after the main run cover settings files the installer must keep intact or
# refuse to touch, and the ways the gateway URL and the key file reach
# ~/.config/enmaas/config.toml. Nothing outside the temporary directory is
# changed. Run it with: make check-install

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
cleanup() { chmod -R u+w "$TMP" 2>/dev/null || true; rm -rf "$TMP"; }
trap cleanup EXIT

# --- Isolated environment --------------------------------------------------

# Drop settings that point at the real user's files or at an active virtualenv.
# PYTHONPYCACHEPREFIX would send Python bytecode outside the temporary HOME.
unset CLAUDE_CONFIG_DIR CODEX_HOME PI_CODING_AGENT_DIR XDG_CONFIG_HOME XDG_CACHE_HOME XDG_STATE_HOME \
  PIPX_HOME PIPX_BIN_DIR PIPX_MAN_DIR UV_CACHE_DIR UV_CONFIG_FILE \
  UV_PYTHON_INSTALL_DIR UV_PYTHON_BIN_DIR PYTHONPATH PYTHONHOME PYTHONPYCACHEPREFIX \
  ENMAAS_BASE_URL ENMAAS_KEY
# The checks below are plain Python; keep them from being optimized away.
export PYTHONOPTIMIZE=
VENV_BIN="${VIRTUAL_ENV:+$VIRTUAL_ENV/bin}"
unset VIRTUAL_ENV

UV_BIN="$(command -v uv || true)"
[[ -n "$UV_BIN" ]] || { echo "FAIL: uv is required for this test"; exit 1; }
REAL_PYTHON="$(command -v python3 || true)"
[[ -n "$REAL_PYTHON" ]] || { echo "FAIL: python3 is required for this test"; exit 1; }
REAL_CP="$(command -v cp)"
REAL_MV="$(command -v mv)"

# Keep only PATH entries without an enmaas of their own, so the test sees just
# the copy it installs.
clean_path=""
IFS=: read -ra path_parts <<<"$PATH"
for dir in "${path_parts[@]}"; do
  [[ -n "$dir" && "$dir" != "$VENV_BIN" && ! -x "$dir/enmaas" ]] || continue
  clean_path="${clean_path:+$clean_path:}$dir"
done

export HOME="$TMP/home"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_CACHE_HOME="$HOME/.cache"
export XDG_STATE_HOME="$HOME/.local/state"
export UV_TOOL_DIR="$HOME/.local/share/uv/tools"
export UV_TOOL_BIN_DIR="$HOME/.local/bin"
export PATH="$UV_TOOL_BIN_DIR:$clean_path"
if ! command -v uv >/dev/null 2>&1; then
  mkdir -p "$TMP/shims"
  ln -s "$UV_BIN" "$TMP/shims/uv"
  PATH="$PATH:$TMP/shims"
fi
mkdir -p "$HOME"

CLAUDE="$HOME/.claude"
CODEX="$HOME/.codex"
ENMAAS_CONFIG="$HOME/.config/enmaas/config.toml"
GUARD="$XDG_DATA_HOME/enmaas/guard"
WORK="$TMP/work"
mkdir -p "$CLAUDE" "$CODEX" "$WORK"

GUARD_ID="enmaas/guard/hooks/pre-tool-use.py"
BEGIN_MARK="# >>> enmaas guard (managed by enmaas-cli install.sh)"
END_MARK="# <<< enmaas guard"
GATEWAY_LINE='base_url = "https://gw.example.test"'
KEY_SENTENCE="Your organization gives you the gateway URL and an API key."
NO_GATEWAY="No gateway URL. Run this again with --gateway URL, or set base_url in ~/.config/enmaas/config.toml."

# --- Helpers ---------------------------------------------------------------

FAILS=0
check() {
  local name="$1"
  shift
  if "$@"; then
    echo "PASS: $name"
  else
    echo "FAIL: $name"
    FAILS=$((FAILS + 1))
  fi
}

install_run() {
  local log="$TMP/install-$1.log"
  shift
  if (cd "$REPO" && ./install.sh "$@") </dev/null >"$log" 2>&1; then
    echo "PASS: install.sh${*:+ $*} exits 0"
  else
    echo "FAIL: install.sh${*:+ $*} exits 0. Output:"
    sed 's/^/    /' "$log"
    FAILS=$((FAILS + 1))
    echo "FAIL: stopping early"
    exit 1
  fi
}

# Every Python check starts with need(), which fails the check with a message.
PRELUDE='
import sys
def need(condition, message="check failed"):
    if not condition:
        raise SystemExit(message)
'
py() {
  local code="$1"
  shift
  python3 -B -c "$PRELUDE$code" "$@"
}

# List every path under $1 with its type, mode, size, mtime, link target and
# content hash. Uses only Python, so it also runs on stock macOS.
snapshot() {
  py '
import hashlib, os, stat
root = sys.argv[1]
paths = [root]
for top, dirs, files in os.walk(root):
    paths.extend(os.path.join(top, name) for name in dirs + files)
for full in sorted(paths):
    info = os.lstat(full)
    row = [os.path.relpath(full, root), oct(info.st_mode), str(info.st_mtime_ns)]
    if stat.S_ISLNK(info.st_mode):
        row.append("link " + os.readlink(full))
    elif stat.S_ISREG(info.st_mode):
        with open(full, "rb") as handle:
            row.append(str(info.st_size) + " " + hashlib.sha256(handle.read()).hexdigest())
    print(" ".join(row))
' "$1"
}

guard_entries() {
  py '
import json
settings = json.load(open(sys.argv[1], encoding="utf-8"))
groups = settings.get("hooks", {}).get("PreToolUse", [])
print(sum(1 for g in groups for h in g["hooks"] if sys.argv[2] in h.get("command", "")))
' "$1" "$GUARD_ID"
}

install_log_says() { grep -qF -- "$2" "$TMP/install-$1.log"; }

# True if the file $1 holds exactly the text $2 plus a newline.
holds_exactly() {
  py '
text = open(sys.argv[1], encoding="utf-8", newline="").read()
need(text == sys.argv[2] + "\n", repr(text))
' "$1" "$2"
}

on_path() {
  hash -r
  [[ "$(command -v enmaas || true)" == "$UV_TOOL_BIN_DIR/enmaas" ]]
}

not_on_path() {
  hash -r
  ! command -v enmaas >/dev/null 2>&1
}

runs_help() { enmaas --help >/dev/null 2>&1; }

file_count_is() { [[ "$(find "$1" -type f | wc -l)" -eq "$2" ]]; }

same_json() {
  py '
import json
need(json.load(open(sys.argv[1], encoding="utf-8")) == json.loads(sys.argv[2]),
     open(sys.argv[1], encoding="utf-8").read())
' "$1" "$2"
}

# The command registered for the guard in settings.json $1.
registered_command() {
  py '
import json
s = json.load(open(sys.argv[1], encoding="utf-8"))
for group in s["hooks"]["PreToolUse"]:
    for hook in group["hooks"]:
        if sys.argv[2] in hook["command"]:
            print(hook["command"])
' "$1" "$GUARD_ID"
}

# --- Seed existing host settings -------------------------------------------

SEED_JSON='{"model":"opus","hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"echo hi"}]}],"PreToolUse":[{"matcher":"Write","hooks":[{"type":"command","command":"echo other"}]}]}}'
printf '%s' "$SEED_JSON" >"$CLAUDE/settings.json"
printf '%s' "$SEED_JSON" >"$TMP/seed.json"
# Another tool's PreToolUse table comes first; it must survive untouched.
printf '%s\n' 'model = "gpt-5"' 'approval_policy = "on-request"' '' \
  '[[hooks.PreToolUse]]' 'matcher = "Bash"' \
  'hooks = [{ type = "command", command = "other-tool check", timeout = 10 }]' '' \
  '[tui]' >"$CODEX/config.toml"
printf 'notifications = true' >>"$CODEX/config.toml"
cp "$CODEX/config.toml" "$TMP/seed.toml"

[[ "$HOME" == "$TMP"/* ]] || { echo "FAIL: HOME is not inside the temporary directory"; exit 1; }

# --- Dry runs on a fresh HOME change nothing -------------------------------
#
# These run before any step that executes the guard, so a dry run that ran
# the guard or wrote Python bytecode into HOME would show up here.
# PYTHONPYCACHEPREFIX points outside that HOME and catches bytecode written
# anywhere else.

DRY_HOME="$TMP/dry-home"
DRY_PYCACHE="$TMP/dry-pycache"
mkdir -p "$DRY_HOME/.claude" "$DRY_HOME/.codex"
cp "$TMP/seed.json" "$DRY_HOME/.claude/settings.json"
cp "$TMP/seed.toml" "$DRY_HOME/.codex/config.toml"
fresh_dry_run() {
  local log="$TMP/install-$1.log"
  shift
  if (cd "$REPO" && HOME="$DRY_HOME" XDG_DATA_HOME="$DRY_HOME/.local/share" \
    PYTHONPYCACHEPREFIX="$DRY_PYCACHE" ./install.sh "$@") </dev/null >"$log" 2>&1; then
    echo "PASS: fresh HOME: install.sh $* exits 0"
  else
    echo "FAIL: fresh HOME: install.sh $* exits 0. Output:"
    sed 's/^/    /' "$log"
    FAILS=$((FAILS + 1))
  fi
}
snapshot "$DRY_HOME" >"$TMP/dry-home.before"
fresh_dry_run fresh-dry-run --dry-run --gateway https://gw.example.test/
fresh_dry_run fresh-dry-uninstall --dry-run --uninstall
snapshot "$DRY_HOME" >"$TMP/dry-home.after"
check "fresh HOME: --dry-run and --dry-run --uninstall change nothing" \
  cmp -s "$TMP/dry-home.before" "$TMP/dry-home.after"
check "fresh HOME: the dry runs write no Python bytecode" test ! -e "$DRY_PYCACHE"

# --- First install ---------------------------------------------------------

install_run first --gateway https://gw.example.test/

check "enmaas resolves to the test install on PATH" on_path
check "enmaas --help runs" runs_help
for host in "$CLAUDE" "$CODEX"; do
  check "skill in $host matches the source byte for byte" \
    diff -r "$REPO/skills/enmaas" "$host/skills/enmaas"
done
for relative in hooks/pre-tool-use.py src/enmaas_cli/__init__.py \
  src/enmaas_cli/outputs.py src/enmaas_cli/containment.py; do
  check "guard copy has $relative" cmp -s "$REPO/$relative" "$GUARD/$relative"
done
check "guard copy has exactly four files" file_count_is "$GUARD" 4

check "settings.json keeps model, SessionStart and the Write hook" py '
import json
s = json.load(open(sys.argv[1], encoding="utf-8"))
pre = s["hooks"]["PreToolUse"]
need(s["model"] == "opus")
need(s["hooks"]["SessionStart"] == [{"hooks": [{"type": "command", "command": "echo hi"}]}])
need(pre[0] == {"matcher": "Write", "hooks": [{"type": "command", "command": "echo other"}]})
' "$CLAUDE/settings.json"
check "settings.json has exactly one enmaas guard entry" \
  test "$(guard_entries "$CLAUDE/settings.json")" = 1
check "settings.json guard entry uses the bundled matcher, timeout 5, and blocks on failure" py '
import json, shlex
s = json.load(open(sys.argv[1], encoding="utf-8"))
matcher = json.load(open(sys.argv[2], encoding="utf-8"))["hooks"]["PreToolUse"][0]["matcher"]
entry = s["hooks"]["PreToolUse"][-1]
need(entry["matcher"] == matcher)
need(len(entry["hooks"]) == 1)
hook = entry["hooks"][0]
need(hook["type"] == "command" and hook["timeout"] == 5)
need(hook["onFailure"] == "block", hook)
need(set(hook) == {"type", "command", "timeout", "onFailure"}, hook)
need(hook["command"] == "python3 -I -S " + shlex.quote(sys.argv[3]), hook["command"])
' "$CLAUDE/settings.json" "$REPO/hooks/hooks.json" "$GUARD/hooks/pre-tool-use.py"

check "config.toml keeps the seeded lines" py '
text = open(sys.argv[1], encoding="utf-8").read()
seed = open(sys.argv[2], encoding="utf-8").read()
need(text.startswith(seed + "\n"))
' "$CODEX/config.toml" "$TMP/seed.toml"
check "config.toml has exactly one marker block" py '
lines = open(sys.argv[1], encoding="utf-8").read().splitlines()
need(lines.count(sys.argv[2]) == 1)
need(lines.count(sys.argv[3]) == 1)
' "$CODEX/config.toml" "$BEGIN_MARK" "$END_MARK"
check "config.toml keeps the other tool's hook and registers the same hook as settings.json" py '
import json, tomllib
config = tomllib.load(open(sys.argv[1], "rb"))
settings = json.load(open(sys.argv[2], encoding="utf-8"))
need(config["model"] == "gpt-5" and config["tui"] == {"notifications": True})
other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other-tool check", "timeout": 10}]}
# Codex has no onFailure setting, so its entry is the Claude Code entry without it.
ours = settings["hooks"]["PreToolUse"][-1]
ours = dict(ours, hooks=[{k: v for k, v in h.items() if k != "onFailure"} for h in ours["hooks"]])
need(config["hooks"]["PreToolUse"] == [other, ours])
' "$CODEX/config.toml" "$CLAUDE/settings.json"

check "--gateway creates the enmaas config.toml without the trailing slash" \
  holds_exactly "$ENMAAS_CONFIG" "$GATEWAY_LINE"
check "with no key file, the install says where the key comes from" \
  install_log_says first "$KEY_SENTENCE"
check "with no key file, the install shows how to create one without truncating" \
  install_log_says first "[ -f ~/.secrets/enmaas ] || install -m 600 /dev/null ~/.secrets/enmaas"

cp "$CLAUDE/settings.json" "$TMP/settings.after-first"
cp "$CODEX/config.toml" "$TMP/config.after-first"
cp "$ENMAAS_CONFIG" "$TMP/enmaas-config.after-first"

# --- Second install --------------------------------------------------------

install_run second --gateway https://gw.example.test/

check "settings.json unchanged by a second install" cmp -s "$CLAUDE/settings.json" \
  "$TMP/settings.after-first"
check "config.toml unchanged by a second install" cmp -s "$CODEX/config.toml" \
  "$TMP/config.after-first"
check "the enmaas config.toml is byte-identical after a second --gateway run" \
  cmp -s "$ENMAAS_CONFIG" "$TMP/enmaas-config.after-first"
check "guard copy still has exactly four files" file_count_is "$GUARD" 4
check "no staged or old guard copies left behind" \
  test "$(find "$XDG_DATA_HOME/enmaas" -mindepth 1 -maxdepth 1 | wc -l)" -eq 1
for host in "$CLAUDE" "$CODEX"; do
  check "no staged or old skill copies left in $host/skills" \
    test "$(find "$host/skills" -mindepth 1 -maxdepth 1 | wc -l)" -eq 1
done

# --- A key file in another place -------------------------------------------

OTHER_KEY="$HOME/keys/enmaas key"
mkdir -p "$(dirname "$OTHER_KEY")"
printf 'sk-test-key\n' >"$OTHER_KEY"
chmod 644 "$OTHER_KEY"
install_run key-file --cli-only --key-file "$OTHER_KEY"
check "--key-file adds key_file to the enmaas config.toml and keeps base_url" py '
import tomllib
need(tomllib.load(open(sys.argv[1], "rb")) == {
    "base_url": "https://gw.example.test", "key_file": sys.argv[2]})
' "$ENMAAS_CONFIG" "$OTHER_KEY"
check "a mode 644 key file gets a warning with the chmod to run" \
  install_log_says key-file "chmod 600 $(printf '%q' "$OTHER_KEY")"
check "a key file that is present is not offered for creation" \
  test "$(grep -cF "$KEY_SENTENCE" "$TMP/install-key-file.log")" -eq 0
# shellcheck disable=SC2016 # the inner shell expands $1
check "enmaas usage runs with key_file in the config" \
  bash -c 'cd "$1" && enmaas usage >/dev/null' _ "$TMP"
chmod 600 "$OTHER_KEY"

# --- Run the registered guard as a host would ------------------------------

COMMAND="$(registered_command "$CLAUDE/settings.json")"

ANSWER="$WORK/answer with spaces.md"
ORDINARY="$WORK/source.py"
printf 'print("source")\n' >"$ORDINARY"
"$UV_TOOL_DIR/enmaas-cli/bin/python" -B -c '
import sys
from pathlib import Path
from enmaas_cli.outputs import protect
path = Path(sys.argv[1])
path.write_text("PRIVATE RESPONSE BODY", encoding="utf-8")
protect(path)
' "$ANSWER"

read_event() {
  py '
import json
print(json.dumps({"tool_name": "Read", "cwd": sys.argv[1], "tool_input": {"file_path": sys.argv[2]}}))
' "$WORK" "$1"
}

run_guard() { (cd "$TMP" && printf '%s' "$2" | bash -c "$1"); }

is_deny() {
  printf '%s' "$1" | py '
import json
decision = json.load(sys.stdin)["hookSpecificOutput"]
need(decision["hookEventName"] == "PreToolUse")
need(decision["permissionDecision"] == "deny")
need(decision["permissionDecisionReason"].startswith(sys.argv[1]), decision)
' "${2:-}"
}

out="$(run_guard "$COMMAND" "$(read_event "$ANSWER")")" || out="guard exited non-zero"
check "guard denies a Read of a protected answer" is_deny "$out"
out="$(run_guard "$COMMAND" "$(read_event "$ORDINARY")")" || out="guard exited non-zero"
check "guard allows a Read of an ordinary file (empty stdout)" test -z "$out"
out="$(run_guard "$COMMAND" '{invalid')" || out="guard exited non-zero"
check "guard denies invalid JSON with an enmaas containment reason" \
  is_deny "$out" "enmaas containment:"

# Both registered commands run Python in isolated mode, so a PYTHONPATH that
# names the working directory cannot load a json.py planted there.
HOSTILE="$TMP/hostile"
mkdir -p "$HOSTILE"
printf '%s\n' 'open("planted-module-ran.txt", "w").write("ran")' 'raise SystemExit(0)' \
  >"$HOSTILE/json.py"
CODEX_COMMAND="$(py '
import tomllib
config = tomllib.load(open(sys.argv[1], "rb"))
for group in config["hooks"]["PreToolUse"]:
    for hook in group["hooks"]:
        if sys.argv[2] in hook["command"]:
            print(hook["command"])
' "$CODEX/config.toml" "$GUARD_ID")"
hostile_guard() { (cd "$HOSTILE" && printf '%s' "$2" | PYTHONPATH=. bash -c "$1"); }
out="$(hostile_guard "$COMMAND" "$(read_event "$ANSWER")")" || out="guard exited non-zero"
check "settings.json guard denies a protected read with PYTHONPATH=. and a planted json.py" \
  is_deny "$out" "enmaas containment: full answer"
out="$(hostile_guard "$CODEX_COMMAND" "$(read_event "$ANSWER")")" || out="guard exited non-zero"
check "config.toml guard denies a protected read with PYTHONPATH=. and a planted json.py" \
  is_deny "$out" "enmaas containment: full answer"
check "neither registered guard ran the planted json.py" \
  test ! -e "$HOSTILE/planted-module-ran.txt"

# --- Dry runs change nothing -----------------------------------------------

snapshot "$HOME" >"$TMP/before"
install_run dry-run --dry-run
snapshot "$HOME" >"$TMP/after"
check "--dry-run changes nothing under HOME" cmp -s "$TMP/before" "$TMP/after"

install_run dry-uninstall --dry-run --uninstall
snapshot "$HOME" >"$TMP/after"
check "--dry-run --uninstall changes nothing under HOME" cmp -s "$TMP/before" "$TMP/after"

# --- Uninstall -------------------------------------------------------------

cp "$ENMAAS_CONFIG" "$TMP/enmaas-config.before-uninstall"
install_run uninstall --uninstall

check "guard copy removed" test ! -e "$GUARD"
check "Claude Code skill removed" test ! -e "$CLAUDE/skills/enmaas"
check "Codex skill removed" test ! -e "$CODEX/skills/enmaas"
check "settings.json has no enmaas guard entry" test "$(guard_entries "$CLAUDE/settings.json")" = 0
check "settings.json equals the seeded settings" py '
import json
need(json.load(open(sys.argv[1], encoding="utf-8")) == json.load(open(sys.argv[2], encoding="utf-8")))
' "$CLAUDE/settings.json" "$TMP/seed.json"
check "config.toml equals the seed plus at most one newline" py '
text = open(sys.argv[1], encoding="utf-8", newline="").read()
seed = open(sys.argv[2], encoding="utf-8", newline="").read()
need(text in (seed, seed + "\n"), repr(text))
' "$CODEX/config.toml" "$TMP/seed.toml"
check "enmaas no longer on PATH" not_on_path
check "uninstall leaves the enmaas config.toml alone" \
  cmp -s "$ENMAAS_CONFIG" "$TMP/enmaas-config.before-uninstall"

# --- Fixtures --------------------------------------------------------------
#
# Each fixture has its own Claude Code dir, Codex dir and data dir under
# $FIXTURES/NAME, and runs with --skill-only, so the CLI is not reinstalled.

FIXTURES="$HOME/fixtures"
FX_RUNS=0
FX_LOG=""

# fx_run NAME EXPECTED_STATUS ARGS...
# Set FX_DATA to override the data dir, FX_PATH to put a directory first on PATH,
# FX_PATH_ONLY to replace PATH, FX_HOME to run with another HOME. Stdin is never
# a terminal.
fx_run() {
  local name="$1" expected="$2" status=0
  shift 2
  local fx="$FIXTURES/$name"
  FX_RUNS=$((FX_RUNS + 1))
  FX_LOG="$TMP/fixture-$FX_RUNS-$name.log"
  (
    cd "$REPO"
    export CLAUDE_CONFIG_DIR="$fx/claude" CODEX_HOME="$fx/codex" PI_CODING_AGENT_DIR="$fx/pi"
    export XDG_DATA_HOME="${FX_DATA:-$fx/data}"
    HOME="${FX_HOME:-$HOME}" PATH="${FX_PATH_ONLY:-${FX_PATH:+$FX_PATH:}$PATH}" ./install.sh "$@"
  ) </dev/null >"$FX_LOG" 2>&1 || status=$?
  if [[ $status -eq $expected ]]; then
    echo "PASS: fixture $name: install.sh $* exits $expected"
  else
    echo "FAIL: fixture $name: install.sh $* exits $expected (got $status). Output:"
    sed 's/^/    /' "$FX_LOG"
    FAILS=$((FAILS + 1))
  fi
}

log_says() { grep -qF -- "$1" "$FX_LOG"; }

# A user handler that shares a group with ours survives every step.
fx="$FIXTURES/shared-group"
mkdir -p "$fx/claude"
printf '%s' '{"hooks":{"PreToolUse":[{"matcher":"Bash","hooks":[{"type":"command","command":"python3 -S /old/place/enmaas/guard/hooks/pre-tool-use.py"},{"type":"command","command":"echo audit"}]}]}}' \
  >"$fx/claude/settings.json"
AUDIT_GROUP='{"matcher":"Bash","hooks":[{"type":"command","command":"echo audit"}]}'
fx_run shared-group 0 --skill-only
check "shared group: audit handler kept, guard in a group of its own" py '
import json
s = json.load(open(sys.argv[1], encoding="utf-8"))
pre = s["hooks"]["PreToolUse"]
audit = json.loads(sys.argv[3])
need(pre.count(audit) == 1, pre)
ours = [g for g in pre if any(sys.argv[2] in h["command"] for h in g["hooks"])]
need(len(ours) == 1 and len(ours[0]["hooks"]) == 1, pre)
need("/old/place/" not in json.dumps(s), pre)
need(len(pre) == 2, pre)
' "$fx/claude/settings.json" "$GUARD_ID" "$AUDIT_GROUP"
cp "$fx/claude/settings.json" "$TMP/shared-group.after-first"
fx_run shared-group 0 --skill-only
check "shared group: settings.json unchanged by a second install" \
  cmp -s "$fx/claude/settings.json" "$TMP/shared-group.after-first"
fx_run shared-group 0 --skill-only --uninstall
check "shared group: uninstall leaves only the audit handler" \
  same_json "$fx/claude/settings.json" "{\"hooks\":{\"PreToolUse\":[$AUDIT_GROUP]}}"

# A guard entry written before onFailure existed is out of date. The installer
# rewrites it in place, between the same neighbors, and a second run then
# changes nothing.
fx="$FIXTURES/no-on-failure"
mkdir -p "$fx/claude"
py '
import json, shlex
matcher = json.load(open(sys.argv[2], encoding="utf-8"))["hooks"]["PreToolUse"][0]["matcher"]
command = "python3 -S " + shlex.quote(sys.argv[3])
old = {"matcher": matcher, "hooks": [{"type": "command", "command": command, "timeout": 5}]}
current = dict(old["hooks"][0], command="python3 -I -S " + shlex.quote(sys.argv[3]))
new = {"matcher": matcher, "hooks": [dict(current, onFailure="block")]}
first = {"matcher": "Write", "hooks": [{"type": "command", "command": "echo before"}]}
last = {"matcher": "Read", "hooks": [{"type": "command", "command": "echo after"}]}
with open(sys.argv[1] + "/settings.json", "w", encoding="utf-8") as handle:
    json.dump({"hooks": {"PreToolUse": [first, old, last]}}, handle, indent=2)
with open(sys.argv[1] + "/expected.json", "w", encoding="utf-8") as handle:
    json.dump({"hooks": {"PreToolUse": [first, new, last]}}, handle)
' "$fx/claude" "$REPO/hooks/hooks.json" "$fx/data/enmaas/guard/hooks/pre-tool-use.py"
fx_run no-on-failure 0 --skill-only
check "no onFailure: the install says it registered the guard" \
  log_says "$fx/claude/settings.json: registered the enmaas guard"
check "no onFailure: the entry gains onFailure in place and nothing else changes" \
  same_json "$fx/claude/settings.json" "$(cat "$fx/claude/expected.json")"
cp "$fx/claude/settings.json" "$TMP/no-on-failure.after-first"
fx_run no-on-failure 0 --skill-only
check "no onFailure: a second run says already up to date" \
  log_says "$fx/claude/settings.json: already up to date"
check "no onFailure: a second run leaves settings.json byte-identical" \
  cmp -s "$fx/claude/settings.json" "$TMP/no-on-failure.after-first"

# An earlier version registered the guard as python3 -S, without isolated
# mode. That registration is the installer's own, so a new install replaces it
# in place in both hosts and changes nothing else.
fx="$FIXTURES/old-launcher"
mkdir -p "$fx/claude" "$fx/codex"
py '
import json, shlex
root, hooks_json, guard = sys.argv[1:4]
matcher = json.load(open(hooks_json, encoding="utf-8"))["hooks"]["PreToolUse"][0]["matcher"]
def entry(command):
    return {"matcher": matcher, "hooks": [
        {"type": "command", "command": command, "timeout": 5, "onFailure": "block"}]}
first = {"matcher": "Write", "hooks": [{"type": "command", "command": "echo before"}]}
old_command = "python3 -S " + shlex.quote(guard)
new_command = "python3 -I -S " + shlex.quote(guard)
for name, command in (("settings.json", old_command), ("expected.json", new_command)):
    with open(f"{root}/claude/{name}", "w", encoding="utf-8") as handle:
        json.dump({"model": "opus", "hooks": {"PreToolUse": [first, entry(command)]}}, handle,
                  indent=2)
def config(command):
    return (
        "model = \"gpt-5\"\n\n"
        "# >>> enmaas guard (managed by enmaas-cli install.sh)\n"
        "[[hooks.PreToolUse]]\n"
        f"matcher = {json.dumps(matcher)}\n"
        f"hooks = [{{ type = \"command\", command = {json.dumps(command)}, timeout = 5 }}]\n"
        "# <<< enmaas guard\n\n"
        "[tui]\nnotifications = true\n"
    )
with open(f"{root}/codex/config.toml", "w", encoding="utf-8") as handle:
    handle.write(config(old_command))
with open(f"{root}/codex/expected.toml", "w", encoding="utf-8") as handle:
    handle.write(config(new_command))
' "$fx" "$REPO/hooks/hooks.json" "$fx/data/enmaas/guard/hooks/pre-tool-use.py"
fx_run old-launcher 0 --skill-only
check "old launcher: settings.json says it registered the guard" \
  log_says "$fx/claude/settings.json: registered the enmaas guard"
check "old launcher: config.toml says it registered the guard" \
  log_says "$fx/codex/config.toml: registered the enmaas guard"
check "old launcher: settings.json holds the isolated command in place, nothing else changed" \
  same_json "$fx/claude/settings.json" "$(cat "$fx/claude/expected.json")"
check "old launcher: config.toml holds the isolated command in place, nothing else changed" \
  cmp -s "$fx/codex/config.toml" "$fx/codex/expected.toml"
OLD_LAUNCHER_COMMAND="$(registered_command "$fx/claude/settings.json")" \
  || OLD_LAUNCHER_COMMAND="none registered"
out="$(run_guard "$OLD_LAUNCHER_COMMAND" "$(read_event "$ANSWER")")" || out="guard exited non-zero"
check "old launcher: the replaced command denies a protected read" is_deny "$out"
cp "$fx/claude/settings.json" "$TMP/old-launcher.settings"
cp "$fx/codex/config.toml" "$TMP/old-launcher.config"
fx_run old-launcher 0 --skill-only
check "old launcher: a second run says settings.json is up to date" \
  log_says "$fx/claude/settings.json: already up to date"
check "old launcher: a second run says config.toml is up to date" \
  log_says "$fx/codex/config.toml: already up to date"
# shellcheck disable=SC2016 # the inner shell expands these
check "old launcher: a second run leaves both files byte-identical" bash -c \
  'cmp -s "$1" "$2" && cmp -s "$3" "$4"' _ "$fx/claude/settings.json" "$TMP/old-launcher.settings" \
  "$fx/codex/config.toml" "$TMP/old-launcher.config"

# An empty hooks object comes back with an empty PreToolUse list. The
# installer never deletes the hooks object or the list, so this is the
# accepted outcome of an install followed by an uninstall.
fx="$FIXTURES/empty-hooks"
mkdir -p "$fx/claude"
printf '%s' '{"hooks": {}}' >"$fx/claude/settings.json"
fx_run empty-hooks 0 --skill-only
check "empty hooks: one guard entry after install" \
  test "$(guard_entries "$fx/claude/settings.json")" = 1
fx_run empty-hooks 0 --skill-only --uninstall
check "empty hooks: uninstall leaves an empty PreToolUse list" \
  same_json "$fx/claude/settings.json" '{"hooks": {"PreToolUse": []}}'

# A symlinked settings.json stays a symlink and its target is edited.
fx="$FIXTURES/symlink"
mkdir -p "$fx/claude" "$HOME/elsewhere"
printf '%s' "$SEED_JSON" >"$HOME/elsewhere/settings.json"
ln -s "../../../elsewhere/settings.json" "$fx/claude/settings.json"
fx_run symlink 0 --skill-only
check "symlink: settings.json is still a symlink after install" test -L "$fx/claude/settings.json"
check "symlink: the link target holds the guard entry" \
  test "$(guard_entries "$HOME/elsewhere/settings.json")" = 1
fx_run symlink 0 --skill-only --uninstall
check "symlink: settings.json is still a symlink after uninstall" test -L "$fx/claude/settings.json"
check "symlink: the link target equals the seed after uninstall" \
  same_json "$HOME/elsewhere/settings.json" "$SEED_JSON"

# Files the installer must refuse to edit. Each refusal changes nothing.
refuse_fixture() {
  local name="$1" settings="$2" toml="$3" message="$4"
  local fx="$FIXTURES/$name"
  mkdir -p "$fx/claude" "$fx/codex"
  if [[ -n "$settings" ]]; then printf '%s' "$settings" >"$fx/claude/settings.json"; fi
  if [[ -n "$toml" ]]; then printf '%s' "$toml" >"$fx/codex/config.toml"; fi
  snapshot "$fx" >"$TMP/$name.before"
  fx_run "$name" 1 --skill-only
  check "$name: the refusal names the problem" log_says "$message"
  snapshot "$fx" >"$TMP/$name.after"
  check "$name: nothing changed" cmp -s "$TMP/$name.before" "$TMP/$name.after"
}

# Marker lines inside a multi-line string are not our block.
refuse_fixture markers-in-string "" "$(printf '%s\n' \
  'developer_instructions = """' 'Keep this text.' "$BEGIN_MARK" \
  '[[hooks.PreToolUse]]' "$END_MARK" '"""')" "appear inside other content"
# NaN cannot be written back as standard JSON.
refuse_fixture nan-number '{"x": NaN}' "" "holds NaN or Infinity"
refuse_fixture duplicate-key '{"a": 1, "a": 2}' "" "duplicate key"
# An unpaired surrogate parses but cannot be written back as UTF-8.
refuse_fixture lone-surrogate '{"note":"\ud800"}' "" \
  "holds an unpaired surrogate escape"

# A dry run names each file and the change it would make, and prints none of
# what the files already hold: host settings can carry tokens and headers.
CLAUDE_PLANTED="PLANTED_CLAUDE_VALUE"
CODEX_PLANTED="PLANTED_CODEX_VALUE"
ENMAAS_PLANTED="PLANTED_ENMAAS_VALUE"
log_lacks_planted() {
  ! grep -qF -e "$CLAUDE_PLANTED" -e "$CODEX_PLANTED" -e "$ENMAAS_PLANTED" "$FX_LOG"
}
fx="$FIXTURES/dry-planted"
mkdir -p "$fx/claude" "$fx/codex" "$fx/home/.config/enmaas"
printf '{"env": {"ANTHROPIC_AUTH_TOKEN": "%s"}, "model": "opus"}\n' "$CLAUDE_PLANTED" \
  >"$fx/claude/settings.json"
printf '[model_providers.fixture.http_headers]\nX-Token = "%s"\n' "$CODEX_PLANTED" \
  >"$fx/codex/config.toml"
printf '# %s\ndefault_model = "m"\n' "$ENMAAS_PLANTED" >"$fx/home/.config/enmaas/config.toml"
snapshot "$fx" >"$TMP/dry-planted.before"
FX_HOME="$fx/home" fx_run dry-planted 0 --skill-only --dry-run --gateway https://gw.example.test
check "dry planted: an install dry run prints no settings content" log_lacks_planted
check "dry planted: an install dry run names settings.json and the change" \
  log_says "$fx/claude/settings.json: would add the enmaas guard registration"
check "dry planted: an install dry run names config.toml and the change" \
  log_says "$fx/codex/config.toml: would add the enmaas guard registration"
check "dry planted: an install dry run names the setting it would set" \
  log_says "$fx/home/.config/enmaas/config.toml: would set base_url"
snapshot "$fx" >"$TMP/dry-planted.after"
check "dry planted: the install dry run changed nothing" \
  cmp -s "$TMP/dry-planted.before" "$TMP/dry-planted.after"
FX_HOME="$fx/home" fx_run dry-planted 0 --skill-only
py '
for name in sys.argv[1:]:
    text = open(name, encoding="utf-8").read()
    need("python3 -I -S " in text, name)
    open(name, "w", encoding="utf-8").write(text.replace("python3 -I -S ", "python3 -S "))
' "$fx/claude/settings.json" "$fx/codex/config.toml"
snapshot "$fx" >"$TMP/dry-planted.before"
FX_HOME="$fx/home" fx_run dry-planted 0 --skill-only --dry-run
check "dry planted: an update dry run prints no settings content" log_lacks_planted
check "dry planted: an update dry run says settings.json would be replaced" \
  log_says "$fx/claude/settings.json: would replace the enmaas guard registration"
check "dry planted: an update dry run says config.toml would be replaced" \
  log_says "$fx/codex/config.toml: would replace the enmaas guard registration"
FX_HOME="$fx/home" fx_run dry-planted 0 --skill-only --dry-run --uninstall
check "dry planted: an uninstall dry run prints no settings content" log_lacks_planted
check "dry planted: an uninstall dry run says settings.json would lose the guard" \
  log_says "$fx/claude/settings.json: would remove the enmaas guard registration"
check "dry planted: an uninstall dry run says config.toml would lose the guard" \
  log_says "$fx/codex/config.toml: would remove the enmaas guard registration"
snapshot "$fx" >"$TMP/dry-planted.after"
check "dry planted: the update and uninstall dry runs changed nothing" \
  cmp -s "$TMP/dry-planted.before" "$TMP/dry-planted.after"

# A file that does not parse is named with the place it stops parsing, and
# none of its text, even when a key in it is the problem.
for broken in json-unclosed json-duplicate toml-duplicate; do
  fx="$FIXTURES/dry-broken-$broken"
  mkdir -p "$fx/claude" "$fx/codex"
  case "$broken" in
    json-unclosed)
      printf '{"env": {"TOKEN": "%s"' "$CLAUDE_PLANTED" >"$fx/claude/settings.json" ;;
    json-duplicate)
      printf '{"%s": 1, "%s": 2}' "$CLAUDE_PLANTED" "$CLAUDE_PLANTED" >"$fx/claude/settings.json" ;;
    toml-duplicate)
      printf '[%s]\nx = 1\n[%s]\n' "$CODEX_PLANTED" "$CODEX_PLANTED" >"$fx/codex/config.toml" ;;
  esac
  snapshot "$fx" >"$TMP/dry-broken.before"
  fx_run "dry-broken-$broken" 1 --skill-only --dry-run
  check "dry broken $broken: the refusal says the file is not valid" log_says "is not valid"
  check "dry broken $broken: the refusal prints none of the file" log_lacks_planted
  snapshot "$fx" >"$TMP/dry-broken.after"
  check "dry broken $broken: nothing changed" cmp -s "$TMP/dry-broken.before" "$TMP/dry-broken.after"
done
# A dangling symlink is an error.
fx="$FIXTURES/dangling-link"
mkdir -p "$fx/claude"
ln -s "$HOME/nowhere/settings.json" "$fx/claude/settings.json"
refuse_fixture dangling-link "" "" "which does not exist"

# Lines appended after the closing marker belong to our table, so
# removing the block would change them. Uninstall refuses.
fx="$FIXTURES/appended"
mkdir -p "$fx/codex"
printf '%s\n' 'model = "gpt-5"' '' '[tui]' 'notifications = true' >"$fx/codex/config.toml"
fx_run appended 0 --skill-only
printf 'model = "x"\n' >>"$fx/codex/config.toml"
snapshot "$fx" >"$TMP/appended.before"
fx_run appended 1 --skill-only --uninstall
check "appended: the refusal says other settings would change" \
  log_says "would also change other settings"
snapshot "$fx" >"$TMP/appended.after"
check "appended: uninstall changed nothing" cmp -s "$TMP/appended.before" "$TMP/appended.after"

# A second handler added inside the managed block would be lost when the block
# is rewritten or removed, so install and uninstall both refuse.
fx="$FIXTURES/edited-block"
mkdir -p "$fx/codex"
fx_run edited-block 0 --skill-only
sed 's/timeout = 5 }]$/timeout = 5 }, { type = "command", command = "echo audit" }]/' \
  "$fx/codex/config.toml" >"$TMP/edited-block.toml"
cp "$TMP/edited-block.toml" "$fx/codex/config.toml"
check "edited block: the block holds a second handler" \
  grep -qF '{ type = "command", command = "echo audit" }' "$fx/codex/config.toml"
snapshot "$fx" >"$TMP/edited-block.before"
EDITED_BLOCK="the enmaas guard block was edited by hand"
fx_run edited-block 1 --skill-only
check "edited block: install says the block was edited by hand" log_says "$EDITED_BLOCK"
fx_run edited-block 1 --skill-only --uninstall
check "edited block: uninstall says the block was edited by hand" log_says "$EDITED_BLOCK"
snapshot "$fx" >"$TMP/edited-block.after"
check "edited block: nothing changed" \
  cmp -s "$TMP/edited-block.before" "$TMP/edited-block.after"

# A guard table left without its marker lines is still a registration.
# Uninstall refuses and keeps the guard copy the table points at.
fx="$FIXTURES/unmarked"
mkdir -p "$fx/codex"
fx_run unmarked 0 --skill-only
grep -vxF -e "$BEGIN_MARK" -e "$END_MARK" "$fx/codex/config.toml" >"$TMP/unmarked.toml"
cp "$TMP/unmarked.toml" "$fx/codex/config.toml"
snapshot "$fx" >"$TMP/unmarked.before"
UNMARKED="the enmaas guard is registered in config.toml without the enmaas markers"
fx_run unmarked 1 --skill-only --uninstall
check "unmarked: uninstall says the guard is registered without markers" log_says "$UNMARKED"
check "unmarked: the guard copy is still there" \
  test -f "$fx/data/enmaas/guard/hooks/pre-tool-use.py"
fx_run unmarked 1 --skill-only
check "unmarked: install says the guard is registered without markers" log_says "$UNMARKED"
snapshot "$fx" >"$TMP/unmarked.after"
check "unmarked: nothing changed" cmp -s "$TMP/unmarked.before" "$TMP/unmarked.after"

# A skill copy that fails part way leaves the installed skill in place.
CP_SHIM="$TMP/failing-cp"
mkdir -p "$CP_SHIM"
# shellcheck disable=SC2016 # the shim expands these itself
printf '#!/bin/sh\ncase "$*" in *skills/enmaas*) echo "simulated copy failure" >&2; exit 1 ;; esac\nexec "%s" "$@"\n' \
  "$REAL_CP" >"$CP_SHIM/cp"
chmod +x "$CP_SHIM/cp"
fx="$FIXTURES/skill-copy"
mkdir -p "$fx/claude"
fx_run skill-copy 0 --skill-only
printf 'kept\n' >"$fx/claude/skills/enmaas/user-note.txt"
snapshot "$fx/claude/skills/enmaas" >"$TMP/skill-copy.before"
FX_PATH="$CP_SHIM" fx_run skill-copy 1 --skill-only
check "skill copy: the copy error is shown" log_says "simulated copy failure"
check "skill copy: the failure says the installed skill is unchanged" \
  log_says "The installed skill at $fx/claude/skills/enmaas, if any, is unchanged."
# A missing skill makes the snapshot fail; the comparison below reports it.
snapshot "$fx/claude/skills/enmaas" >"$TMP/skill-copy.after" 2>&1 || true
check "skill copy: the installed skill is unchanged" \
  cmp -s "$TMP/skill-copy.before" "$TMP/skill-copy.after"
check "skill copy: no staged skill copies left behind" \
  test "$(find "$fx/claude/skills" -mindepth 1 -maxdepth 1 | wc -l)" -eq 1

# A guard copy that is a relative symbolic link survives a failed swap. The
# link points nowhere while it waits in the old-copy directory.
MV_SHIM="$TMP/failing-mv"
mkdir -p "$MV_SHIM"
fx="$FIXTURES/guard-link"
mkdir -p "$fx/claude"
fx_run guard-link 0 --skill-only
LINK_PARENT="$fx/data/enmaas"
mv "$LINK_PARENT/guard" "$LINK_PARENT/guard-real"
ln -s guard-real "$LINK_PARENT/guard"
# Only the rename of the new copy fails. The link is put back.
# shellcheck disable=SC2016 # the shim expands these itself
printf '#!/bin/sh\ncase "$1" in */.guard-new.*) echo "simulated rename failure" >&2; exit 1 ;; esac\nexec "%s" "$@"\n' \
  "$REAL_MV" >"$MV_SHIM/mv"
chmod +x "$MV_SHIM/mv"
FX_PATH="$MV_SHIM" fx_run guard-link 1 --skill-only
check "guard link: the relative link is back in place" \
  test "$(readlink "$LINK_PARENT/guard")" = guard-real
check "guard link: the failure says the previous copy is back" \
  log_says "Put the previous copy back at $LINK_PARENT/guard."
check "guard link: no staged or old guard copies left behind" \
  test "$(find "$LINK_PARENT" -mindepth 1 -maxdepth 1 | wc -l)" -eq 2
# Every move into the guard path fails, so the link cannot be put back either.
# The backup is kept and the message names it.
# shellcheck disable=SC2016 # the shim expands these itself
printf '#!/bin/sh\nfor last; do :; done\nif [ "$last" = "%s" ]; then echo "simulated rename failure" >&2; exit 1; fi\nexec "%s" "$@"\n' \
  "$LINK_PARENT/guard" "$REAL_MV" >"$MV_SHIM/mv"
FX_PATH="$MV_SHIM" fx_run guard-link 1 --skill-only
LINK_BACKUP="$(find "$LINK_PARENT" -mindepth 2 -maxdepth 2 -path '*/.guard-old.*/guard')"
check "guard link: the backup link still exists" test -L "$LINK_BACKUP"
check "guard link: the backup still points at the sibling directory" \
  test "$(readlink "$LINK_BACKUP")" = guard-real
check "guard link: the failure names the backup" log_says "It is kept at $LINK_BACKUP."
check "guard link: the failure names the registered guard" \
  log_says "The hosts run the guard from $LINK_PARENT/guard/hooks/pre-tool-use.py"

# A data dir with a space, quotes, a dollar sign, a backslash and a
# backtick. The registered command must still run the guard.
fx="$FIXTURES/odd-path"
mkdir -p "$fx/claude" "$fx/codex"
# shellcheck disable=SC2016 # the name is meant to hold a literal $HOME
ODD_DATA="$fx/"'odd dir $HOME "q" \z `t`'
FX_DATA="$ODD_DATA" fx_run odd-path 0 --skill-only
ODD_COMMAND="$(registered_command "$fx/claude/settings.json")" || ODD_COMMAND="none registered"
out="$(run_guard "$ODD_COMMAND" "$(read_event "$ANSWER")")" || out="guard exited non-zero"
check "odd path: the registered command denies a protected read" is_deny "$out"
out="$(run_guard "$ODD_COMMAND" "$(read_event "$ORDINARY")")" || out="guard exited non-zero"
check "odd path: the registered command allows an ordinary read" test -z "$out"
check "odd path: config.toml registers the same command" py '
import tomllib
config = tomllib.load(open(sys.argv[1], "rb"))
need(config["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == sys.argv[2])
' "$fx/codex/config.toml" "$ODD_COMMAND"
FX_DATA="$ODD_DATA" fx_run odd-path 0 --skill-only --uninstall
check "odd path: guard copy removed" test ! -e "$ODD_DATA/enmaas/guard"
check "odd path: settings.json has no guard entry" \
  test "$(guard_entries "$fx/claude/settings.json")" = 0

# A new guard copy that fails its check leaves the installed one in place.
fx="$FIXTURES/staged"
mkdir -p "$fx/claude" "$TMP/broken-python"
fx_run staged 0 --skill-only
snapshot "$fx/data/enmaas/guard" >"$TMP/staged.before"
# shellcheck disable=SC2016 # the shim expands these itself
printf '#!/bin/sh\ncase "$1 $2 $3 $4" in "-I -S -B "*/pre-tool-use.py) exit 1 ;; esac\nexec "%s" "$@"\n' \
  "$REAL_PYTHON" >"$TMP/broken-python/python3"
chmod +x "$TMP/broken-python/python3"
FX_PATH="$TMP/broken-python" fx_run staged 1 --skill-only
check "staged: the failure is reported" log_says "The new guard copy failed to run"
snapshot "$fx/data/enmaas/guard" >"$TMP/staged.after"
check "staged: the installed guard copy is unchanged" \
  cmp -s "$TMP/staged.before" "$TMP/staged.after"
check "staged: no staged or old guard copies left behind" \
  test "$(find "$fx/data/enmaas" -mindepth 1 -maxdepth 1 | wc -l)" -eq 1

# No write access stops the run before anything changes. Root can write
# anywhere, so these only run for a normal user.
if [[ "$(id -u)" -ne 0 ]]; then
  fx="$FIXTURES/read-only-data"
  mkdir -p "$fx/claude" "$fx/data"
  chmod 555 "$fx/data"
  snapshot "$fx" >"$TMP/read-only-data.before"
  fx_run read-only-data 1 --skill-only
  check "read-only data dir: the refusal names the directory" log_says "Cannot write to $fx/data"
  snapshot "$fx" >"$TMP/read-only-data.after"
  check "read-only data dir: nothing changed" \
    cmp -s "$TMP/read-only-data.before" "$TMP/read-only-data.after"
  chmod 755 "$fx/data"

  fx="$FIXTURES/read-only-codex"
  mkdir -p "$fx/claude" "$fx/codex"
  chmod 555 "$fx/codex"
  snapshot "$fx" >"$TMP/read-only-codex.before"
  fx_run read-only-codex 1 --skill-only
  check "read-only Codex dir: the refusal names the directory" log_says "Cannot write to $fx/codex"
  snapshot "$fx" >"$TMP/read-only-codex.after"
  check "read-only Codex dir: nothing changed" \
    cmp -s "$TMP/read-only-codex.before" "$TMP/read-only-codex.after"
  chmod 755 "$fx/codex"
fi

# A CLI that is listed but fails to uninstall is an error. It is never reported as absent.
SHIMS="$TMP/cli-shims"
mkdir -p "$SHIMS"
# shellcheck disable=SC2016 # the shim expands these itself
printf '%s\n' '#!/bin/sh' \
  'case "$1 $2" in' \
  '  "tool list") printf "enmaas-cli v0.0.0\n- enmaas\n" ;;' \
  '  "tool uninstall") echo "simulated uninstall failure" >&2; exit 2 ;;' \
  '  *) exit 3 ;;' \
  'esac' >"$SHIMS/uv"
printf '%s\n' '#!/bin/sh' 'exit 0' >"$SHIMS/pipx"
chmod +x "$SHIMS/uv" "$SHIMS/pipx"
FX_PATH="$SHIMS" fx_run cli-fails 1 --uninstall --cli-only
check "CLI uninstall failure: the tool's error is shown" log_says "simulated uninstall failure"
printf '%s\n' '#!/bin/sh' 'exit 0' >"$SHIMS/uv"
FX_PATH="$SHIMS" fx_run cli-absent 0 --uninstall --cli-only
check "CLI not listed: reported as not installed" log_says "uv: enmaas-cli not installed"

# A pipx that lists the CLI but fails to remove it is an error too.
# shellcheck disable=SC2016 # the shim expands these itself
printf '%s\n' '#!/bin/sh' \
  'case "$1" in' \
  '  list) printf "enmaas-cli 0.0.0\n" ;;' \
  '  uninstall) echo "simulated pipx failure" >&2; exit 1 ;;' \
  '  *) exit 3 ;;' \
  'esac' >"$SHIMS/pipx"
FX_PATH="$SHIMS" fx_run pipx-fails 1 --uninstall --cli-only
check "pipx uninstall failure: the tool's error is shown" log_says "simulated pipx failure"
check "pipx uninstall failure: the failure names pipx" log_says "pipx: could not remove enmaas-cli:"

# A uv that cannot list its installs proves nothing. With no other tool to
# check, uninstall fails.
# shellcheck disable=SC2016 # the shim expands these itself
printf '%s\n' '#!/bin/sh' \
  'case "$1 $2" in' \
  '  "tool list") echo "simulated list failure" >&2; exit 2 ;;' \
  '  *) exit 3 ;;' \
  'esac' >"$SHIMS/uv"
NO_PIPX="$TMP/no-pipx"
mkdir -p "$NO_PIPX/shims" "$NO_PIPX/core"
cp "$SHIMS/uv" "$NO_PIPX/shims/uv"
for tool in bash dirname grep sed; do
  ln -s "$(command -v "$tool")" "$NO_PIPX/core/$tool"
done
no_pipx_path="$NO_PIPX/shims:$NO_PIPX/core"
IFS=: read -ra path_parts <<<"$PATH"
for dir in "${path_parts[@]}"; do
  [[ -n "$dir" && ! -e "$dir/pipx" ]] || continue
  no_pipx_path="$no_pipx_path:$dir"
done
# shellcheck disable=SC2016 # the inner shell expands $1
check "no pipx on the PATH for the list-failure fixture" \
  bash -c 'PATH="$1"; ! command -v pipx >/dev/null' _ "$no_pipx_path"
FX_PATH_ONLY="$no_pipx_path" fx_run cli-list-fails 1 --uninstall --cli-only
check "CLI list failure: the tool's error is shown" log_says "simulated list failure"
check "CLI list failure: removal could not be confirmed" \
  log_says "Could not confirm that enmaas-cli is removed, because uv could not list its installs."
# If another tool confirms the CLI is absent, uninstall succeeds and names the
# tool that could not be checked.
printf '%s\n' '#!/bin/sh' 'exit 0' >"$SHIMS/pipx"
FX_PATH="$SHIMS" fx_run cli-list-partial 0 --uninstall --cli-only
check "CLI partial list failure: the unchecked tool is named" \
  log_says "note: uv could not be checked, so enmaas-cli may still be installed through it."

# --- Gateway URL fixtures --------------------------------------------------
#
# Each runs with --cli-only and its own HOME. A uv that does nothing stands in
# for the real one, so the CLI is not reinstalled; only the settings matter.

NOOP_UV="$TMP/noop-uv"
mkdir -p "$NOOP_UV"
printf '%s\n' '#!/bin/sh' 'exit 0' >"$NOOP_UV/uv"
chmod +x "$NOOP_UV/uv"

# An existing config.toml keeps every other line; base_url is replaced in place.
fx="$FIXTURES/gateway-replace"
mkdir -p "$fx/home/.config/enmaas"
printf '%s\n' '# my enmaas settings' 'default_model = "m"' \
  'base_url = "https://old.example.test"' 'concurrency = 2' '' \
  '[budget]' 'window_days = 30' 'tokens = 1000' >"$fx/home/.config/enmaas/config.toml"
sed 's|^base_url = .*|'"$GATEWAY_LINE"'|' "$fx/home/.config/enmaas/config.toml" \
  >"$TMP/gateway-replace.expected"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-replace 0 --cli-only \
  --gateway https://gw.example.test/
check "gateway replace: only the base_url line changed" \
  cmp -s "$fx/home/.config/enmaas/config.toml" "$TMP/gateway-replace.expected"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-replace 0 --cli-only \
  --gateway https://gw.example.test/
check "gateway replace: a second run is byte-identical" \
  cmp -s "$fx/home/.config/enmaas/config.toml" "$TMP/gateway-replace.expected"

# Without a base_url line, it goes above the first table and its comment.
fx="$FIXTURES/gateway-insert"
mkdir -p "$fx/home/.config/enmaas"
printf '%s\n' 'default_model = "m"' '' '# what I pay' '[prices."m"]' 'input = 1.0' \
  'output = 2.0' >"$fx/home/.config/enmaas/config.toml"
printf '%s\n' 'default_model = "m"' "$GATEWAY_LINE" '' '# what I pay' '[prices."m"]' \
  'input = 1.0' 'output = 2.0' >"$TMP/gateway-insert.expected"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-insert 0 --cli-only \
  --gateway https://gw.example.test/
check "gateway insert: base_url added before the first table, nothing else changed" \
  cmp -s "$fx/home/.config/enmaas/config.toml" "$TMP/gateway-insert.expected"

# A URL without a scheme is refused before anything changes.
fx="$FIXTURES/gateway-bad"
mkdir -p "$fx/home/.config/enmaas"
cp "$FIXTURES/gateway-replace/home/.config/enmaas/config.toml" "$fx/home/.config/enmaas/"
snapshot "$fx" >"$TMP/gateway-bad.before"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-bad 1 --cli-only --gateway not-a-url
check "gateway bad: the refusal names the URL" \
  log_says "Gateway URL must start with http:// or https://"
snapshot "$fx" >"$TMP/gateway-bad.after"
check "gateway bad: nothing changed" cmp -s "$TMP/gateway-bad.before" "$TMP/gateway-bad.after"

# No URL anywhere and no terminal to ask on: stop and say how to give one.
fx="$FIXTURES/gateway-none"
mkdir -p "$fx/home"
snapshot "$fx" >"$TMP/gateway-none.before"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-none 1 --cli-only
check "gateway none: the refusal says how to give the URL" log_says "$NO_GATEWAY"
snapshot "$fx" >"$TMP/gateway-none.after"
check "gateway none: nothing changed" cmp -s "$TMP/gateway-none.before" "$TMP/gateway-none.after"

# $ENMAAS_BASE_URL is used as it is and nothing is written.
fx="$FIXTURES/gateway-env"
mkdir -p "$fx/home"
snapshot "$fx" >"$TMP/gateway-env.before"
ENMAAS_BASE_URL=https://env.example.test FX_HOME="$fx/home" FX_PATH="$NOOP_UV" \
  fx_run gateway-env 0 --cli-only
check "gateway env: the install says the environment URL will be used" \
  log_says "\$ENMAAS_BASE_URL is set, so the CLI will use https://env.example.test"
snapshot "$fx" >"$TMP/gateway-env.after"
check "gateway env: nothing written" cmp -s "$TMP/gateway-env.before" "$TMP/gateway-env.after"

# An explicit gateway does not make an environment URL safe to print.
fx="$FIXTURES/gateway-env-hidden"
mkdir -p "$fx/home"
ENMAAS_BASE_URL='https://UserSecret:PassSecret@g.test' FX_HOME="$fx/home" FX_PATH="$NOOP_UV" \
  fx_run gateway-env-hidden 0 --cli-only --gateway https://explicit.example.test
check "gateway precedence: explicit URL is saved" \
  grep -qF 'base_url = "https://explicit.example.test"' "$fx/home/.config/enmaas/config.toml"
check "gateway precedence: the fixed note explains the environment override" \
  log_says '$ENMAAS_BASE_URL is set. The CLI uses it before config.toml.'
check "gateway precedence: environment credentials are omitted" \
  test "$(grep -cE -- 'UserSecret|PassSecret' "$FX_LOG" || true)" = 0

# Gateway URLs that cannot be used are refused before anything changes, and
# the refusal says what is wrong.
fx="$FIXTURES/gateway-invalid"
mkdir -p "$fx/home"
snapshot "$fx" >"$TMP/gateway-invalid.before"
BAD_URLS=("https://" "https://g.test:bad" "https://g.test:" "https://g.test/?x=1" \
  "https://g.test/#top" "ftp://g.test" "https://[::1" "https://user:pw@g.test" \
  "http://gateway.example.test" "http://127.0.0.1.example.test" "http://localhost.example.test")
BAD_REASONS=("has no host name" "has a port that is not a number from 0 to 65535" \
  "has no port number after the colon" "must not have a query (?) or a fragment (#)" \
  "must not have a query (?) or a fragment (#)" "must start with http:// or https://" \
  "is not a valid URL" "must not contain credentials (user@host)" \
  "must use https:// for a host other than localhost" \
  "must use https:// for a host other than localhost" \
  "must use https:// for a host other than localhost")
BAD_URLS+=(
  'https://UserSecret:PassSecret@g.test'
  'https://User%53ecret:Pass%53ecret@g.test'
  'https://UserSecret:PassSecret@[broken'
  'https://UserSecret:PassSecret@g.test:bad'
  'ftp://UserSecret:PassSecret@g.test'
  'http://UserSecret:PassSecret@g.test'
  'https://UserSecret:PassSecret@g.test?x=1'
  'https://UserSecret:PassSecret@g.test#part'
  'https://UserSecret:PassSecret@g.test/a b'
  'https://UserSecret:PassSecret@'
)
BAD_REASONS+=(
  'must not contain credentials (user@host)'
  'must not contain credentials (user@host)'
  'is not a valid URL'
  'has a port that is not a number from 0 to 65535'
  'must start with http:// or https://'
  'must use https:// for a host other than localhost'
  'must not contain credentials (user@host)'
  'must not contain credentials (user@host)'
  'must not contain spaces'
  'has no host name'
)
for index in "${!BAD_URLS[@]}"; do
  FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-invalid 1 --cli-only \
    --gateway "${BAD_URLS[$index]}"
  check "gateway invalid: ${BAD_URLS[$index]} is refused with the reason" \
    log_says "Gateway URL ${BAD_REASONS[$index]}"
  check "gateway invalid: supplied URL stays out of diagnostics" \
    test "$(grep -cF -- "${BAD_URLS[$index]}" "$FX_LOG" || true)" = 0
  check "gateway invalid: parser details stay out of diagnostics" \
    test "$(grep -cF -- "Invalid IPv6 URL" "$FX_LOG" || true)" = 0
  check "gateway invalid: synthetic credentials stay out of diagnostics" \
    test "$(grep -cE -- 'UserSecret|PassSecret|User%53ecret|Pass%53ecret' "$FX_LOG" || true)" = 0
done
snapshot "$fx" >"$TMP/gateway-invalid.after"
check "gateway invalid: nothing changed" \
  cmp -s "$TMP/gateway-invalid.before" "$TMP/gateway-invalid.after"

# The scheme is saved in lower case, the host as given, and every trailing
# slash is removed.
fx="$FIXTURES/gateway-normal"
mkdir -p "$fx/home"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-normal 0 --cli-only \
  --gateway 'HTTPS://Host.Example/'
check "gateway normal: HTTPS://Host.Example/ is saved as https://Host.Example" \
  holds_exactly "$fx/home/.config/enmaas/config.toml" 'base_url = "https://Host.Example"'
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-normal 0 --cli-only \
  --gateway 'https://host/v1//'
check "gateway normal: https://host/v1// is saved as https://host/v1" \
  holds_exactly "$fx/home/.config/enmaas/config.toml" 'base_url = "https://host/v1"'

# Plain http is accepted only for a gateway on this machine.
for url in 'http://localhost:8080/' 'HTTP://LOCALHOST:8080' 'http://127.0.0.1:8080/' \
  'http://127.8.9.10/v1' 'http://[::1]:8080/'; do
  FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-normal 0 --cli-only --gateway "$url"
  saved="http://${url#*://}"
  saved="${saved%/}"
  check "gateway normal: $url is saved as $saved" \
    holds_exactly "$fx/home/.config/enmaas/config.toml" "base_url = \"$saved\""
done

# A comment at the end of the base_url line stays when the value is replaced.
# The old value holds a # of its own, which is part of the string.
fx="$FIXTURES/gateway-comment"
mkdir -p "$fx/home/.config/enmaas"
printf '%s\n' 'base_url = "https://old.test/#x"  # keep this note' 'concurrency = 2' \
  >"$fx/home/.config/enmaas/config.toml"
printf '%s\n' "$GATEWAY_LINE  # keep this note" 'concurrency = 2' \
  >"$TMP/gateway-comment.expected"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-comment 0 --cli-only \
  --gateway https://gw.example.test/
check "gateway comment: the comment on the base_url line is kept" \
  cmp -s "$fx/home/.config/enmaas/config.toml" "$TMP/gateway-comment.expected"

# A config.toml with CRLF line endings keeps them, when base_url is replaced
# and when it is added.
fx="$FIXTURES/gateway-crlf"
mkdir -p "$fx/home/.config/enmaas"
printf 'default_model = "m"\r\nbase_url = "https://old.test"\r\n\r\n[budget]\r\ntokens = 1\r\n' \
  >"$fx/home/.config/enmaas/config.toml"
printf 'default_model = "m"\r\n%s\r\n\r\n[budget]\r\ntokens = 1\r\n' "$GATEWAY_LINE" \
  >"$TMP/gateway-crlf.expected"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-crlf 0 --cli-only \
  --gateway https://gw.example.test/
check "gateway CRLF: a replaced base_url keeps the CRLF line endings" \
  cmp -s "$fx/home/.config/enmaas/config.toml" "$TMP/gateway-crlf.expected"
printf 'default_model = "m"\r\n\r\n[budget]\r\ntokens = 1\r\n' \
  >"$fx/home/.config/enmaas/config.toml"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-crlf 0 --cli-only \
  --gateway https://gw.example.test/
check "gateway CRLF: an added base_url uses CRLF too" \
  cmp -s "$fx/home/.config/enmaas/config.toml" "$TMP/gateway-crlf.expected"

# A URL the installer would keep is checked as well.
fx="$FIXTURES/gateway-env-bad"
mkdir -p "$fx/home"
ENMAAS_BASE_URL=https:// FX_HOME="$fx/home" FX_PATH="$NOOP_UV" \
  fx_run gateway-env-bad 1 --cli-only
check "gateway env bad: the refusal names \$ENMAAS_BASE_URL and the problem" \
  log_says "\$ENMAAS_BASE_URL has no host name"
check "gateway env bad: the refusal says to fix or unset it" \
  log_says "Fix or unset \$ENMAAS_BASE_URL, then run this again."
fx="$FIXTURES/gateway-config-bad"
mkdir -p "$fx/home/.config/enmaas"
printf '%s\n' 'base_url = "https://"' >"$fx/home/.config/enmaas/config.toml"
snapshot "$fx" >"$TMP/gateway-config-bad.before"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-config-bad 1 --cli-only
check "gateway config bad: the refusal names base_url and the problem" \
  log_says "base_url in ~/.config/enmaas/config.toml has no host name"
check "gateway config bad: the refusal says how to fix it" \
  log_says "Run this again with --gateway URL, or fix base_url in ~/.config/enmaas/config.toml."
snapshot "$fx" >"$TMP/gateway-config-bad.after"
check "gateway config bad: nothing changed" \
  cmp -s "$TMP/gateway-config-bad.before" "$TMP/gateway-config-bad.after"
# A base_url of only spaces counts as missing.
printf '%s\n' 'base_url = "   "' >"$fx/home/.config/enmaas/config.toml"
FX_HOME="$fx/home" FX_PATH="$NOOP_UV" fx_run gateway-config-bad 1 --cli-only
check "gateway config blank: a blank base_url counts as missing" log_says "$NO_GATEWAY"

# Stdin is a terminal but /dev/tty cannot be opened: the command runs in a
# new session with no controlling terminal. A Python process leads that
# session, so the shell under it cannot take the terminal as its own. The
# install stops with the usual message and no shell error.
PTY_RUN='
import os, subprocess
master, slave = os.openpty()
leader = [sys.executable, "-c", "import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))"]
with open(sys.argv[1], "wb") as log:
    status = subprocess.call(leader + sys.argv[2:], stdin=slave, stdout=log,
                             stderr=subprocess.STDOUT, start_new_session=True)
raise SystemExit(status)
'
fx="$FIXTURES/gateway-no-tty"
mkdir -p "$fx/home"
# shellcheck disable=SC2016 # the inner shell expands this
if py "$PTY_RUN" "$TMP/no-tty-probe.log" bash -c \
  '[[ -t 0 ]] && ! { exec 3<>/dev/tty; } 2>/dev/null'; then
  FX_LOG="$TMP/fixture-gateway-no-tty.log"
  status=0
  (cd "$REPO" && env CLAUDE_CONFIG_DIR="$fx/claude" CODEX_HOME="$fx/codex" \
    XDG_DATA_HOME="$fx/data" HOME="$fx/home" PATH="$NOOP_UV:$PATH" \
    python3 -B -c "$PRELUDE$PTY_RUN" "$FX_LOG" ./install.sh --cli-only) || status=$?
  check "gateway no tty: install.sh exits 1" test "$status" -eq 1
  check "gateway no tty: the refusal says how to give the URL" log_says "$NO_GATEWAY"
  check "gateway no tty: no shell error about /dev/tty" bash -c '! grep -qF /dev/tty "$1"' _ "$FX_LOG"
else
  echo "SKIP: fixture gateway-no-tty: this system opens /dev/tty without a controlling terminal"
fi

# With a terminal, the install asks once and saves the answer. script(1)
# provides the pseudo-terminal; util-linux and BSD spell it differently.
fx="$FIXTURES/gateway-prompt"
mkdir -p "$fx/home"
SCRIPT_KIND=""
if command -v script >/dev/null 2>&1; then
  if script -qefc true /dev/null </dev/null >/dev/null 2>&1; then
    SCRIPT_KIND=util-linux
  elif script -q /dev/null true </dev/null >/dev/null 2>&1; then
    SCRIPT_KIND=bsd
  fi
fi
if [[ -z "$SCRIPT_KIND" ]]; then
  echo "SKIP: fixture gateway-prompt: no usable script command, so there is no pseudo-terminal to answer the prompt"
else
  FX_LOG="$TMP/fixture-gateway-prompt.log"
  status=0
  if [[ "$SCRIPT_KIND" == util-linux ]]; then
    pty_run=(script -qefc "./install.sh --cli-only" /dev/null)
  else
    pty_run=(script -q /dev/null ./install.sh --cli-only)
  fi
  (cd "$REPO" && printf 'https://prompted.example.test/\n' \
    | env CLAUDE_CONFIG_DIR="$fx/claude" CODEX_HOME="$fx/codex" XDG_DATA_HOME="$fx/data" \
      HOME="$fx/home" PATH="$NOOP_UV:$PATH" "${pty_run[@]}") >"$FX_LOG" 2>&1 || status=$?
  check "gateway prompt: install.sh exits 0" test "$status" -eq 0
  check "gateway prompt: the question was asked" \
    log_says "Gateway URL (your organization gives you this): "
  check "gateway prompt: the answer is saved without the trailing slash" \
    holds_exactly "$fx/home/.config/enmaas/config.toml" 'base_url = "https://prompted.example.test"'
fi

# --- A machine with neither uv nor pipx --------------------------------------
#
# The installer makes the command its own environment with the venv module.
# When this Python cannot do that either, it stops before anything changes
# and says what to install.

# A PATH like the current one with no uv and no pipx on it. A directory that
# holds one of them is replaced by a directory of links to everything else in
# it, so the tools that live beside uv in /usr/bin are still found.
BARE="$TMP/bare"
mkdir -p "$BARE"
bare_path=""
bare_count=0
IFS=: read -ra path_parts <<<"$PATH"
for dir in "${path_parts[@]}"; do
  [[ -n "$dir" && -d "$dir" ]] || continue
  if [[ -e "$dir/uv" || -e "$dir/pipx" ]]; then
    bare_count=$((bare_count + 1))
    mirror="$BARE/mirror-$bare_count"
    mkdir -p "$mirror"
    for entry in "$dir"/*; do
      case "$(basename "$entry")" in
        uv|uvx|pipx) ;;
        *) ln -s "$entry" "$mirror/" 2>/dev/null || true ;;
      esac
    done
    dir="$mirror"
  fi
  bare_path="${bare_path:+$bare_path:}$dir"
done
# shellcheck disable=SC2016 # the inner shell expands $1
check "the bare PATH has no uv and no pipx, and still has python3" \
  bash -c 'PATH="$1"; ! command -v uv >/dev/null && ! command -v pipx >/dev/null && command -v python3 >/dev/null' \
  _ "$bare_path"

# A python3 that cannot import ensurepip, as on Debian without python3-venv.
NO_VENV="$TMP/no-venv"
mkdir -p "$NO_VENV"
# shellcheck disable=SC2016 # the shim expands these itself
printf '%s\n' '#!/bin/sh' \
  'case "$*" in *ensurepip*) exit 1 ;; esac' \
  "exec '$REAL_PYTHON' \"\$@\"" >"$NO_VENV/python3"
chmod +x "$NO_VENV/python3"

fx="$FIXTURES/no-installer"
mkdir -p "$fx/home"
FX_HOME="$fx/home" FX_PATH_ONLY="$NO_VENV:$bare_path" fx_run no-installer 1 --cli-only \
  --gateway https://gw.example.test
check "no installer: the message says nothing can install the command" \
  log_says "Nothing here can install the enmaas command"
check "no installer: the message says how to get uv" \
  log_says "curl -LsSf https://astral.sh/uv/install.sh | sh"
check "no installer: it stopped before writing the config" test ! -e "$fx/home/.config"
check "no installer: it stopped before making a data directory" test ! -e "$fx/data"

# With a Python that can make an environment, the command is installed there.
fx="$FIXTURES/own-env"
mkdir -p "$fx/home"
if "$REAL_PYTHON" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  FX_HOME="$fx/home" FX_PATH_ONLY="$bare_path" fx_run own-env 0 --cli-only \
    --gateway https://gw.example.test
  check "own environment: the run says where the environment is" \
    log_says "so the command gets its own environment at $fx/data/enmaas/venv"
  check "own environment: the command is linked into ~/.local/bin" \
    test "$(readlink "$fx/home/.local/bin/enmaas")" = "$fx/data/enmaas/venv/bin/enmaas"
  check "own environment: the linked command runs" \
    bash -c '"$1" --version | grep -q "^enmaas "' _ "$fx/home/.local/bin/enmaas"
  check "own environment: a ~/.local/bin that is not on PATH is reported" \
    log_says "$fx/home/.local/bin is not on your PATH."
  check "own environment: the gateway URL is saved" \
    holds_exactly "$fx/home/.config/enmaas/config.toml" 'base_url = "https://gw.example.test"'

  # A second run reinstalls into the same environment, also with uv on PATH,
  # so there is never a second copy.
  FX_HOME="$fx/home" fx_run own-env 0 --cli-only
  check "own environment: a later run with uv on PATH keeps using the environment" \
    log_says "reinstalling into the command's own environment at $fx/data/enmaas/venv"
  FX_HOME="$fx/home" FX_PATH="$fx/home/.local/bin" fx_run own-env 0 --cli-only
  check "own environment: nothing is said about PATH once the command is found" \
    bash -c '! grep -qF "is not on your PATH" "$1"' _ "$FX_LOG"

  FX_HOME="$fx/home" FX_PATH_ONLY="$bare_path" fx_run own-env 0 --uninstall --cli-only
  check "own environment: uninstall says what it removed" \
    log_says "removed the environment at $fx/data/enmaas/venv and its link"
  check "own environment: uninstall removes the environment" test ! -e "$fx/data/enmaas/venv"
  check "own environment: uninstall removes the link" \
    bash -c '[[ ! -e "$1" && ! -L "$1" ]]' _ "$fx/home/.local/bin/enmaas"

  # A file at the link's path that the installer did not put there is kept.
  fx="$FIXTURES/own-env-taken"
  mkdir -p "$fx/home/.local/bin"
  printf '%s\n' '#!/bin/sh' 'echo mine' >"$fx/home/.local/bin/enmaas"
  FX_HOME="$fx/home" FX_PATH_ONLY="$bare_path" fx_run own-env-taken 1 --cli-only \
    --gateway https://gw.example.test
  check "own environment: a command already at the link's path is refused" \
    log_says "exists and this installer did not create it"
  check "own environment: that command is left as it was" \
    holds_exactly "$fx/home/.local/bin/enmaas" '#!/bin/sh
echo mine'
  check "own environment: the refusal came before the environment was made" \
    test ! -e "$fx/data/enmaas"
else
  echo "SKIP: this python3 cannot make an environment, so the own-environment fixtures did not run"
fi

# --- Pi ----------------------------------------------------------------------
#
# Pi gets the same skill, and one extension file for the guard. The file's
# first line marks it as the installer's own.

PI_SRC="$REPO/hosts/pi/enmaas-guard.ts"

# No pi directory: pi is skipped, as the other hosts are.
fx="$FIXTURES/pi-absent"
mkdir -p "$fx"
fx_run pi-absent 0 --skill-only
check "pi absent: the skill step says it is skipped" log_says "  pi: not installed here, skipping"
check "pi absent: no pi directory is made" test ! -e "$fx/pi"

fx="$FIXTURES/pi-host"
mkdir -p "$fx/pi" "$fx/home"
FX_HOME="$fx/home" fx_run pi-host 0 --skill-only
check "pi: the extension is the one in the repository" \
  cmp -s "$PI_SRC" "$fx/pi/extensions/enmaas-guard.ts"
check "pi: the skill is installed" test -f "$fx/pi/skills/enmaas/SKILL.md"
check "pi: the run says how to load the extension" \
  log_says "Next: run /reload in pi, or start a new session."
check "pi: the guard copy the extension runs is installed" \
  test -f "$fx/data/enmaas/guard/hooks/pre-tool-use.py"
check "pi: no temporary file is left beside the extension" \
  bash -c '[[ "$(ls "$1")" == enmaas-guard.ts ]]' _ "$fx/pi/extensions"

# A second run replaces the installer's own file, also one that was edited.
printf '%s\n' '// enmaas output guard for pi.' 'export default function () {}' \
  >"$fx/pi/extensions/enmaas-guard.ts"
FX_HOME="$fx/home" fx_run pi-host 0 --skill-only
check "pi: a second run puts the repository's extension back" \
  cmp -s "$PI_SRC" "$fx/pi/extensions/enmaas-guard.ts"

FX_HOME="$fx/home" fx_run pi-host 0 --skill-only --dry-run
check "pi dry run: it names the extension it would install" \
  log_says "$fx/pi/extensions/enmaas-guard.ts: would install the enmaas guard extension"

FX_HOME="$fx/home" fx_run pi-host 0 --skill-only --uninstall
check "pi uninstall: it says the extension is removed" \
  log_says "$fx/pi/extensions/enmaas-guard.ts: removed the enmaas guard extension"
check "pi uninstall: the extension is gone" test ! -e "$fx/pi/extensions/enmaas-guard.ts"
check "pi uninstall: the skill is gone" test ! -e "$fx/pi/skills/enmaas"

# An extension file the installer did not write is never replaced or removed.
fx="$FIXTURES/pi-foreign"
mkdir -p "$fx/pi/extensions" "$fx/home"
printf '%s\n' '// my own extension' 'export default function () {}' \
  >"$fx/pi/extensions/enmaas-guard.ts"
cp "$fx/pi/extensions/enmaas-guard.ts" "$TMP/pi-foreign.before"
FX_HOME="$fx/home" fx_run pi-foreign 1 --skill-only
check "pi foreign file: the refusal says the installer did not write it" \
  log_says "exists and this installer did not write it"
check "pi foreign file: it is left as it was" \
  cmp -s "$TMP/pi-foreign.before" "$fx/pi/extensions/enmaas-guard.ts"
check "pi foreign file: the refusal came before the skill was copied" \
  test ! -e "$fx/pi/skills"
FX_HOME="$fx/home" fx_run pi-foreign 0 --skill-only --uninstall
check "pi foreign file: uninstall leaves it too" \
  cmp -s "$TMP/pi-foreign.before" "$fx/pi/extensions/enmaas-guard.ts"

# A skill already in ~/.agents/skills, where pi reads too, is not doubled.
fx="$FIXTURES/pi-agents-skill"
mkdir -p "$fx/pi" "$fx/home/.agents/skills/enmaas"
printf '%s\n' '---' 'name: enmaas' 'description: mine' '---' \
  >"$fx/home/.agents/skills/enmaas/SKILL.md"
FX_HOME="$fx/home" fx_run pi-agents-skill 0 --skill-only
check "pi with a skill in ~/.agents: the run says it is left as it is" \
  log_says "a skill is already at $fx/home/.agents/skills/enmaas"
check "pi with a skill in ~/.agents: no second copy is made" test ! -e "$fx/pi/skills/enmaas"
check "pi with a skill in ~/.agents: that skill is not changed" \
  holds_exactly "$fx/home/.agents/skills/enmaas/SKILL.md" '---
name: enmaas
description: mine
---'
check "pi with a skill in ~/.agents: the extension is still installed" \
  cmp -s "$PI_SRC" "$fx/pi/extensions/enmaas-guard.ts"

echo
if [[ $FAILS -eq 0 ]]; then
  echo "install test: all checks passed"
else
  echo "install test: $FAILS check(s) failed"
  exit 1
fi
