# Changelog

All notable changes to enmaas. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.9.0] - 2026-12-04

Role routing, a setup check, support for pi, and fixes for the problems a new
user met on a machine or a gateway other than the author's.

Role routing is new. It runs only when you pass `--role`: without it, `ask` and
`map` behave as they did in 0.8.0. One role ships, with one model. Read
[Known limits](#known-limits) for what has and has not been measured.

### Added

- A routing table. A role names a kind of work and lists the models for it,
  cheapest first. One role ships with the package: `review-code`, with one
  model. A `[routes.NAME]` table in the config replaces a shipped role or adds
  one. The new `enmaas routes` command prints the table in effect, as text or
  with `--json`. It sends no request and needs no key.
- `ask --role NAME`. The role's models are tried in order, inside the one
  command, until an answer passes its checks. The next model is tried after a
  failed check, an empty or cut-short answer, a reply with no usable answer, or
  a request the gateway failed after its retries. The command stops at once
  when the gateway refuses the key. A model that is not known to be free is
  skipped unless `--allow-paid` is passed. The rolling budget is checked again
  before each model after the first. The receipt and the `--json` object name
  the role and every model tried. `--role` cannot be combined with `-m`.
- `map --role NAME`. An item that fails is sent again inside the same run:
  alone to the same model when the run batches, then alone to each later model
  of the role. The circuit breaker counts each of those passes on its own, and
  a trip on a pass that is not the last sends the remaining items to the next
  pass instead of stopping the run. An item is counted once, by its last
  result. Each item row in `results.jsonl` names its `model` and `rung`. The
  usage ledger gets one row per model that was sent a request. `--resume`
  starts a failed item again at the first model.
- An outcomes log, `routing.jsonl`, beside the usage ledger. Each model a role
  sends a request to adds one row: the role, the model, its place in the
  ladder, and how it ended. A `map` row also holds the counts of the items the
  model was sent. The usage ledger keeps its format, with one row per model.
- Support for pi. The installer copies the skill into `~/.pi/agent/skills/` and
  installs the output guard as an extension at
  `~/.pi/agent/extensions/enmaas-guard.ts`, which runs the same guard script as
  the Claude Code and Codex hooks and blocks a call the guard denies or cannot
  check. `--uninstall` removes both. An extension file the installer did not
  write is never replaced. `enmaas doctor` reports on pi with the other
  assistants. `PI_CODING_AGENT_DIR` is honoured.
- `enmaas doctor` checks a setup end to end and says what to fix: the config
  file, the gateway URL, the key, whether the gateway accepts the key and has
  the default model and each role's models, the state directory, and whether
  each assistant has the skill and the guard. It changes nothing and makes no
  model call. It exits 1 when a check failed. `--json` prints the report as
  one object. The installer's last line now points at it.
- `enmaas routes` shows what the outcomes log holds for each role: per model,
  how many answers it was asked for, how many passed their checks, and the
  failed ones by the name of the failure. `--since DAYS` counts only the last N
  days. The numbers describe checks and not correctness, and enmaas never
  changes the routing table from them.
- Two answer checks on `ask` and `map`. `--max-answer-chars N` fails an answer
  of more than N characters. `--require-text TEXT` fails an answer that does not
  contain TEXT, matched literally, and can be repeated. A failed check is
  handled as a failed `--schema` check is: `ask` exits 1 and `map` marks the
  item failed. The usage ledger can record `AnswerTooLongError` and
  `MissingTextError` as the `error_kind` of an `ask`, and under `--role` also
  `TruncatedAnswerError` and `EmptyAnswerError`.

### Fixed

- On a gateway other than EnMaaS, a first call that fails now says what to
  change. A 404, a refused key and a gateway that does not answer each add a
  `hint` line to the receipt and a `hint` field to the `--json` object. Before,
  the first `enmaas ask` on another gateway failed with the gateway's raw 404,
  because the built-in default model is an EnMaaS model, and nothing said so.
  `enmaas models` names the gateway when it cannot be reached, and says to
  check `base_url` when the gateway has no `/v1/models`.
- A new config key, `default_dialect`, sets the dialect for a model whose name
  does not start with a prefix enmaas knows. Before, every call with such a
  model needed `--dialect`. The error for an unknown name now gives that fix,
  and is short enough that the 200 character cut does not take it.
- The output guard no longer denies `rg --version`, `rg --help`,
  `grep --version` or `grep --help`. Before, it read each as a search of the
  current directory and denied it when a protected answer was there.
- An assistant with the output guard can search a checkout of this repository
  again. A test fixture was committed with its protection records under the
  name the CLI writes, so the guard denied every recursive search of the
  checkout. The records are now committed under another name.
- `enmaas` with no command prints the whole help, with first steps, and still
  exits 1. Before, it printed one line of usage. Every flag of every command
  now has help text.
- The installer no longer needs `uv` or `pipx`. On a machine with neither, it
  makes the command its own Python environment at
  `~/.local/share/enmaas/venv` and links `~/.local/bin/enmaas` to it, and
  `--uninstall` removes both. Before, the installer stopped, and the fix the
  install guide gave, `python3 -m pip install --user uv`, failed on a stock
  Ubuntu 24.04 and Fedora 43, which ship no `pip`. A new user could not get
  past the first step.
- The installer checks that it can install the command before it does anything
  else. Before, it checked after it had made its data directory, and a run that
  stopped there had not saved the `--gateway` URL, so the next run without the
  flag stopped again for a different reason. When nothing can install the
  command, the message now says why and lists what to install for this
  machine, and nothing has been changed.
- The installer says so when the command it installed is not on `PATH`, and
  gives the line to add. Before, the first sign was `enmaas: command not
  found`.

### Changed

- A config file with a malformed `[routes]` table is now an error for every
  command that reads the config, as a malformed `[budget]` table is. Before,
  `routes` was an unknown key and was ignored with a warning, so a config that
  already holds a top-level `routes` key must have it removed or corrected.

### Known limits

Every limit listed under [0.8.0](#080---2026-11-18) is still open, the limits
of the output guard among them. These are new in 0.9.0.

- No role with more than one model has been measured. The one role that
  ships, `review-code`, has one model, chosen on two code review fixtures. On
  one synthetic extraction task all three free EnMaaS models passed every
  check and were correct, so a second model was never needed there. Whether a
  ladder pays for itself on harder work is not known yet.
- A check shows that an answer has the right shape. It does not show that the
  answer is correct. In testing, one model gave a schema-valid wrong answer on
  one run and the right one on another. Moving to the next model does nothing
  for an answer like that. For work where a wrong answer looks like a right
  one, use a role with one model that has been measured on that work.
- The pass rates `enmaas routes` shows are rates of passing checks. They are
  not accuracy.
- A `map` run with a role that is killed before it writes its ledger rows is
  settled by the next command, and its whole spend is then recorded under the
  role's first model. The total and the budget are right. The split between
  models is not.
- With a role, `enmaas usage` counts a `map` run as one call per model that
  was sent a request, and an `ask` as one call per model tried.
- The built-in default model, the shipped role, the free models and the
  reasoning default are those of one gateway, EnMaaS. On another gateway they
  have to be set in the config file. `enmaas doctor` and the hint on a failed
  call say how, and the reference has a section on it.
- The changes in this release were run on Linux only. The installer's new
  path without `uv` or `pipx`, and the pi extension, have not been run on
  macOS.
- The pi extension is not run in CI. It was run by hand in pi. A change in
  pi's extension API would not be caught by this repository's checks.
- `enmaas doctor` cannot see a skill or a guard that a plugin supplies, so it
  reports an assistant set up that way with a warning.

## [0.8.0] - 2026-11-18

### Security

- The output guard now runs as `python3 -I -S`, in Python's isolated mode.
  Before, when the environment a host passed to the guard set `PYTHONPATH` to
  a directory that holds files from a repository, such as `.`, a `json.py` in
  that directory ran as your user on every guarded tool call, and the guard
  made no decision. The plugin registration, the registration `install.sh`
  writes and the installer's own guard check all use the new form. Run
  `./install.sh` again to replace a registration made by an earlier version.
  Codex then asks you to trust the changed hook.
- A gateway on `localhost` or a loopback address is now always reached
  directly. Before, when `HTTP_PROXY`, `HTTPS_PROXY` or `ALL_PROXY` was set,
  in either case, a plain `http://localhost` gateway request went to that
  proxy with the key in its header, so whoever ran the proxy could read the
  key. TLS settings such as `SSL_CERT_FILE` still apply, and any other gateway
  still uses the proxy variables.
- `install.sh --dry-run` no longer prints the whole Claude Code
  `settings.json`, Codex `config.toml` or enmaas `config.toml` it would write.
  Before, a dry run that would change one of those files printed every line of
  it, so tokens in its `env` block or in a provider header showed in the
  output, and in any log it was pasted into. It now prints each file's path and
  what it would add, replace, remove or set. An error about a file that does
  not parse names the place it stops parsing and no longer quotes a key from
  it.
- The output guard now reads Bash `$'...'` and `$"..."` quoting the way Bash
  does. Before, a shell read such as `cat $'answer.md'` or
  `cat $'\141nswer.md'` was checked under a different name than the file Bash
  opened, so an assistant could read a protected answer in full through either
  host. A reader command with a `$'...'` string the guard cannot decode, such as
  one with an unknown escape or a NUL, is now denied.
- The output guard now checks the command that `timeout`, `nice`, `nohup`,
  `stdbuf`, `exec` or `setsid` runs, and the shell text given to `eval` or to
  `sh`, `bash`, `dash`, `zsh` or `ksh` with `-c`. Before, the guard stopped at
  any of these, so `timeout 5 cat answer.md` read a protected answer in full,
  and `enmaas allow-read` or `enmaas ask --stdout` behind one was not blocked.
  Any command behind one of these with an option the guard does not know
  is denied, harmless or not. `timeout` takes one word as its duration,
  whatever that word is.
- The output guard now denies `enmaas allow-read` and `enmaas ask --stdout`
  behind any other command too. Before, `uv run enmaas ask --stdout` and
  `ionice enmaas allow-read PATH` were allowed. The guard now applies the
  check after every word named `enmaas` in a command, and after the package
  name `enmaas-cli`, which `pipx run` accepts in place of the program name.
- The output guard now finds the enmaas subcommand after a `--` and after a
  redirection. Before, `enmaas -- allow-read PATH` and
  `enmaas 2>/dev/null allow-read PATH` were allowed, and so were the same
  forms of `enmaas ask --stdout`.
- The output guard now checks a file that a reader loads as input before it
  allows a search that prints only file names or counts. Before,
  `rg -l -f answer.md other.txt` was allowed, and ripgrep printed the text of
  the protected answer in its error when that text was not a valid pattern.
  The check covers pattern files (`grep` and `rg -f`), ignore and exclude
  files, `sed` and `awk` script files, `jq --rawfile` and `--slurpfile`,
  `diff --from-file` and `--to-file`, `sort --files0-from`, `less` key and tag
  files, and `strings @file`.
- A `--schema` file can no longer make enmaas fetch anything. Before, a
  `$ref` to an `http://` or `file://` address in the schema was retrieved
  while an answer was checked, so a schema from another party could make
  enmaas contact any host, after the paid request was already sent. Now a
  `$ref`, `$dynamicRef` or `$recursiveRef` that does not start with `#` stops
  the command before any request, and validation has nothing it could
  retrieve.
- The usage ledger, the open-run records and each `map` index are now created
  with mode 0600, and the state directory with mode 0700 by every command that
  creates it, including `enmaas record`. Before, under the usual umask 022, the
  ledger and the index were readable by every user on the machine, and so was
  the state directory when `enmaas record` created it. A directory or a file
  that already exists loses its group and other access too; the next entry
  gives the rules. The ledger, like the index, is now opened without
  following a symbolic link and without blocking, and only a regular file is
  read or written. Before, a link at `usage.jsonl` sent the ledger rows to
  the link's target, and a FIFO there hung every `ask`, `map` and `usage` with
  no message. Now a budgeted command refuses and names the file, `enmaas usage`
  warns and exits 0, and an unbudgeted `ask` or `map` keeps its answer. Any
  `ask`, `map` or `enmaas record` that tries to write a row and fails prints
  `warning: usage was not recorded: <reason>` on stderr, budget or not, so a
  ledger that an older version let you make a link no longer stops taking
  rows without a word. The reason names the path when it is not a regular
  file, and is the error class name otherwise. The exit code and `--json`
  output do not change.
- After an upgrade, a state directory and a ledger made by an earlier version
  do not stay readable by other users. Every enmaas command removes group and
  other access from an existing state directory when it starts. That includes
  `models`, `inspect` and `allow-read`, and a command that stops later, for
  example for a missing key. A command line that only prints help or the
  version, or that is refused for its arguments, changes nothing. The
  existing ledger, open-run records and lock file lose their group and other
  access when a command opens them, so `enmaas usage` alone is enough for the
  directory and the ledger. An existing `results.jsonl` loses its group and
  other access the next time `map` runs on its output directory. Only a
  directory or a file you own is changed. Group and other access is removed,
  and the setuid, setgid and sticky bits are removed in the same change. A
  directory or a file with no group or other access is left as it is. Owner
  permissions are never added, so a directory or a file you made read-only
  stays read-only. If you gave a group access to the state directory or the
  ledger on purpose, enmaas removes it again: from the directory on each
  command, and from the ledger each time a command opens it. A file with more
  than one hard link is not changed, because the change would reach its other
  names. A state directory reached through a symbolic link at its last
  component is not changed; run `chmod 700` on the target yourself. A state
  directory you cannot open for reading is not changed either. The `map`
  output directory and your answer files keep their modes. Nothing is
  printed, and a mode that cannot be changed, as on a read-only file system,
  does not stop the command or lose a ledger row.
- A malformed gateway reply, a stop signal or a crash no longer loses the
  spend of the requests a run already made. Before, a reply such as
  `{"choices": [1]}` ended a `map` run with a traceback before its ledger
  event was written, so with a rolling `[budget]` the next run started as if
  that spend never happened and could pass the ceiling. The charge of every
  reply that arrived now reaches the ledger, through the run's own event or,
  for a run that was killed, through its open-run record. The reference lists
  the cases that can still be undercounted.
- With a rolling `[budget]` configured, `ask` and `map` now refuse to start
  when the usage ledger cannot be written, and send no request. Before, a
  missing ledger in a state directory that could not be written read as no
  spend, so every run spent, failed to record it, and let the next run start
  from zero: the budget never bound. The command now exits 1 with
  `the usage ledger <path> cannot be written, so the token budget cannot be
  tracked; fix it or remove the [budget] table from the config`, or with
  `--json` the error object. The same holds for a read-only ledger, a full
  disk and a ledger at the process file size limit: before it sends, the
  command writes 64 KiB to a hidden file in the state directory and removes
  it, and checks the ledger can grow under the size limit. Room can still run
  out while a request is in flight, and then the command warns.
- An API key that holds a character an HTTP header cannot carry, such as a
  newline, a carriage return, a tab or a non-ASCII letter, is now refused at
  the start, before any request, with an error that names where the key came
  from and shows no part of it. Before, a key pasted with a second line
  failed inside the request, and the transport error printed both lines of
  it with the newline escaped, where redaction did not find it. The first
  line can be a working key.
- A gateway URL that is refused is no longer printed, by the CLI or by
  `install.sh`. Before, the error ended with the URL, so a URL with
  credentials in it, such as `https://user:password@host`, showed them on the
  terminal and in any log the output was pasted into. The error now gives
  only the reason, such as
  `gateway URL is not valid (credentials in the URL are not allowed)`.
- An API key that appears as a property name in a `--schema` file is now
  removed from the error of a failed schema check. Before, `ask` named the
  missing or failing field as written, up to 32 characters of it, in its
  receipt and in `ask --json`.
- Text from a gateway reply or a file can no longer act on the terminal,
  except through `ask --stdout`.
  Before, a reply that held an escape sequence such as OSC 52, which asks
  the terminal to set the clipboard, reached the terminal through the receipt
  preview, and so could a model id in the `models` list, a file name in a
  receipt path, and the text `enmaas inspect` printed. Gateway error lines
  could also add a forged line to a receipt. Now each of these prints every
  character that cannot be printed as `?`, a newline or a tab in an error or
  a preview as a space, and `inspect` keeps newlines and tabs. Answer files,
  `ask --json` and `results.jsonl` keep the text as sent, and the `map --json`
  failure list keeps it as sent up to 200 characters. `ask --stdout` also
  prints the answer as the gateway sent it, escape sequences included, so
  this fix does not cover it. See Known limits. The preview and both
  `models` outputs also remove the key, as typed or in its JSON escaped form,
  before the text is made printable and cut. Before, a reply that echoed the
  key printed it in the preview, and `models --json` printed a catalog id
  that held it.
- The skill's commands that count and list failures from `results.jsonl` now
  run Python in isolated mode, `python3 -I -c`. Before, Python put the current
  directory first on its import path, so running them inside a repository
  that held a `json.py` ran that file as your user. The listing also replaces
  every character that cannot be printed with `?` and cuts each id to 100
  characters and each error to 200, so a planted row cannot flood or drive
  the terminal.

### Fixed

- A gateway reply with status 200 whose body is not a JSON object, such as an
  HTML page from a proxy or a JSON list, now fails that request with
  `BadReplyError` in place of a traceback. It is not retried, because the
  gateway may already have billed it. The error names the content type and the
  body size and never quotes the body.
- The content type named in that error now has the API key removed before it
  is cut to 80 characters, so no part of a key survives the cut. Characters
  that cannot be printed on one line are replaced.
- A reply that reports a token count above 10**12 no longer ends the run. Such
  a count reads as not reported, the same as a negative one.
- A reply nested too deeply to decode now fails as `BadReplyError`, and a
  response nested too deeply for `--schema` fails the schema check. A `map`
  item no longer reports either as an internal error.
- An `ask` that fails after the reply arrived, for example because the answer
  file cannot be written, now exits 1 with a failure receipt and records the
  charge in the usage ledger. An unexpected error there is reported as
  `internal error (<class> at <file>:<line>)` and never shows its text.
- A `map` run whose `results.jsonl` cannot be written now sends no further
  requests and ends in order: it exits 1, writes a ledger event with
  `error_kind` `IndexWriteError` that holds every charge that was billed, and
  prints a receipt headed `enmaas map stopped: the index could not be written`,
  or with `--json` an object with `abort_reason` `index` and the error in
  `error`. The index must be a regular file you own, and it is opened without
  blocking, so a FIFO put in its place cannot stall the run.
- An answer is written only to a regular file. A FIFO or a device at the answer
  path fails that `ask` or `map` item without blocking, and the reply's charge
  is still recorded.
- An answer is no longer written through an existing file that has more than
  one hard link. Before, the file was emptied when it was opened, so a second
  name planted in the output directory let an answer replace any file you can
  write. Now that `ask` or `map` item fails with `refusing to write an answer
  through a file with more than one hard link`, and the reply's charge is
  still recorded. The check runs after the file is opened, so it does not stop
  a process that removes the planted name at that moment. See Known limits.
- An API key echoed back JSON-escaped in a gateway error body, as happens for a
  key holding a quote or a backslash, is now removed from the error message.
- A client error during a request, such as a reply that cannot be decoded, now
  fails that request at once with `GatewayError` in place of a traceback. It is
  not retried, for the same reason.
- A reply field of an unexpected type, such as a `choices` value that is not a
  list of objects, now fails the request with `BadReplyError` in place of a
  traceback. The error keeps the token counts the reply reported, so `ask`
  and `map` charge them.
- A reply with status 200 that holds no answer structure now fails the request
  with `BadReplyError`. Before, a body such as `{}` was saved as an empty answer
  with status ok. On the OpenAI dialect the answer structure is a non-empty
  `choices` list whose first item holds a `message` object. On the Anthropic
  dialect it is a `content` list. The error keeps the token counts the reply
  reported. A missing, null or empty text inside that structure still reads as
  an empty answer, and at the token limit it still fails with a message to
  raise `--max-tokens`.
- An OpenAI reply whose `content` is a list of parts is now read: its text
  parts are joined in order. An empty list reads as an empty answer, the same
  as a missing `content`. A non-empty list with no text part fails as
  `BadReplyError`.
- One bad reply in a `map` run now fails only the items it covered. The other
  items still run.
- An error inside enmaas that no handler expected now fails only the `map` item
  or group it hit, with a message such as
  `internal error (TypeError at runner.py:123)`, in place of stopping the run.
  The message never holds the error text, which could quote a reply.
- The usage ledger now records the class of the error that failed an `ask`. It
  used to guess from the message, so a gateway error that mentioned
  "validation" was filed as `ValidationError` and a schema failure as `Error`.
- A `map` run that is killed no longer loses its spend. Each run keeps an
  open-run record in `open-runs.jsonl` beside the ledger, and the next `ask` or
  `map` charges a dead run's rows to the ledger as `Killed`. Only the charge
  rows that run wrote itself count, so a resumed directory or a second run on
  the same directory is not charged twice. A run whose ledger event could not
  be written keeps its record, so a later command charges it. Every record is
  checked before it is used: the files must belong to you, the start time
  cannot be in the future, and a record that cannot be handled is dropped
  with a warning in place of stopping the command. The lock on the records is
  waited for at most five seconds and is never held while an index is read,
  and a record another command settled in the meantime is not charged again.
  A dead run whose index cannot be opened keeps its record until it is 48
  hours old, then is dropped with a warning. A `Killed` event is written only
  when the record file can also be rewritten, so a damaged state directory
  cannot charge the same run on every command. Temporary record files left
  for more than an hour are removed.
- SIGINT and SIGTERM no longer end a `map` run before it records anything. The
  run writes its ledger event as `Interrupted`, prints its receipt, and then
  ends by the same signal. An `ask` interrupted before its reply arrived prints
  `error: interrupted` in place of a traceback and records nothing; a reply
  that had arrived is recorded. A signal that is ignored when enmaas starts
  stays ignored. The installed `enmaas` command ignores both signals from the
  moment the command ends, so a late signal cannot end a finished run or print
  a traceback. Calling `main` in-process leaves the signal handlers as they
  were, with the default put back for a handler not set from Python.
- A reader that closes stdout before the receipt is printed no longer makes a
  finished `ask` or `map` exit 120 with a `BrokenPipeError`.
- With `--json`, `ask` and `map` now print exactly one JSON object on stdout
  on every exit but two, and `models` prints the error object when it fails.
  The two are an argument error and a config file that is not valid UTF-8;
  see Known limits. A
  missing items file, a bad template, attachment,
  prompt or schema, an unknown model dialect, a refused index and a malformed
  `[budget]` table used to print text on stderr only. The error object is
  `{"status": "error", "error": ...}`; its text has the key removed, is printed
  on one line, and is cut to 200 characters. An error about the gateway URL or
  the key is not cut.
- An error inside enmaas that no handler expected no longer prints a
  traceback. It is reported as `internal error (<class> at <file>:<line>)`,
  never with its text. `ENMAAS_DEBUG=1` adds the traceback on stderr, with the
  key removed. One case still prints a traceback: a config file that is not
  valid UTF-8. See Known limits.
- A model catalog that is not a JSON object with a `data` list of objects with
  a string `id`, such as an HTML page or a JSON list, now makes `models` exit 1
  with one `error:` line naming the problem in place of a traceback. The error
  never quotes the body.

### Changed

- Installer settings edits now live in a Python module covered by strict type
  checks, lint and tests that compare complete files. The installer shares
  gateway URL rules with the CLI and keeps its existing error messages.
- `models`, `ask` and `map` refuse a gateway URL with an empty port, such as
  `https://host:`, with `gateway URL is not valid (empty port)`. Before, the
  URL was used as typed. The installer already refused it.
- The token totals of a `map` run count every usage block the gateway
  returned. The totals in the receipt, in `map --json` and in the ledger event
  now also count replies that were cut off, replies that could not be read,
  answers that failed validation and answers that could not be written, for
  items sent alone and for batched requests. The charge, the budgets and the
  exit codes did not change.
- An invalid value in `dialect_overrides` is now reported when the config
  loads, so `models`, `ask` and `map` all print the warning, with the same
  wording as before. Before, only an `ask` or `map` of that model without
  `--dialect` printed it.
- `map --json` has a new `internal_errors` field, and the `map` receipt shows an
  `internal` line when it is above zero. Those items are already counted in
  `failed`. Please report them.
- The `map` receipt and `map --json` list at most the first 20 failures, each
  message cut to 200 characters without splitting the redaction placeholder.
  The receipt then says how many more the index holds, and `map --json` has a
  new `failures_truncated` field. `results.jsonl` keeps every message whole,
  and the skill gives commands that count and list failures from it.
- Error text is now cut to 200 characters, after the key is removed. This
  covers the `error` line of a failed `ask` receipt, the `error` field of
  `ask --json`, a budget refusal as text or as JSON, and an `error:` line
  from `ask`, `map`, `models`, `record` or `usage`. Before, each was printed
  whole. Some errors are still not cut: an argument error, a config file
  error printed without `--json`, an error about the gateway URL or the key,
  and an error from `inspect` or `allow-read`. `results.jsonl` keeps each
  `map` failure message without this cut, with the key removed. A long path
  in a message can push the rest of it out. See Known limits.
- The reference documents every field of the `ask`, `map`, refusal and error
  JSON objects and of the `models` list.
- The usage ledger can record `BadReplyError` as the `error_kind` of an `ask`.
- The rolling budget check now adds what every `map` run with an open-run
  record still present has charged so far, whether it is still running or
  died and could not be settled. It reads them before the ledger, so a run
  that ends during the check is counted, and its refusal says how much came
  from open runs and names `open-runs.jsonl`. When the records cannot all be
  read, the check refuses and names that file.
- A budget refusal over a damaged ledger names the ledger and lists up to
  five problems, each as a line number and a fixed reason, then how many more
  there are. The whole message is then cut to 200 characters, so it shows as
  many problems as fit, and a long ledger path leaves room for fewer. It
  never shows a value or a key from the ledger.
- A second SIGINT or SIGTERM ends the process at once, even while it waits on
  a file or a lock. The next command charges a `map` run stopped this way from
  its open-run record. A signal that arrives after a command has printed its
  result changes neither the ledger, the output nor the exit status.
- Each charge row in `results.jsonl` now names the run that wrote it in a `run`
  field, when the run has an open-run record.
- `map` refuses to start when `results.jsonl` in the output directory is a
  symbolic link, not a regular file, or owned by another user, and it never
  writes the index through a link.
- Reading open runs is bounded: each pass, one to settle dead runs and one for
  the budget check, reads at most 64 MiB of index for all records together,
  smallest index first, so one command reads at most 128 MiB. A line counts
  only when it is a whole charge row as `map` writes it for that record's run,
  and no line is parsed as JSON, so an index planted with lines that look like
  charge rows no longer costs tens of seconds on every budgeted command. A
  killed run whose index grew by more than 64 MiB is undercounted. An `open-runs.jsonl` over
  1 MiB or with more than 256 records is ignored with a warning that names it.
- `enmaas record` refuses a count above 10**12 and an `--elapsed` that is not
  a finite number. Every count and charge written to the index, the ledger or
  an open-run sum is capped at 10**18, and the readers accept values up to
  that, so a row enmaas writes always reads back. A larger value is skipped in
  a charge row and treated as a damaged row in the usage ledger.
- Ledger rows are checked field by field: text fields hold at most 1,024
  characters and the elapsed time must be a finite number of zero or more.
  `enmaas usage` skips a row that fails a check and warns how many it skipped,
  and `usage --json` reports the count in `skipped_rows`.
- `enmaas usage` prints model and command names from the ledger on one line,
  with characters that cannot be printed replaced. An open-run record is used
  only when its model is 1 to 1,024 printable characters.
- `map` has new `abort_reason` values, `interrupted` and `index`, with the
  receipt headers `enmaas map interrupted` and `enmaas map stopped: the index
  could not be written`. `map --json` has a new `error` field for the index
  error. The ledger can record `Killed`, `Interrupted` and `IndexWriteError`
  as the `error_kind` of a `map`.
- The `enmaas` console script now starts through `enmaas_cli.cli:entry`.

### Known limits

These are open in this release. None of them is new in 0.8.0, except the cut
of error text to 200 characters and the denial of an unknown wrapper option.

- The output guard reads a shell command without running it, and it does not
  model every shell construct. Parameter expansion with a default or
  alternate word, a `case` pattern inside a command substitution, an
  arithmetic shift, and file names that hold private-use Unicode characters
  are read incorrectly. A command that uses one can read a protected answer,
  or be denied by mistake. The guard protects against accidental reads. It is
  not a security boundary.
- The guard reads through a fixed list of wrapper commands: `env`, `command`,
  `builtin`, `time`, `sudo`, `xargs`, `timeout`, `nice`, `nohup`, `stdbuf`,
  `exec` and `setsid`. It reads shell text given to `eval`, or to `sh`,
  `bash`, `dash`, `zsh` or `ksh` with `-c`. The command that any other
  launcher runs is not checked for reads. `ionice`, `flock`, `watch`,
  `script -c`, `find -exec`, `uv run`, `uvx` and `pipx run` are examples. So
  `ionice cat answer.md` reads a protected answer in full. Shell text that
  the guard cannot see is not checked either: a script file, text piped to a
  shell, and text that a variable or a command substitution produces. A `-v`
  anywhere after `command` stops the check, so `command cat -v answer.md` is
  allowed by mistake.
- `enmaas allow-read` and `enmaas ask --stdout` are denied behind any
  launcher, but only where the guard can read the words. They are not blocked
  when the program name, the subcommand or the option comes from a variable
  or a command substitution, as in `e=enmaas; $e allow-read PATH`. They are
  not blocked when a launcher gets the command as one quoted string, as in
  `ionice bash -c "enmaas allow-read PATH"`. They are not blocked when a
  redirection stands between a global option and its value, as in
  `enmaas --config 2>/dev/null c.toml allow-read PATH`, or when `pipx run`
  gets the package name inside a quoted requirement with a space, as in
  `pipx run 'enmaas-cli >=0.8' allow-read PATH`.
- The same check denies a harmless command that holds a word named `enmaas`
  or `enmaas-cli` followed by `allow-read`, or by `ask` and `--stdout`, as
  separate words: `echo enmaas allow-read answer.md`,
  `which enmaas allow-read` and `git grep enmaas -- allow-read` are denied.
  Put such text in quotes. A command with several thousand such words is
  denied when the check reaches the guard's time budget.
- A command behind `timeout`, `nice`, `nohup`, `stdbuf`, `exec` or `setsid`,
  or a shell started with `-c`, is denied when it uses an option the guard
  does not know, even when the command is harmless. A shortened long option
  such as `timeout --sig=KILL` counts as unknown. Write the option in full.
- `timeout` with a duration that expands to no word or to several words, such
  as an unset variable, shifts the command by a word, and the guard then
  checks the wrong word.
- A redirection written before the command hides the command from the guard:
  `2>&1 cat answer.md` reads a protected answer. The usual order,
  `cat answer.md 2>&1`, is denied.
- A `;` or `|` written right against a redirection sign joins two commands
  for the guard: `echo hi;<public.md cat answer.md` reads a protected answer.
  With a space after the `;`, the same command is denied.
- A read inside a shell function, a command name built with braces such as
  `{cat,answer.md}`, and a read after `pushd` into another directory are not
  seen. `grep -r` with no file operand searches the working directory even
  when its input is a pipe, and the guard does not check that search.
- A very long command, of several hundred kilobytes, can take the guard
  longer than its 3 second budget, and its answer can come after the 5 second
  hook timeout that both hosts are given. On Claude Code the hook is
  registered with `onFailure: "block"`, so the host blocks the call when the
  hook fails or times out. A Claude Code version that does not know that
  setting runs the call. What Codex does in that case is not confirmed.
- Two commands started at the same time each check the rolling budget on
  their own, so together they can spend more than the budget.
- A gateway reply is read into memory whole, with no size limit.
- If the gateway echoes the API key inside an answer, the key is in the
  answer file. `ask --stdout` prints the answer as the gateway sent it, so it
  prints that key and any terminal escape sequence in the answer.
  `enmaas inspect` replaces the characters that cannot be printed, but it
  also prints the key. The guard allows `inspect` to an assistant. It blocks
  `ask --stdout` from an assistant, except behind a wrapper it does not read
  through.
- The hard link refusal checks the file after it is opened. A process that can
  write the output directory and removes the planted name at that moment can
  still have an answer written into the other file.
- When it registers or removes the guard in Claude Code's `settings.json`,
  `install.sh` removes every `PreToolUse` hook entry whose command contains
  the text `enmaas/guard/hooks/pre-tool-use.py`, including one you wrote
  yourself. `install.sh --uninstall` does the same. `--dry-run` does not name
  such an entry. It says only that it would replace or remove the enmaas
  guard registration. In Codex's `config.toml` the installer stops with an
  error when it finds such an entry outside its own marked block.
- With `--json`, an argument error prints plain text on stderr, not a JSON
  object. A config file that is not valid UTF-8 makes every command except
  `inspect` and `allow-read` print a Python traceback and exit 1, with or
  without `--json`.
- An error is cut to 200 characters with its file path included, so a long
  state directory path can push the reason or the fix hint out of the
  message.
- A config file or another input file that is a named pipe can block the
  command.
- The ledger file is not checked for its owner.
- A configured price that is not a finite number produces invalid JSON in
  `usage --json`.
- For contributors: a few tests write into the state directory of the person
  who runs them. When `XDG_STATE_HOME` is set, two of them add rows to the
  usage ledger there. `CONTRIBUTING.md` has the command that runs the tests
  in a scratch folder.

## [0.7.1] - 2026-11-09

### Added

- `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json`, so a plugin
  marketplace can list this repository directly with a `github` source. The
  skill, `hooks/hooks.json` and the guard's files already sat where a plugin
  expects them, and `hooks.json` already resolved the guard through
  `CLAUDE_PLUGIN_ROOT`, so the manifests were the only missing piece.
- A test holding the package version and both manifest versions together, and
  pinning the manifest name a marketplace entry installs by.

### Changed

- The skill's setup reference and the README split the two install routes. A
  marketplace supplies the skill and the guard, so installing from a plugin
  means `install.sh --cli-only`. The full installer on top of a plugin
  registers a second guard and copies a second skill.
- `INSTALL.md` no longer tells readers to request access to a repository that
  is public. `CONTRIBUTING.md` describes the ruleset that now protects `main`
  and release tags, in place of the note saying protection was unavailable.

## [0.7.0] - 2026-11-08

### Changed

- The output guard answers inside a three second budget and denies a search it
  cannot finish checking, so a slow check can no longer time out into an allow.
  `install.sh` registers the Claude Code hook with `onFailure: "block"`.
- The guard checks the file commands inside `sed` (`r`, `R`, `w`, `W`) and `awk`
  (`getline <`) programs.
- `http://` gateway URLs are accepted only for localhost; everything else must be
  `https://`. The installer applies the same rule.
- Answers are never written through a symbolic link; an output path that already
  exists as a link fails that item.
- Run-directory cleanup removes only run-named directories and skips a symlinked
  runs directory.
- Schema-file and gateway-usage diagnostics are bounded; usage counts that are
  not non-negative integers are recorded as unknown.
- The key file must be a regular file of at most 4 KiB. `Retry-After` is capped at
  60 seconds. Error bodies are redacted before they are truncated.

## [0.6.0] - 2026-11-07

### Changed

- The gateway URL is a required setting. Set `base_url` in the config file or
  `ENMAAS_BASE_URL`; `install.sh --gateway URL` writes it for you and asks once if
  it is missing. Commands that call the gateway exit 1 with a message naming the
  fix when no URL is configured.
- `install.sh --key-file PATH` names the key file. A path other than the default is
  recorded as `key_file` in the config and the CLI reads it after `ENMAAS_KEY`.
- Live tests read the gateway from `ENMAAS_BASE_URL` and skip with a reason when it
  is unset.

## [0.5.0] - 2026-11-07

First release from this repository. Earlier versions shipped inside an internal
plugin marketplace.

### Added

- `install.sh` installs the CLI, copies the agent skill for Claude Code and Codex,
  installs the output guard and registers it as a `PreToolUse` hook in both hosts.
  `--uninstall` reverses all of it. `--dry-run`, `--no-hook`, `--cli-only` and
  `--skill-only` narrow it. Host files are validated before any edit, edits keep
  everything they did not write, and a second run reinstalls the selected parts
  without duplicating a registration or touching other settings.
- `enmaas --version`.
- `scripts/test-install.sh` (`make check-install`) proves the installer in a
  throwaway home, including idempotency, dry run and uninstall.
- `scripts/check-host-hooks.py` drives the real `claude` and `codex` binaries to
  check the guard on 57 tool-call cases, and can be pointed at the files the
  installer wrote.
- Install guide, command reference, security policy, issue templates, Apache 2.0
  license.

### Changed

- CI runs on Python 3.11 through 3.14 and runs the installer end to end.
- The guard and its tests work from this repository's layout and no longer depend
  on how the package was installed.

## [0.4.0] - 2026-11-06

### Added

- `map` batches ten items per request by default when the template carries the
  `===PER ITEM===` marker. `--batch N` overrides either way.
- Receipts and `map --json` show the batch size and mark a defaulted model or batch.
- The skill carries the delegate and do-not-delegate lists and documents the defaults.

### Changed

- `map` no longer requires `-m`; it falls back to the configured default model.
- `gpt-5-*` under `--thinking off` sends `reasoning_effort: minimal` with a warning,
  since those models reject `none`. `map` prints the warning once per run.

## [0.3.0] - 2026-11-05

### Added

- Output protection: `ask` and `map` mark every answer file before the request, and
  a `PreToolUse` guard for Claude Code and Codex denies reading those files through
  the hosts' file tools and common shell readers. `enmaas inspect PATH` previews up
  to 2,000 characters; `enmaas allow-read PATH`, run by a person, grants a full read.
- Token budgets: `--token-budget N` stops a `map` run once it has spent N metered
  tokens, and a `[budget]` table in the config enforces a rolling ceiling across
  `ask` and `map`. Every `map` request records its charge in `results.jsonl`, and
  every `ask` records its charge in the usage ledger.
- Unencodable characters in a model response are replaced and reported instead of
  crashing the run.

## [0.2.0] - 2026-11-03

### Added

- `enmaas record` counts gateway work done by other tools, so `usage` stays honest.
- `[prices.*]` config table, USD per million tokens, so `usage` can price calls.
- `map` records cached and reasoning token counts per call.

### Fixed

- `gpt-*` models were rejected on every request because the body carried the wrong
  token-limit field; it is now chosen per model.
- `gemini-*` rejected `--thinking off`; it now receives the lowest reasoning effort
  it accepts, with a warning.
- `enmaas usage` no longer requires a credential.

## [0.1.0] - 2026-10-30

### Added

- `enmaas ask` for one-shot prompts and `enmaas map` for fan-out over a JSONL file,
  with concurrency, retries, a circuit breaker and `--resume`. Answers are written
  to files; the terminal gets a receipt.
- `--schema` for JSON Schema output, validated locally on both wire dialects.
- A usage ledger with `enmaas usage`.
- A skill that tells Claude Code and Codex when to delegate.

[Unreleased]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.9.0...HEAD
[0.9.0]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/enmaas-cli/enmaas-cli/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/enmaas-cli/enmaas-cli/releases/tag/v0.1.0
