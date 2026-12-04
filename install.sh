#!/usr/bin/env bash
# Install the enmaas CLI, its agent skill and its output guard.
#
# The CLI is the tool. The skill tells an agent when to use it. The guard is a
# hook that stops an agent from reading a protected answer file directly.
# Claude Code and Codex use the same skill format and the same hook data, so
# one copy of each serves both. Pi takes the same skill, and its guard is an
# extension that runs the same guard script. Each part goes to every host
# found here.
#
# Usage:
#   ./install.sh                  install the CLI, the skill and the guard
#   ./install.sh --cli-only       install just the CLI
#   ./install.sh --skill-only     install just the skill and the guard
#   ./install.sh --no-hook        skip the guard
#   ./install.sh --gateway URL    save URL in ~/.config/enmaas/config.toml
#   ./install.sh --key-file PATH  key file to use (default ~/.secrets/enmaas)
#   ./install.sh --uninstall      remove what this script installs
#   ./install.sh --dry-run        print what would happen and change nothing
#   ./install.sh -h, --help       show this help
#
# Options can be combined. Without --gateway, an install that includes the CLI
# uses $ENMAAS_BASE_URL or the base_url already in config.toml. If neither is
# set, it asks for the URL when run from a terminal and stops otherwise.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_SRC="$HERE/skills/enmaas"
HOOKS_JSON="$HERE/hooks/hooks.json"
GUARD_FILES=(
  hooks/pre-tool-use.py
  src/enmaas_cli/__init__.py
  src/enmaas_cli/outputs.py
  src/enmaas_cli/containment.py
)

CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
CODEX_DIR="${CODEX_HOME:-$HOME/.codex}"
# Pi has no hook file. Its guard is an extension, one file that pi loads from
# its extensions directory. The first line of that file marks it as ours.
PI_DIR="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}"
PI_EXTENSION_SRC="$HERE/hosts/pi/enmaas-guard.ts"
PI_EXTENSION="$PI_DIR/extensions/enmaas-guard.ts"
PI_MARK="// enmaas output guard for pi."
# Pi also reads skills from here, as other agents do. A skill already there
# is used as it is, so pi does not find two skills with one name.
AGENTS_SKILL="$HOME/.agents/skills/enmaas"
DATA_DIR="${XDG_DATA_HOME:-}"
[[ "$DATA_DIR" == /* ]] || DATA_DIR="$HOME/.local/share"
GUARD_PARENT="$DATA_DIR/enmaas"
GUARD_DIR="$GUARD_PARENT/guard"
GUARD_SCRIPT="$GUARD_DIR/hooks/pre-tool-use.py"
# Where the CLI goes when neither uv nor pipx is here to install it: its own
# environment, and a link to its command in the usual place for user commands.
VENV_DIR="$GUARD_PARENT/venv"
BIN_DIR="$HOME/.local/bin"
BIN_LINK="$BIN_DIR/enmaas"
CONFIG_FILE="$HOME/.config/enmaas/config.toml"
DEFAULT_KEY="$HOME/.secrets/enmaas"

DO_CLI=1
DO_SKILL=1
DO_HOOK=1
DRY_RUN=0
UNINSTALL=0
GATEWAY=""
GATEWAY_GIVEN=0
KEY_FILE=""
KEY_FILE_GIVEN=0

usage_error() { printf '%s\n' "$*" >&2; exit 2; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --cli-only)   DO_SKILL=0; DO_HOOK=0 ;;
    --skill-only) DO_CLI=0 ;;
    --no-hook)    DO_HOOK=0 ;;
    --dry-run)    DRY_RUN=1 ;;
    --uninstall)  UNINSTALL=1 ;;
    --gateway)
      [[ $# -ge 2 ]] || usage_error "--gateway needs a URL"
      GATEWAY="$2"; GATEWAY_GIVEN=1; shift ;;
    --gateway=*)  GATEWAY="${1#*=}"; GATEWAY_GIVEN=1 ;;
    --key-file)
      [[ $# -ge 2 ]] || usage_error "--key-file needs a path"
      KEY_FILE="$2"; KEY_FILE_GIVEN=1; shift ;;
    --key-file=*) KEY_FILE="${1#*=}"; KEY_FILE_GIVEN=1 ;;
    -h|--help)
      # Print the header comment, from line 2 to the first blank line.
      awk 'NR == 1 { next } /^$/ { exit } { sub(/^# ?/, ""); print }' "${BASH_SOURCE[0]}"
      exit 0 ;;
    *)            usage_error "unknown option: $1" ;;
  esac
  shift
done

if [[ $UNINSTALL -eq 1 && ( $GATEWAY_GIVEN -eq 1 || $KEY_FILE_GIVEN -eq 1 ) ]]; then
  usage_error "--gateway and --key-file do not apply to --uninstall."
fi
if [[ $KEY_FILE_GIVEN -eq 1 && -z "$KEY_FILE" ]]; then
  usage_error "--key-file needs a path"
fi

say() { printf '%s\n' "$*"; }
run() { if [[ $DRY_RUN -eq 1 ]]; then say "  would run: $*"; else "$@"; fi; }
die() { printf '%s\n' "$*" >&2; exit 1; }
indent() { printf '%s\n' "$1" | sed 's/^/    /'; }

# A new skill or guard copy is built in STAGE. The old copy at TARGET waits in
# ASIDE until the new one is in place. If the script stops part way, put the
# old copy back. A copy that cannot be put back is kept, and the message says
# where it is. TARGET_NOTE adds a sentence to that message.
STAGE=""
ASIDE=""
TARGET=""
TARGET_NOTE=""
cleanup() {
  local backup
  if [[ -n "$STAGE" ]]; then
    rm -rf "$STAGE"
  fi
  [[ -n "$ASIDE" ]] || return 0
  backup="$ASIDE/$(basename "$TARGET")"
  # The old copy may be a relative symbolic link, which points nowhere while
  # it sits in ASIDE, so test for a link as well.
  if [[ -e "$backup" || -L "$backup" ]]; then
    if [[ -e "$TARGET" || -L "$TARGET" ]] || ! mv "$backup" "$TARGET"; then
      printf '%s\n' "Could not put the previous copy back at $TARGET." \
        "It is kept at $backup. Move it to $TARGET by hand.$TARGET_NOTE" >&2
      return 0
    fi
    printf '%s\n' "Put the previous copy back at $TARGET." >&2
  fi
  rm -rf "$ASIDE"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# --- Host configuration edits ------------------------------------------------
#
# One Python helper does every settings.json and config.toml edit, so the
# install and uninstall paths share the same parsing and the same rules.
# The first three arguments are the action, the target file and the mode.
# Mode 0 writes, 1 prints what it would write, and check only validates, so a
# broken file stops the run before anything has changed. It prints one status
# line.
#
# claude-add, claude-remove, codex-add and codex-remove take a matcher and the
# guard script path. Our hook is any handler whose command contains GUARD_ID.
# Only those handlers are added or removed; other handlers, groups and keys
# stay as they are.
#
# config-set-gateway and config-set-key-file take a value and set base_url or
# key_file at the top of the enmaas config.toml. config-get takes a key name and
# prints its string value, or nothing. Every other line stays as it is.
#
# config-check-url takes a URL and prints it as the CLI should use it. Its
# second argument is a label for the URL in messages, in place of a file.

edit_config() {
  python3 -I -B "$HERE/scripts/install_helper.py" "$@"
}

require_python() {
  command -v python3 >/dev/null 2>&1 || die "python3 is not on PATH. Install Python 3.11 or newer."
  if ! python3 -I -B -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    die "The guard runs under the python3 on PATH, which is $(python3 -V 2>&1).
It needs Python 3.11 or newer. Put a newer python3 first on PATH, or run
this again with --no-hook to skip the guard."
  fi
}

hook_matcher() {
  python3 -I -B -c '
import json, sys
with open(sys.argv[1], encoding="utf-8") as handle:
    print(json.load(handle)["hooks"]["PreToolUse"][0]["matcher"])
' "$HOOKS_JSON"
}

# Validate both host files before the first change on disk.
check_host_files() {
  local verb="$1" matcher="$2" script="$3"
  if [[ -d "$CLAUDE_DIR" ]]; then
    edit_config "claude-$verb" "$CLAUDE_DIR/settings.json" check "$matcher" "$script"
  fi
  if [[ -d "$CODEX_DIR" ]]; then
    edit_config "codex-$verb" "$CODEX_DIR/config.toml" check "$matcher" "$script"
  fi
}

# --- Write access ------------------------------------------------------------

# Print the nearest path at or above $1 that exists.
nearest_existing() {
  local dir="$1"
  while [[ ! -e "$dir" && "$dir" != "/" && "$dir" != "." ]]; do
    dir="$(dirname "$dir")"
  done
  printf '%s\n' "$dir"
}

# Refuse unless directory $2 exists and is writable, or can be created.
need_writable() {
  local label="$1" near
  near="$(nearest_existing "$2")"
  if [[ ! -d "$near" || ! -w "$near" ]]; then
    die "Cannot write to $near, which is needed for $label.
Fix its permissions, then run this again."
  fi
}

# Refuse unless $2, if present, can be removed: its parent and every
# directory inside it must be writable.
need_removable() {
  local label="$1" target="$2" stuck
  if [[ ! -e "$target" && ! -L "$target" ]]; then
    return 0
  fi
  need_writable "$label" "$(dirname "$target")"
  if [[ -L "$target" || ! -d "$target" ]]; then
    return 0
  fi
  stuck="$(find "$target" -type d -exec sh -c \
    'for d in "$@"; do [ -w "$d" ] || printf "%s\n" "$d"; done' sh {} +)" \
    || die "Cannot read all of $target. Fix its permissions, then run this again."
  if [[ -n "$stuck" ]]; then
    die "Cannot write to $(printf '%s\n' "$stuck" | head -n 1), which is needed for $label.
Fix its permissions, then run this again."
  fi
}

# --- Gateway URL and key file ----------------------------------------------

GATEWAY_PROMPT="Gateway URL (your organization gives you this): "
NO_GATEWAY="No gateway URL. Run this again with --gateway URL, or set base_url in ~/.config/enmaas/config.toml."

trim() {
  local text="$1"
  text="${text#"${text%%[![:space:]]*}"}"
  text="${text%"${text##*[![:space:]]}"}"
  printf '%s\n' "$text"
}

# Print $2 as a gateway URL with a lower-case scheme and no trailing slashes.
# Refuse anything that is not an http or https URL with a host name, and no
# query or fragment. $1 names the value in the message.
clean_gateway() {
  edit_config config-check-url "$1" check "$(trim "$2")"
}

# Ask for the gateway URL on the terminal and print the answer. Return 1 if
# the terminal cannot be opened or read.
ask_gateway() {
  local answer=""
  { exec 3<>/dev/tty; } 2>/dev/null || return 1
  printf '%s' "$GATEWAY_PROMPT" >&3
  IFS= read -r answer <&3 || [[ -n "$answer" ]] || return 1
  exec 3>&-
  printf '%s\n' "$answer"
}

# Print $1 as an absolute path, with a leading ~ expanded.
# shellcheck disable=SC2088 # matches a literal ~ the shell did not expand
absolute_path() {
  local file="$1"
  case "$file" in
    "~") file="$HOME" ;;
    "~/"*) file="$HOME/${file#"~/"}" ;;
  esac
  [[ "$file" == /* ]] || file="$PWD/$file"
  printf '%s\n' "$file"
}

# Print $1 with $HOME shortened to ~, for messages.
# shellcheck disable=SC2088 # the ~ is printed as is
shown_path() {
  case "$1" in
    "$HOME"/*) printf '~/%s\n' "${1#"$HOME"/}" ;;
    *) printf '%s\n' "$1" ;;
  esac
}

need_config_python() {
  command -v python3 >/dev/null 2>&1 \
    || die "python3 is not on PATH. It is needed to read and edit $CONFIG_FILE.
Install Python 3.11 or newer, or set base_url in that file by hand."
}

# --- How the command gets installed -------------------------------------------
#
# uv and pipx each keep a tool in its own environment, so either one is used
# when it is here. A machine with neither still has Python, so the installer
# makes the environment itself with the venv module. A copy that was installed
# that way stays that way on a later run, so there is never a second copy.

# True when this Python can make an environment with pip in it. Debian and
# Ubuntu leave that part of Python out until python3-venv is installed.
can_make_venv() {
  python3 -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1
}

# True when the link is ours: a link into the environment this script makes.
link_is_ours() {
  [[ -L "$BIN_LINK" && "$(readlink "$BIN_LINK")" == "$VENV_DIR/bin/enmaas" ]]
}

# Set CLI_METHOD to uv, pipx, venv or none.
choose_cli_method() {
  if [[ -x "$VENV_DIR/bin/python" ]]; then
    CLI_METHOD=venv
  elif command -v uv >/dev/null 2>&1; then
    CLI_METHOD=uv
  elif command -v pipx >/dev/null 2>&1; then
    CLI_METHOD=pipx
  elif command -v python3 >/dev/null 2>&1 && can_make_venv; then
    CLI_METHOD=venv
  else
    CLI_METHOD=none
  fi
}

# Say how to get something that can install the command, for this machine.
no_installer_help() {
  local version
  version="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
  say "Nothing here can install the enmaas command: there is no uv and no pipx,"
  if [[ -z "$version" ]]; then
    say "and python3 is not on PATH."
  elif ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
    say "and python3 is Python $version. enmaas needs Python 3.11 or newer."
  else
    say "and this Python $version cannot make an environment (it has no venv or no ensurepip)."
  fi
  say ""
  say "Do one of these, then run this again:"
  say ""
  say "  Install uv. It needs no Python packages and brings its own Python:"
  say "    curl -LsSf https://astral.sh/uv/install.sh | sh"
  say "  then open a new shell, or run:  export PATH=\"\$HOME/.local/bin:\$PATH\""
  say ""
  if command -v apt-get >/dev/null 2>&1; then
    say "  Or add the missing part of Python:  sudo apt install python3-venv"
    say "  Or install pipx:                    sudo apt install pipx"
  elif command -v dnf >/dev/null 2>&1; then
    say "  Or install pipx:  sudo dnf install pipx"
  elif command -v brew >/dev/null 2>&1; then
    say "  Or install pipx:  brew install pipx"
  else
    say "  Or install pipx with your package manager."
  fi
}

# Stop before anything changes when the command cannot be installed, or when
# the place its link goes holds something this script did not put there.
check_cli_method() {
  choose_cli_method
  if [[ "$CLI_METHOD" == none ]]; then
    no_installer_help >&2
    exit 1
  fi
  if [[ "$CLI_METHOD" == venv ]] && [[ -e "$BIN_LINK" || -L "$BIN_LINK" ]] && ! link_is_ours; then
    die "$BIN_LINK exists and this installer did not create it.
Remove it, or install uv or pipx, then run this again."
  fi
}

# Install the CLI into its own environment and link its command into BIN_DIR.
install_cli_venv() {
  if [[ $DRY_RUN -eq 1 ]]; then
    say "  would make a Python environment at $VENV_DIR and install enmaas into it,"
    say "  then link $BIN_LINK to its command"
    return 0
  fi
  if [[ -x "$VENV_DIR/bin/python" ]]; then
    say "  reinstalling into the command's own environment at $VENV_DIR"
  else
    say "  no uv or pipx here, so the command gets its own environment at $VENV_DIR"
  fi
  mkdir -p "$GUARD_PARENT" "$BIN_DIR" || die "Cannot create $GUARD_PARENT or $BIN_DIR."
  python3 -m venv --clear "$VENV_DIR" || die "Could not make a Python environment at $VENV_DIR."
  "$VENV_DIR/bin/python" -m pip install --quiet --disable-pip-version-check "$HERE" \
    || die "Could not install enmaas into $VENV_DIR. The error is above.
It needs network access to download its packages. Fix the problem, then run this again."
  ln -sfn "$VENV_DIR/bin/enmaas" "$BIN_LINK" || die "Could not link $BIN_LINK."
}

# Say so when the installed command will not be found by name.
report_path() {
  [[ $DRY_RUN -eq 0 ]] || return 0
  if ! command -v enmaas >/dev/null 2>&1; then
    say ""
    say "The enmaas command is installed, but your shell will not find it yet:"
    say "$BIN_DIR is not on your PATH."
    say "Add this line to ~/.bashrc or ~/.zshrc, then open a new shell:"
    say "  export PATH=\"\$HOME/.local/bin:\$PATH\""
  fi
}

# --- Pi ----------------------------------------------------------------------

# True when the extension file is one this installer wrote.
pi_extension_is_ours() {
  [[ -f "$PI_EXTENSION" && ! -L "$PI_EXTENSION" ]] || return 1
  [[ "$(head -n 1 "$PI_EXTENSION" 2>/dev/null)" == "$PI_MARK"* ]]
}

# Stop when a file at the extension's path is not ours to replace or remove.
check_pi_extension() {
  [[ -d "$PI_DIR" ]] || return 0
  if [[ -e "$PI_EXTENSION" || -L "$PI_EXTENSION" ]] && ! pi_extension_is_ours; then
    die "$PI_EXTENSION exists and this installer did not write it.
Move it away or rename it, then run this again."
  fi
}

install_pi_extension() {
  local parent
  parent="$(dirname "$PI_EXTENSION")"
  if [[ $DRY_RUN -eq 1 ]]; then
    say "  $PI_EXTENSION: would install the enmaas guard extension"
    return 0
  fi
  mkdir -p "$parent" || die "Cannot create $parent."
  # Copied beside the target, then moved over it, so pi never loads half a file.
  cp "$PI_EXTENSION_SRC" "$PI_EXTENSION.new.$$" \
    && mv -f "$PI_EXTENSION.new.$$" "$PI_EXTENSION" \
    || { rm -f "$PI_EXTENSION.new.$$"; die "Could not write $PI_EXTENSION."; }
  say "  $PI_EXTENSION: installed the enmaas guard extension"
}

remove_pi_extension() {
  [[ -d "$PI_DIR" ]] || return 0
  if ! pi_extension_is_ours; then
    say "  $PI_EXTENSION: not present, nothing to remove"
    return 0
  fi
  if [[ $DRY_RUN -eq 1 ]]; then
    say "  $PI_EXTENSION: would remove the enmaas guard extension"
    return 0
  fi
  rm -f "$PI_EXTENSION" || die "Could not remove $PI_EXTENSION."
  say "  $PI_EXTENSION: removed the enmaas guard extension"
}

# Read base_url and key_file from config.toml into CONFIG_URL and
# CONFIG_KEY_FILE. A file that cannot be read stops the run when the CLI or a
# config option is part of it. Otherwise it only means no key_file is known.
read_config() {
  CONFIG_URL=""
  CONFIG_KEY_FILE=""
  [[ -e "$CONFIG_FILE" || -L "$CONFIG_FILE" ]] || return 0
  if [[ $DO_CLI -eq 1 || $GATEWAY_GIVEN -eq 1 || $KEY_FILE_GIVEN -eq 1 ]]; then
    need_config_python
    CONFIG_URL="$(edit_config config-get "$CONFIG_FILE" check base_url)" || exit 1
    CONFIG_KEY_FILE="$(edit_config config-get "$CONFIG_FILE" check key_file)" || exit 1
  elif command -v python3 >/dev/null 2>&1; then
    CONFIG_KEY_FILE="$(edit_config config-get "$CONFIG_FILE" check key_file 2>/dev/null)" \
      || CONFIG_KEY_FILE=""
  fi
}

# Print how to create the key file $1.
key_file_steps() {
  local file="$1" dir
  if [[ "$file" == "$DEFAULT_KEY" ]]; then
    say "  mkdir -p -m 700 ~/.secrets && [ -f ~/.secrets/enmaas ] || install -m 600 /dev/null ~/.secrets/enmaas"
  else
    dir="$(dirname "$file")"
    say "  mkdir -p -m 700 $(printf '%q' "$dir") && [ -f $(printf '%q' "$file") ] || install -m 600 /dev/null $(printf '%q' "$file")"
  fi
  say "  # paste the key into that file as a single line, no quotes"
}

# Report on the key file $1: whether it exists, holds one line and is private.
report_key_file() {
  local file="$1" shown lines perms
  shown="$(shown_path "$file")"
  if [[ ! -e "$file" ]]; then
    say "No key file at $shown."
    say "Your organization gives you the gateway URL and an API key."
    say "To create the key file:"
    key_file_steps "$file"
    return 0
  fi
  if [[ ! -f "$file" ]]; then
    say "Warning: $shown is not a regular file, so the CLI cannot read a key from it."
    return 0
  fi
  if [[ ! -r "$file" ]]; then
    say "Warning: cannot read $shown. Fix its permissions so you can read it."
    return 0
  fi
  lines="$(grep -c '[^[:space:]]' "$file" || true)"
  if [[ "$lines" == 0 ]]; then
    say "The key file $shown is empty."
    say "Your organization gives you the gateway URL and an API key."
    say "Paste the key into that file as a single line, no quotes."
  elif [[ "$lines" != 1 ]]; then
    say "Warning: $shown holds $lines lines. It must hold only the key, on a single line."
  else
    say "A key is already present at $shown."
  fi
  perms="$(stat -L -c %a "$file" 2>/dev/null || stat -L -f %Lp "$file" 2>/dev/null || true)"
  if [[ "$perms" =~ ^[0-7]+$ ]] && (( 8#$perms & 8#177 )); then
    say "Warning: $shown is mode $perms, which is wider than 600. Run:"
    say "  chmod 600 $(printf '%q' "$file")"
  fi
}

# --- Uninstall ---------------------------------------------------------------

remove_dir() {
  local label="$1" dir="$2"
  if [[ -d "$dir" ]]; then
    if [[ $DRY_RUN -eq 1 ]]; then
      say "  $label: would remove $dir"
    else
      rm -rf "$dir"
      say "  $label: removed $dir"
    fi
  else
    say "  $label: nothing at $dir"
  fi
}

lists_enmaas() { grep -Eq '^enmaas-cli( |$)' <<<"$1"; }

# Remove the CLI through one tool: $1 is the tool name, the rest is its
# list command. A tool that cannot list its installs is reported, never taken
# to mean the CLI is absent. A listed CLI that fails to uninstall returns 1.
# CLI_CONFIRMED is set once a tool shows the CLI removed or absent.
remove_cli_with() {
  local tool="$1" out
  shift
  if [[ $DRY_RUN -eq 1 ]]; then
    say "  would run: $tool uninstall enmaas-cli, if $tool lists it"
    return 0
  fi
  if ! out="$("$@" 2>&1)"; then
    say "  $tool: could not check for enmaas-cli, because '$*' failed:"
    indent "$out"
    CLI_UNCHECKED="${CLI_UNCHECKED:+$CLI_UNCHECKED and }$tool"
    return 0
  fi
  if ! lists_enmaas "$out"; then
    say "  $tool: enmaas-cli not installed"
    CLI_CONFIRMED=1
    return 0
  fi
  if [[ "$tool" == uv ]]; then
    out="$(uv tool uninstall enmaas-cli 2>&1)" || {
      say "  uv: could not remove enmaas-cli:"
      indent "$out"
      return 1
    }
  else
    out="$(pipx uninstall enmaas-cli 2>&1)" || {
      say "  pipx: could not remove enmaas-cli:"
      indent "$out"
      return 1
    }
  fi
  say "  $tool: removed enmaas-cli"
  CLI_REMOVED=1
  CLI_CONFIRMED=1
}

# Remove the copy this installer made in its own environment, and its link.
remove_cli_venv() {
  [[ -d "$VENV_DIR" ]] || link_is_ours || return 0
  if [[ $DRY_RUN -eq 1 ]]; then
    say "  would remove $VENV_DIR and the link $BIN_LINK"
    return 0
  fi
  if link_is_ours; then
    rm -f "$BIN_LINK" || die "Could not remove $BIN_LINK."
  fi
  rm -rf "$VENV_DIR" || die "Could not remove $VENV_DIR."
  say "  removed the environment at $VENV_DIR and its link"
  CLI_REMOVED=1
  CLI_CONFIRMED=1
}

remove_cli() {
  local failed=0
  CLI_REMOVED=0
  CLI_CONFIRMED=0
  CLI_UNCHECKED=""
  remove_cli_venv
  if command -v uv >/dev/null 2>&1; then
    remove_cli_with uv uv tool list || failed=1
  fi
  if command -v pipx >/dev/null 2>&1; then
    remove_cli_with pipx pipx list --short || failed=1
  fi
  if [[ $failed -eq 1 ]]; then
    die "enmaas-cli could not be removed. Fix the problem shown above, then run this again."
  fi
  if [[ $DRY_RUN -eq 0 && -n "$CLI_UNCHECKED" ]]; then
    if [[ $CLI_CONFIRMED -eq 0 ]]; then
      die "Could not confirm that enmaas-cli is removed, because $CLI_UNCHECKED could not list its installs.
Fix the problem shown above, then run this again."
    fi
    say "  note: $CLI_UNCHECKED could not be checked, so enmaas-cli may still be installed through it."
  fi
  if [[ $DRY_RUN -eq 0 && $CLI_REMOVED -eq 0 && -z "$CLI_UNCHECKED" ]]; then
    say "  no enmaas-cli install found through uv, pipx or this installer's own environment"
  fi
}

if [[ $UNINSTALL -eq 1 ]]; then
  if [[ $DO_HOOK -eq 1 ]]; then
    command -v python3 >/dev/null 2>&1 || die "python3 is needed to edit host settings."
    check_host_files remove "" ""
    need_removable "removing the guard copy" "$GUARD_DIR"
  fi
  if [[ $DO_SKILL -eq 1 ]]; then
    need_removable "removing the Claude Code skill" "$CLAUDE_DIR/skills/enmaas"
    need_removable "removing the Codex skill" "$CODEX_DIR/skills/enmaas"
    need_removable "removing the pi skill" "$PI_DIR/skills/enmaas"
  fi
  if [[ $DO_HOOK -eq 1 ]]; then
    say "Removing the output guard"
    if [[ -d "$CLAUDE_DIR" ]]; then
      edit_config claude-remove "$CLAUDE_DIR/settings.json" "$DRY_RUN" "" ""
    fi
    if [[ -d "$CODEX_DIR" ]]; then
      edit_config codex-remove "$CODEX_DIR/config.toml" "$DRY_RUN" "" ""
    fi
    remove_pi_extension
    remove_dir "guard copy" "$GUARD_DIR"
    if [[ $DRY_RUN -eq 0 && -d "$GUARD_PARENT" ]]; then
      rmdir "$GUARD_PARENT" 2>/dev/null || true
    fi
  fi
  if [[ $DO_SKILL -eq 1 ]]; then
    say "Removing the agent skill"
    remove_dir "Claude Code" "$CLAUDE_DIR/skills/enmaas"
    remove_dir "Codex" "$CODEX_DIR/skills/enmaas"
    remove_dir "pi" "$PI_DIR/skills/enmaas"
  fi
  if [[ $DO_CLI -eq 1 ]]; then
    say "Removing the enmaas CLI"
    remove_cli
    if [[ $DRY_RUN -eq 0 && -d "$GUARD_PARENT" ]]; then
      rmdir "$GUARD_PARENT" 2>/dev/null || true
    fi
  fi
  say ""
  say "Your key at ~/.secrets/enmaas, if any, is left in place."
  say "Your settings in ~/.config/enmaas/config.toml are left in place."
  exit 0
fi

# --- Preflight ---------------------------------------------------------------

# First, because nothing else is worth doing when the command cannot be
# installed, and a new user should learn that before being asked anything.
CLI_METHOD=""
if [[ $DO_CLI -eq 1 ]]; then
  check_cli_method
fi

if [[ $DO_HOOK -eq 1 ]]; then
  require_python
  for relative in "${GUARD_FILES[@]}"; do
    [[ -f "$HERE/$relative" ]] || die "missing $HERE/$relative"
  done
  MATCHER="$(hook_matcher)"
  check_host_files add "$MATCHER" "$GUARD_SCRIPT"
  if [[ -d "$PI_DIR" ]]; then
    [[ -f "$PI_EXTENSION_SRC" ]] || die "missing $PI_EXTENSION_SRC"
    check_pi_extension
    need_writable "the pi guard extension" "$PI_DIR/extensions"
  fi
fi
if [[ $DO_SKILL -eq 1 ]]; then
  for root in "$CLAUDE_DIR" "$CODEX_DIR" "$PI_DIR"; do
    if [[ -d "$root" ]]; then
      need_writable "the skill" "$root/skills"
      need_removable "the skill" "$root/skills/enmaas"
    fi
  done
fi
if [[ $DO_HOOK -eq 1 ]]; then
  need_writable "the guard copy" "$GUARD_PARENT"
  need_removable "the guard copy" "$GUARD_DIR"
fi

# The gateway URL comes from --gateway, $ENMAAS_BASE_URL, base_url in
# config.toml, or a prompt, in that order. Only an install that includes the
# CLI needs one; an explicit --gateway is saved whatever else is installed.
# A URL the installer keeps is checked like one it writes. A base_url that is
# blank counts as missing.
read_config
ENV_GATEWAY="$(trim "${ENMAAS_BASE_URL:-}")"
CONFIG_URL="$(trim "$CONFIG_URL")"
CONFIG_SHOWN="$(shown_path "$CONFIG_FILE")"
GATEWAY_NOTE=""
WRITE_GATEWAY=0
ASK_GATEWAY=0
if [[ $GATEWAY_GIVEN -eq 1 || $DO_CLI -eq 1 ]]; then
  command -v python3 >/dev/null 2>&1 \
    || die "python3 is not on PATH. It is needed to check the gateway URL.
Install Python 3.11 or newer."
fi
if [[ $GATEWAY_GIVEN -eq 1 ]]; then
  GATEWAY="$(clean_gateway "Gateway URL" "$GATEWAY")" || exit 1
  WRITE_GATEWAY=1
elif [[ $DO_CLI -eq 1 ]]; then
  if [[ -n "$ENV_GATEWAY" ]]; then
    clean_gateway "\$ENMAAS_BASE_URL" "$ENV_GATEWAY" >/dev/null \
      || die "Fix or unset \$ENMAAS_BASE_URL, then run this again."
    GATEWAY_NOTE="  gateway URL: \$ENMAAS_BASE_URL is set, so the CLI will use $ENV_GATEWAY. Nothing is written to config.toml."
  elif [[ -n "$CONFIG_URL" ]]; then
    if clean_gateway "base_url in $CONFIG_SHOWN" "$CONFIG_URL" >/dev/null; then
      GATEWAY_NOTE="  gateway URL: the CLI will use base_url from $CONFIG_SHOWN: $CONFIG_URL"
    elif [[ $DRY_RUN -eq 0 && ! -t 0 ]]; then
      die "Run this again with --gateway URL, or fix base_url in $CONFIG_SHOWN."
    else
      if [[ $DRY_RUN -eq 0 ]]; then
        say "Warning: the base_url in $CONFIG_SHOWN cannot be used. Enter a gateway URL to replace it."
      fi
      ASK_GATEWAY=1
    fi
  else
    ASK_GATEWAY=1
  fi
fi
if [[ $ASK_GATEWAY -eq 1 ]]; then
  if [[ $DRY_RUN -eq 1 ]]; then
    if [[ -n "$CONFIG_URL" ]]; then
      GATEWAY_NOTE="  gateway URL: the base_url in $CONFIG_SHOWN cannot be used."
    else
      GATEWAY_NOTE="  gateway URL: none is set."
    fi
    GATEWAY_NOTE="$GATEWAY_NOTE A real run would ask \"$GATEWAY_PROMPT\"
  and write the answer as base_url in $CONFIG_SHOWN."
  elif [[ -t 0 ]]; then
    answer="$(ask_gateway)" || die "$NO_GATEWAY"
    [[ -n "$(trim "$answer")" ]] || die "$NO_GATEWAY"
    GATEWAY="$(clean_gateway "Gateway URL" "$answer")" || exit 1
    WRITE_GATEWAY=1
  else
    die "$NO_GATEWAY"
  fi
fi
if [[ $WRITE_GATEWAY -eq 1 ]]; then
  need_config_python
  edit_config config-set-gateway "$CONFIG_FILE" check "$GATEWAY"
fi

# The key file the CLI will read, and whether config.toml must name it.
WRITE_KEY_FILE=0
if [[ $KEY_FILE_GIVEN -eq 1 ]]; then
  KEY_FILE="$(absolute_path "$KEY_FILE")"
  if [[ -e "$KEY_FILE" && ! -f "$KEY_FILE" ]]; then
    die "$KEY_FILE is not a regular file. Pass the path of the file that holds the key."
  fi
  if [[ "$KEY_FILE" != "$DEFAULT_KEY" || -n "$CONFIG_KEY_FILE" ]]; then
    WRITE_KEY_FILE=1
    need_config_python
    edit_config config-set-key-file "$CONFIG_FILE" check "$KEY_FILE"
  fi
elif [[ -n "$CONFIG_KEY_FILE" ]]; then
  KEY_FILE="$(absolute_path "$CONFIG_KEY_FILE")"
else
  KEY_FILE="$DEFAULT_KEY"
fi

if [[ $DO_HOOK -eq 1 && $DRY_RUN -eq 0 ]]; then
  mkdir -p "$GUARD_PARENT" || die "Cannot create $GUARD_PARENT."
fi

# --- CLI ---------------------------------------------------------------------

if [[ $DO_CLI -eq 1 ]]; then
  say "Installing the enmaas CLI"
  case "$CLI_METHOD" in
    uv)   run uv tool install --force "$HERE" ;;
    pipx) run pipx install --force "$HERE" ;;
    venv) install_cli_venv ;;
  esac
  say "  done"
fi

# --- Settings ----------------------------------------------------------------

if [[ $WRITE_GATEWAY -eq 1 || $WRITE_KEY_FILE -eq 1 || -n "$GATEWAY_NOTE" ]]; then
  say "Configuring the enmaas CLI"
  if [[ -n "$GATEWAY_NOTE" ]]; then
    say "$GATEWAY_NOTE"
  fi
  if [[ $WRITE_GATEWAY -eq 1 ]]; then
    say "  gateway URL: $GATEWAY"
    edit_config config-set-gateway "$CONFIG_FILE" "$DRY_RUN" "$GATEWAY"
    if [[ -n "$ENV_GATEWAY" && "$ENV_GATEWAY" != "$GATEWAY" ]]; then
      say "  note: \$ENMAAS_BASE_URL is set. The CLI uses it before config.toml."
    fi
  fi
  if [[ $WRITE_KEY_FILE -eq 1 ]]; then
    say "  key file: $KEY_FILE"
    edit_config config-set-key-file "$CONFIG_FILE" "$DRY_RUN" "$KEY_FILE"
  fi
fi

# --- Skill -------------------------------------------------------------------

# Put the copy staged in STAGE in place at $1. The old copy, if any, moves into
# ASIDE first and is deleted only once the new copy is in place. $2 is
# TARGET_NOTE for the message shown if the old copy cannot be put back.
swap_in() {
  local target="$1" aside
  TARGET="$target"
  TARGET_NOTE="$2"
  if [[ -e "$target" || -L "$target" ]]; then
    ASIDE="$(mktemp -d "$(dirname "$target")/.$(basename "$target")-old.XXXXXX")"
    mv "$target" "$ASIDE/$(basename "$target")"
  fi
  mv "$STAGE" "$target"
  STAGE=""
  aside="$ASIDE"
  ASIDE=""
  if [[ -n "$aside" ]]; then
    rm -rf "$aside"
  fi
}

# Copy the skill beside the old one, then swap the two, so a copy that fails
# part way never replaces a working skill.
install_skill() {
  local agent="$1" root="$2"
  local parent="$root/skills"
  local dest="$parent/enmaas"

  if [[ ! -d "$root" ]]; then
    say "  $agent: not installed here, skipping"
    return
  fi

  if [[ -e "$dest" ]] && ! diff -rq "$SKILL_SRC" "$dest" >/dev/null 2>&1; then
    say "  $agent: replacing an existing and different skill at $dest"
  fi

  if [[ $DRY_RUN -eq 1 ]]; then
    say "  would copy the skill into a new directory under $parent,"
    say "  then swap it in at $dest"
    return
  fi
  mkdir -p "$parent"
  STAGE="$(mktemp -d "$parent/.enmaas-new.XXXXXX")"
  chmod "$(umask -S)" "$STAGE"
  cp -R "$SKILL_SRC/." "$STAGE/" \
    || die "Could not copy the skill into $parent. The installed skill at $dest, if any, is unchanged."
  swap_in "$dest" ""
  say "  $agent: $dest"
}

if [[ $DO_SKILL -eq 1 ]]; then
  say "Installing the agent skill"
  [[ -f "$SKILL_SRC/SKILL.md" ]] || die "missing $SKILL_SRC/SKILL.md"
  install_skill "Claude Code" "$CLAUDE_DIR"
  install_skill "Codex" "$CODEX_DIR"
  if [[ -d "$PI_DIR" && ( -e "$AGENTS_SKILL/SKILL.md" ) ]]; then
    say "  pi: a skill is already at $AGENTS_SKILL, where pi reads skills too."
    say "      It is left as it is and no second copy is made. Keep it up to date"
    say "      yourself, or remove it and run this again."
  else
    install_skill "pi" "$PI_DIR"
  fi
fi

# --- Output guard ------------------------------------------------------------

check_guard() {
  local script="$1" out
  out="$(printf '{"tool_name":"Read","cwd":"/","tool_input":{"file_path":"/dev/null"}}' \
    | python3 -I -S -B "$script")" \
    || die "The new guard copy failed to run. The installed copy, if any, is unchanged."
  [[ -z "$out" ]] \
    || die "The new guard copy denied an ordinary read: $out
The installed copy, if any, is unchanged."
}

# Build the new copy beside the old one, check it, then swap the two, so a
# copy that fails its check never replaces a working one.
install_guard() {
  if [[ $DRY_RUN -eq 1 ]]; then
    say "  would copy the guard into a new directory under $GUARD_PARENT,"
    say "  check it, then swap it in at $GUARD_DIR"
    return
  fi
  STAGE="$(mktemp -d "$GUARD_PARENT/.guard-new.XXXXXX")"
  chmod "$(umask -S)" "$STAGE"
  for relative in "${GUARD_FILES[@]}"; do
    mkdir -p "$(dirname "$STAGE/$relative")"
    cp "$HERE/$relative" "$STAGE/$relative"
  done
  check_guard "$STAGE/hooks/pre-tool-use.py"
  swap_in "$GUARD_DIR" " The hosts run the guard from $GUARD_SCRIPT, so it cannot run until then."
}

if [[ $DO_HOOK -eq 1 ]]; then
  say "Installing the output guard"
  install_guard
  say "  guard copy: $GUARD_DIR"

  if [[ -d "$CLAUDE_DIR" ]]; then
    say "  Claude Code:"
    edit_config claude-add "$CLAUDE_DIR/settings.json" "$DRY_RUN" "$MATCHER" "$GUARD_SCRIPT"
    say "  Next: restart Claude Code. The guard is listed under PreToolUse in /hooks."
  else
    say "  Claude Code: not installed here, skipping"
  fi

  if [[ -d "$CODEX_DIR" ]]; then
    say "  Codex:"
    edit_config codex-add "$CODEX_DIR/config.toml" "$DRY_RUN" "$MATCHER" "$GUARD_SCRIPT"
    say "  Next: start Codex. It asks you to review and trust the new hook; approve it."
  else
    say "  Codex: not installed here, skipping"
  fi

  if [[ -d "$PI_DIR" ]]; then
    say "  pi:"
    install_pi_extension
    say "  Next: run /reload in pi, or start a new session."
  else
    say "  pi: not installed here, skipping"
  fi
else
  say "Skipping the output guard (--no-hook or --cli-only)"
fi

# --- Credentials -------------------------------------------------------------

say ""
if [[ -n "${ENMAAS_KEY:-}" ]]; then
  say "\$ENMAAS_KEY is set. The CLI uses it before any key file."
fi
report_key_file "$KEY_FILE"
if [[ $DO_CLI -eq 1 ]]; then
  report_path
fi
say ""
say "Check it works:  enmaas doctor"
