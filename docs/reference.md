# enmaas reference

Every command, flag and configuration key. For installation read
[INSTALL.md](../INSTALL.md); for an overview read the [README](../README.md).

## Commands

### Check a setup

```bash
enmaas doctor
```

Checks the setup end to end and says what to fix. It changes nothing, and it
makes no model call: the only request is for the gateway's list of models.

| Check | What it looks at |
|---|---|
| `command` | The enmaas and Python versions |
| `config` | That the config file can be read, and whether it holds a key enmaas ignores |
| `gateway` | That a gateway URL is set and valid, and where it comes from |
| `key` | That a key is found, and where. The key is never printed |
| `catalog` | That the gateway answers and accepts the key |
| `default model` | That the gateway has the default model, and that enmaas can tell its dialect |
| `role NAME` | For each role: that the gateway has its models, and whether any may be used without `--allow-paid` |
| `state` | That the state directory can be written |
| `Claude Code`, `Codex`, `pi` | For each assistant that is installed: that the skill and the output guard are there. For pi the guard is the extension file, and the skill may be in `~/.agents/skills` |
| `ripgrep` | That `rg` is on `PATH`, which the guard uses to tell which files a search skips |

Each line starts with `ok`, `warn`, `FAIL` or `--` for a check that did not
apply. A line that is not `ok` is followed by a `fix:` line where there is one
clear fix. A check that depends on a failed one is not attempted: with no key,
the gateway is not asked.

The command exits 1 when any check failed and 0 otherwise. A warning does not
fail it. Unlike every other command, it does not stop on a config file that
cannot be read: it reports why. `--json` prints the report as one object,
described in [The `doctor` object](#the-doctor-object). `--timeout SECONDS`
bounds each request to the gateway and defaults to 15.

A gateway that serves only one API shape refuses the probe for the other. Doctor
asks for both catalogs, then for each alone, and one answer is enough.

For an assistant, `warn` means the installer did not put the skill or the guard
in that assistant's directory. A plugin can supply both, and doctor cannot see
that, so the line is a warning and not a failure.

### List models

```bash
enmaas models
```

Lists the merged catalog from both the anthropic and openai dialect endpoints. `--dialect {anthropic,openai,both}` narrows it; `both` is the default. `--json` prints it as a JSON list, described in [JSON output](#json-output). `--timeout SECONDS` bounds each catalog request. A gateway that serves only one dialect rejects the other probe, so pass `--dialect openai` or `--dialect anthropic` there. The text list prints each id with every character that cannot be printed replaced by `?`, so a catalog id cannot act on the terminal. `--json` keeps the id as sent, escaped by JSON.

### Ask a single question

```bash
echo "Name the capital of France in one word." | enmaas ask -m rits/zai-org/glm-5-3
```

Output:

```
enmaas ask ok
  model     rits/zai-org/glm-5-3  (openai dialect)
  output    /home/user/.local/state/enmaas/runs/2026-10-26T20-01-27-cfa2/response.md  (5 B)
  tokens    in 21   out 3
  elapsed   1.3s
  preview   Paris
```

The full response is written to the file shown in the `output` line. The receipt includes a preview of at most 160 characters. A key the reply echoes, as typed or in its JSON escaped form, is replaced by `***REDACTED***` first. A placeholder at the cut is kept whole, so the preview can then run up to 13 characters past 160. Runs of whitespace are collapsed to one space, and every other character that cannot be printed is replaced by `?`. A reply that holds a terminal escape sequence, such as one that sets the clipboard, therefore prints inert. Paths in a receipt are printed the same way. The answer file keeps the bytes the model sent. Run directories under `$XDG_STATE_HOME/enmaas/runs/` (default `~/.local/state/enmaas/runs/`) are removed once they are 30 days old, at the start of the next `ask`. Only directories with a run name (timestamp plus four hex characters) are removed, and nothing is removed when the runs directory is a symbolic link. Pass `-o PATH` for an answer that must persist.

An answer is never written through a symbolic link, and only to a regular file. If the output path already exists as a link, `ask` fails and `map` marks that item failed with `refusing to write through a symbolic link`. A FIFO, a device or anything else that is not a regular file at the output path is refused too, without blocking: `ask` fails and `map` marks that item failed. An existing file with more than one hard link is refused the same way with `refusing to write an answer through a file with more than one hard link`, and the file is not changed. This check runs after the file is opened, so a process that can write the output directory and removes the extra name at that moment can defeat it. The reply's charge is still recorded.

A reply with status 200 that holds no answer structure fails as `BadReplyError`: `ask` fails and `map` marks the items of that request failed. On the OpenAI dialect the answer structure is a non-empty `choices` list whose first item holds a `message` object. On the Anthropic dialect it is a `content` list. The tokens the reply reported are still charged. A missing, null or empty text inside that structure is an empty answer, unless the reply stopped at the token limit (see [Reasoning costs output budget](#reasoning-costs-output-budget)).

On an ordinary request failure the receipt goes to stderr and the exit code is 1, so a shell script can branch on it. With `--json` the error object goes to stdout. A refusal under a rolling `[budget]` exits 3.

### Map over multiple items

```bash
enmaas map --items items.jsonl --template template.txt --outdir out --concurrency 4
```

Output:

```
enmaas map ok
  model     rits/zai-org/glm-5-3  (default)
  batch     10  (default: template has ===PER ITEM===)
  items     12 total: 12 attempted, 12 ok, 0 failed, 0 skipped
  outdir    out
  index     out/results.jsonl
  tokens    in 1,204   out 96
  elapsed   6.2s
```

`(default)` marks a choice the CLI made for you. `index` is the per-item record
that `--resume` reads.

Each item in `items.jsonl` must have an `id` field. Ids must be unique, safe as filenames (no path separators or other filesystem-sensitive characters), and free of whitespace, because a batched reply names each answer by its id. The template can reference any other fields using `{field_name}` syntax. Output files are written to `outdir/<id>.md`.

When the template contains the `===PER ITEM===` marker, requests are batched. The text above the marker is sent once, exactly as written; only the text below it is filled in per item, so every `{field_name}` placeholder must sit below the marker.

The `--resume` flag skips items that both have an output file in the outdir and an `ok` row in `results.jsonl`, allowing you to continue an interrupted bulk run without re-processing completed items.

### Show the routing table

```bash
enmaas routes
```

Output:

```
review-code  (packaged)  (pinned)
  1. rits/zai-org/glm-5-3
  evidence  two code review fixtures scored against hand-verified defects, 2026-11-18
```

A role names a kind of work, and its ladder lists the models for that work,
cheapest first. `routes` prints each role in effect, sorted by name: where it
comes from (`packaged` for the table shipped with enmaas, `config` for the
`[routes]` table), its models in order, the checks it requires and the evidence
behind it. `(pinned)` marks a role with one model. `--json` prints the same as a
list, described in [The `routes` list](#the-routes-list).

The command sends no request and needs no key and no gateway URL. Values that
come from the config are printed with every character that cannot be printed
replaced, so they cannot act on the terminal.

`ask --role NAME` and `map --role NAME` run a role from this table. See
[Roles](#roles). See [Routes](#routes) for how to define a role.

Once a role has run, `routes` also shows what the
[outcomes log](#routing-outcomes) holds for it:

```
extract  (config)
  1. rits/deepseek-ai/DeepSeek-V4.1-Flash-1017
  2. rits/zai-org/glm-5-3
  requires  schema
  observed  1. rits/deepseek-ai/DeepSeek-V4.1-Flash-1017: 52 tried, 47 passed (90%)
               MissingAnswer 1
               ValidationError 4
            2. rits/zai-org/glm-5-3: 5 tried, 5 passed (100%)

Passed means the answer passed its checks. It does not mean the answer was correct.
```

Each `observed` line is one model: how many answers it was asked for and how
many passed. An `ask` is one answer, and a `map` run is one per item the model
was sent. The lines under a model give its failed answers by the name of the
failure. `--since DAYS` counts only the last N days.

Read the numbers for what they are. A first model that passes almost nothing is
a wasted request on every run, and a later model that is never reached could be
dropped. A high pass rate says the answers had the right shape. It says nothing
about whether they were right, so it is not a reason to trust a model with work
where a wrong answer looks like a right one. enmaas never changes the table from
these numbers. A ladder is changed by editing it, with a measurement behind the
change.

A model that the log holds but the role's ladder no longer does is listed with
`-.` in place of its number and the note `(not in the ladder now)`. A role that
the log holds but the table no longer does is listed after the table.

A row of the log that cannot be read is skipped, and a warning on stderr gives
the count. A log that is a link, or anything else that is not a regular file, is
not read. Values from the log are printed inert, as values from the config are.

### Inspect an answer

```bash
enmaas inspect out/f001.md
enmaas inspect out/f001.md --max-chars 500
```

The default and maximum output is 2,000 characters, including the truncation
notice and final newline. It prints a prefix of the file. The command reads one
regular file and has no pagination or full-output option. Newlines and tabs are
printed as they are. A carriage return is printed as a space and every other
character that cannot be printed as `?`, so the file cannot act on the terminal.
The file itself is not changed.

### Allow a deliberate full read

Run this in your own terminal to let an assistant read one protected output:

```bash
enmaas allow-read out/f001.md
```

The exception lasts until the next enmaas generation for that path. The output
guard denies assistant attempts to grant exceptions. The CLI creates exact file
markers; enforcement needs the guard registered with the host. See
[output protection](../skills/enmaas/references/output-protection.md) for
coverage and troubleshooting.

## Options

### Global flags

These go before the subcommand: `enmaas --key-file PATH models`.

- `--key-file PATH`: Read the gateway key from this file. Without it the CLI tries `$ENMAAS_KEY`, then the `key_file` set in the config file, then `~/.secrets/enmaas`. The key file must be a regular file of at most 4 KiB.
- `--config PATH`: Use this config file instead of `~/.config/enmaas/config.toml`.
- `--version`: Print `enmaas <version>` and exit 0.

### Common flags (`ask` and `map`)

- `-m, --model MODEL`: The model to use. Optional; without it the configured `default_model` applies and the receipt says `(default)`.
- `--schema PATH`: Constrain the answer to this JSON Schema. Validated locally on both dialects. Every `$ref`, `$dynamicRef` and `$recursiveRef` must point inside the file, so it starts with `#`; enmaas never fetches a schema. A file nested more than 100 levels deep is refused. See [Structured output](../skills/enmaas/SKILL.md#structured-output).
- `--schema-name NAME`: The name sent with the schema. Defaults to `StructuredOutput`. `ask` and unbatched `map` send the schema and its name with the request; batched `map` keeps the schema local and validates each answer after the reply is split.
- `--max-answer-chars N`: Fail an answer longer than N characters. Must be positive. See [Answer checks](#answer-checks).
- `--require-text TEXT`: Fail an answer that does not contain TEXT. Repeat the flag to require several texts. See [Answer checks](#answer-checks).
- `--json`: Print exactly one JSON object on stdout in place of the receipt: a result, a refusal or an error. This does not hold for an argument error, which prints plain text, or for a config file that is not valid UTF-8, which prints a Python traceback. See [JSON output](#json-output).
- `--dialect {anthropic,openai}`: Override dialect selection. By default, the dialect is inferred from the model name.
- `--max-tokens N`: Maximum output tokens. Must be positive.
- `--timeout SECONDS`: Request timeout. Must be positive. Defaults to 280 seconds.
- `--thinking {on,off}`: Control reasoning token generation. Defaults to `off` for `rits/*` models and provider default for frontier models.

### Ask-specific flags

- `-p, --prompt TEXT`: Prompt text.
- `--prompt-file PATH`: Read prompt from file.
- `-f, --file PATH`: Attach a file to the prompt. Can be specified multiple times.
- `--system TEXT`: System message.
- `-o, --output PATH`: Write response to this path instead of a timestamped run directory.
- `--stdout`: Print the response body to stdout and the receipt to stderr.
  The output guard denies assistant use of this option in the command forms
  it reads. See [Known limits](../CHANGELOG.md#known-limits).
- `--save-thinking`: Save reasoning tokens to a separate file (when available).
- `--retries N`: Number of retries on transient failures. Defaults to 3.
- `--role NAME`: Run a role from the routing table in place of naming a model. Cannot be combined with `-m`. See [Roles](#roles).
- `--allow-paid`: With `--role`, also use a model that is not known to be free. Refused without `--role`.

If no prompt is given via `-p` or `--prompt-file`, stdin is read.

### Map-specific flags

- `--items PATH`: JSONL file with items to process. Each item must have an `id` field.
- `--template PATH`: Python `str.format` template file for generating prompts.
- `--outdir PATH`: Output directory for response files.
- `--concurrency N`: Number of concurrent requests. Must be positive. Defaults to `concurrency` from the config, whose built-in default is 4.
- `--retries N`: Number of retries per item. Defaults to 3.
- `--resume`: Skip items that already have an output file and an `ok` row in `results.jsonl`.
- `--batch N`: Items per request. Defaults to 10 when the template contains the `===PER ITEM===` marker and 1 otherwise. Above 1 requires the marker. The shared part of the template is sent once per group.
- `--token-budget N`: Stop the run once it has spent N metered tokens. Different from `--max-tokens`, which caps the output of one request. See [Token budget](#token-budget).
- `--role NAME`: Run a role from the routing table in place of naming a model. Cannot be combined with `-m`. See [Roles in `map`](#roles-in-map).
- `--allow-paid`: With `--role`, also use a model that is not known to be free. Refused without `--role`.

In a batched `map` run, `--max-tokens` is multiplied by the number of items in the group, so `--max-tokens 100` with ten items sends a ceiling of 1,000 for that request.

## Answer checks

Two flags on `ask` and `map` fail an answer for a reason a program can test.
Neither sends anything to the model: the checks run on the answer after the
reply arrives.

- `--max-answer-chars N` fails an answer of more than N characters. It counts
  characters, not bytes or tokens. It is not `--max-tokens`: that one cuts the
  answer off at the limit, and this one rejects an answer that is too long. Use
  it when the prompt asks for a short answer and a long one is of no use, for
  example to keep an answer within what `inspect` prints.
- `--require-text TEXT` fails an answer that does not contain TEXT. The text is
  matched literally and with case. It is not a pattern. Use it when the prompt
  asks for a fixed marker, such as a line that starts with `VERDICT:`. An empty
  TEXT is refused.

A failed check is handled as a failed `--schema` check is. `ask` exits 1, and
the answer is still written to the output path so it can be inspected. `map`
marks the item failed and writes no answer file for it, so `--resume` sends it
again. A failed item counts toward the [circuit breaker](#circuit-breaker). The
reply was billed, so its tokens are charged and recorded.

With `--schema` and these flags together, the schema is checked first. In a
batched `map` each item's answer is checked on its own after the reply is split.

The error names the check and never quotes the answer:

```
answer is 2,345 characters, over the limit of 2,000
answer does not contain the required text 'VERDICT:'
```

The required text in the second message comes from the flag. It is cut to 60
characters and printed inert, with any copy of the key replaced.

The usage ledger records the `error_kind` of an `ask` that fails a check as
`AnswerTooLongError` or `MissingTextError`. A schema failure is still
`ValidationError`.

A check shows that an answer has the right shape. It does not show that the
answer is correct.

## Roles

```bash
enmaas ask --role review-code -f change.diff -p "Review this diff for defects."
```

A role names a kind of work. `ask --role NAME` takes the role's models from the
[routing table](#show-the-routing-table) and tries them in order, cheapest
first, until an answer passes. All of it happens inside the one command, so the
caller gets one receipt and one exit code. A role with one model tries that
model only.

An answer passes when the reply arrived, the answer is not empty, the reply did
not stop at the token limit, and the answer meets every check the command was
given: `--schema`, `--max-answer-chars` and `--require-text`. Under a role an
empty answer and a cut-short answer both fail. Without a role they are kept, as
before.

A role can require checks. A command that leaves one out is refused before any
request, with exit code 1 and the name of the missing flag. A role with more
than one model always requires at least one, because a second model only helps
when a wrong answer from the first can be detected.

**When the next model is tried.** After a failed check, an empty or cut-short
answer, a reply that holds no usable answer, or a request the gateway failed
after `--retries`. A gateway timeout counts: how long a model takes differs by
model, so each one may wait up to the gateway's ceiling of about 300 seconds.

**When the command stops at once.** The gateway refused the key (status 401 or
403), the answer file could not be written, an internal error occurred, or a
stop signal arrived. None of these would go differently on another model.

**Spend.** A model is used only when it is known to be free: a `rits/*` model,
or one with a configured price of zero. Any other model in the ladder is
skipped, and the receipt says so. `--allow-paid` uses those models too. A role
with no model that may be used sends nothing and exits 1. The rolling
[`[budget]`](#rolling-token-budget) is checked again before each model after
the first, so a ceiling crossed partway stops the command with exit code 3.

**The answer file.** It holds the answer that passed. When every model fails,
it holds the last model's answer if that answer arrived and failed a check, so
it can be inspected. An answer from an earlier model that failed is never
written.

The receipt adds a `role` line with the place of the model it reports, and one
`tried` line for each other model:

```
enmaas ask ok
  role      extract  (rung 2 of 2)
  tried     rits/deepseek-ai/DeepSeek-V4.1-Flash-1017: ValidationError
  model     rits/zai-org/glm-5-3  (openai dialect)
  output    /home/user/.local/state/enmaas/runs/2026-12-04T10-01-27-cfa2/response.md  (18 B)
  tokens    in 21   out 6
  elapsed   3.2s
  preview   {"answer": "Paris"}
```

A `tried` line gives the name of the failure and never its message. The
`tokens` line covers the reported model only. Each model that was sent a
request has its own row in the [usage ledger](#usage-ledger), in the format the
ledger always had, so `enmaas usage` counts every one.

`--dialect`, `--thinking`, `--max-tokens` and `--timeout` apply to every model
tried. Without `--dialect` and `--thinking`, each model gets its own dialect and
its own reasoning default.

A passing answer has the right shape. It is not proved correct. For work where a
wrong answer looks like a right one, use a role with one model that has been
measured on that work.

### Roles in `map`

```bash
enmaas map --role extract --items findings.jsonl --template extract.txt \
  --outdir out --schema finding.schema.json
```

`map --role NAME` sends every item to the role's first model. An item that
fails is sent again inside the same run, so the run ends with as few failed
items as the role's models can manage, and the caller does not have to resume
it. What passes, what a role requires, which models may be used and what
`--allow-paid` does are the same as for `ask`.

An item is sent again in this order:

1. **To the same model, alone.** Only when the run batches. A batched reply that
   cannot be split, or that leaves an item out, is a fault of the batch and not
   of the model. Each item the groups failed gets one request of its own. An
   item whose answer failed a check inside a batch is sent alone too.
2. **To the next model, alone.** Every model after the first is sent one item
   per request.

An item stops being sent when it passes, when no model is left, or when it
failed in a way no other model would avoid: its answer file could not be
written, the gateway refused the key, or an internal error occurred.

**The circuit breaker** counts each pass on its own: the first model's groups,
the first model's single requests, and each later model. When it trips on a
pass that is not the last, the items that pass had not yet sent go on to the
next pass together with the ones it failed. A model that fails everything is
then asked a few times and not once per item. When it trips on the last pass,
or when none of the failures could go differently elsewhere, the run stops with
exit code 3 as it does without a role.

**Budgets.** `--token-budget` and the rolling `[budget]` are charged for every
request of every model. A ceiling reached on any model stops the run.

**Counts.** An item is counted once, by its last result. An item that failed on
the first model and passed on the second is one `ok`. The `tokens` line and the
budget cover every request that was sent.

**The index.** `results.jsonl` gets a row each time an item is sent, and each
item row names its `model` and its `rung`. The last row of an item is its
result. Charge rows are written as they are without a role.

**`--resume`** sends the items that are still failed, starting again at the
first model.

The receipt names the role and gives one line per model:

```
enmaas map ok
  role      extract
  rung 1    rits/deepseek-ai/DeepSeek-V4.1-Flash-1017: 50 sent, 46 ok, 4 failed
  rung 2    rits/zai-org/glm-5-3: 4 sent, 4 ok, 0 failed
  batch     10  (default: template has ===PER ITEM===)
  items     50 total: 50 attempted, 50 ok, 0 failed, 0 skipped
```

On a model's line an item is counted once, by its last result on that model. A
model the run sent nothing to, or stopped before it replied, reads `not used`. A
model that is not known to be free reads `skipped`.

The [usage ledger](#usage-ledger) gets one row per model that was sent a
request, in the format it always had. Each row holds that model's own tokens and
charge, and the charges add up to the run's. Its item counts are the items that
model was sent, so an item two models were sent is in both rows. `enmaas usage`
therefore shows a `map` run with a role as one call per model.

A known limit: a run that is killed before it writes its ledger rows is settled
by the next command, as described under [Runs that stop early](#runs-that-stop-early).
The whole spend of that run is then recorded under the role's first model. The
total and the budget are right. Only the split between models is not.

### Routing outcomes

Each model a role sends a request to adds one row to `routing.jsonl`, beside the
usage ledger in `$XDG_STATE_HOME/enmaas/runs/` (default
`~/.local/state/enmaas/runs/`):

```json
{"timestamp": "2026-12-04T10:01:27.123456+00:00", "command": "ask", "role": "extract", "rung": 1, "model": "rits/deepseek-ai/DeepSeek-V4.1-Flash-1017", "outcome": "ValidationError"}
```

For `ask`, `outcome` is `ok` or the name of the failure.

A `map` run adds one row per model, not one per item, with the counts of the
items that model was sent:

```json
{"timestamp": "2026-12-04T10:05:02.654321+00:00", "command": "map", "role": "extract", "rung": 1, "model": "rits/deepseek-ai/DeepSeek-V4.1-Flash-1017", "outcome": "partial", "items": 50, "ok": 46, "failed": 4, "failures": {"ValidationError": 4}}
```

For `map`, `outcome` is `ok` when every item passed, `partial` when some failed
and `failed` when all did. `failures` gives the number of items that ended on
that model with each failure. An item in a batched reply that the reply left out
is counted as `MissingAnswer`.

A row holds no prompt, no answer and no path. The file is created private to its owner, and a link or anything
else that is not a regular file at its path is refused, as for the ledger.
`ENMAAS_NO_USAGE_LOG` turns it off together with the ledger.

It is a separate file so that the usage ledger keeps its format. A budget reads
the ledger, and an older enmaas refuses a ledger row with a field it does not
know. Nothing reads `routing.jsonl` to make a decision, so a row that cannot be
written is a warning on stderr and the command's result stands.

## Another gateway

enmaas was built against one gateway, EnMaaS, and three of its defaults are
that gateway's. On any other gateway that serves the OpenAI or Anthropic API
shape under `/v1`, set them once in `~/.config/enmaas/config.toml`:

```toml
base_url = "https://GATEWAY-HOST"
default_model = "a-model-this-gateway-has"
default_dialect = "openai"
```

- **`default_model`.** The built-in default, `rits/zai-org/glm-5-3`, is an
  EnMaaS model. Without this key, the first `enmaas ask` on another gateway
  fails with a 404. Run `enmaas models` to see what the gateway has.
- **`default_dialect`.** Needed when the gateway's model names do not start with
  a prefix enmaas knows. Most gateways serve the OpenAI shape.
- **The shipped role.** `review-code` uses the same EnMaaS model. To use the
  role, give it a model this gateway has:

  ```toml
  [routes.review-code]
  ladder = ["a-model-this-gateway-has"]
  ```

Two more things are specific to EnMaaS. Only `rits/*` models are known to be
free, so a role skips any other model until you give it a price of zero under
[`[prices]`](#prices) or pass `--allow-paid`. And reasoning is turned off by
default for `rits/*` models only: for any other model, pass `--thinking off`
when you want it off.

When a call fails for one of these reasons, the receipt adds a `hint` line that
says what to change:

```
enmaas ask FAILED
  model     rits/zai-org/glm-5-3  (default)  (openai dialect)
  error     404: {"error": {"message": "The model `rits/zai-org/glm-5-3` does not exist"}}
  hint      A 404 usually means the gateway has no model named rits/zai-org/glm-5-3. Run `enmaas models` to list the models it has. rits/zai-org/glm-5-3 is the built-in default. Set default_model in the config file to one of the listed models, or pass one with -m.
```

A hint is given for three failures: a 404 from the gateway, a key the gateway
refused (401 or 403), and a gateway that did not answer. `map` gives one hint
for the run, and only when every failed item failed in the same one of those
ways. Other failures get no hint.

## Model selection

**Free models** (zero usage cost):
- `rits/zai-org/glm-5-3` (1M context)
- `rits/deepseek-ai/DeepSeek-V4.1-Flash-1017`

**Budget-consuming models**:
- `claude-*` family
- `gpt-*` family
- `gemini-*` family

For a second opinion on work done by a Claude model, pick a different family. Shared training lineage means shared blind spots.

## Reasoning costs output budget

**This is the most important operational note.** Reasoning tokens come out of `max_tokens`, so on the hosted models reasoning can consume the entire budget and return zero text with HTTP 200.

Hosted `rits/*` models default to `--thinking off` for this reason. Frontier models (`gpt-*`, `claude-*`, `gemini-*`) are left to the provider's default, since they manage their own reasoning budgets and have not shown this behavior.

Measured on a 45 KB prompt with `rits/*` models:
- With `--thinking on`: GLM returned a 504 at 300s; DeepSeek produced 32,768 tokens of invisible reasoning and zero text.
- With `--thinking off`: GLM returned 8,258 chars in 35.7s; DeepSeek returned 12,587 chars in 18.6s.

## Unencodable model output

Lone surrogates (U+D800 to U+DFFF) are the only codepoints UTF-8 cannot encode, and
a model can emit one: it travels as a plain ASCII `\ud800` escape in the JSON body,
so it survives transport intact and only fails at the point of writing the response
to disk.

Such characters are replaced with U+FFFD at parse time, before anything tries
to write them. The replacement is never silent: `ask` prints a warning line and
reports `replaced` under `--json`, and `map` records a count on that item's row in
`results.jsonl`.

A repaired item still counts as a success and its output is kept, but a repaired
row on its own does **not** qualify the item for `--resume` skipping. If the same
item also has an earlier clean `ok` row in `results.jsonl`, that row still makes
it skippable. The saved text differs from what the model sent, so treating
it as finished would mean a rerun could never obtain a clean version. Retrying it
costs a request, which `--token-budget` can bound.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | Error (includes usage errors like invalid flags, and a `map` whose `results.jsonl` could not be written) |
| 2 | Partial failure (some items failed in a map run) |
| 3 | Run stopped early: circuit breaker tripped, or token budget spent |
| 130 | Stopped by SIGINT (Ctrl-C), as a shell reports it |
| 143 | Stopped by SIGTERM, as a shell reports it |

Usage errors (invalid flags, missing required arguments) exit 1, so exit code 2 unambiguously means partial failure.

An interrupted `ask` or `map` ends by the signal that stopped it, after it has
printed its receipt or error, so the caller sees how it stopped. A shell shows
128 plus the signal number; a program that starts enmaas sees the signal itself.
See [Runs that stop early](#runs-that-stop-early).

On exit code 3 from `map`, re-run with `--resume` to skip completed items. If the stop was a per-run `--token-budget`, raise it on the resumed command. If it was the rolling `[budget]` in the config, which can also stop `ask`, raise the ceiling in the config or wait for the window to move; `--resume` alone will stop again immediately.

## JSON output

With `--json`, `ask` and `map` print exactly one JSON object on stdout: the
command's result, a budget refusal, or an error. Warnings still go to stderr.
No traceback is printed unless `ENMAAS_DEBUG=1` is set (see
[Errors](#errors)).

This does not hold in two known cases. An argument error, such as an unknown
flag, prints plain text on stderr and nothing on stdout. A config file that is
not valid UTF-8 prints a Python traceback on stderr and nothing on stdout, with
or without `--json`. Both exit 1. They are listed under
[Known limits](../CHANGELOG.md#known-limits) in the changelog.

### The `ask` object

| Field | Type | Meaning |
|---|---|---|
| `status` | string | `ok`, or `error` when the request or the answer failed |
| `model` | string | The model called |
| `dialect` | string | `openai` or `anthropic` |
| `path` | string or null | The answer file, or null when no answer was saved |
| `tokens` | object | Token counts the reply reported |
| `tokens.input` | integer or null | Input tokens, cached ones included; null when not reported |
| `tokens.cached` | integer or null | Input tokens read from a cache |
| `tokens.output` | integer or null | Output tokens, reasoning included |
| `tokens.reasoning` | integer or null | Reasoning tokens, when the reply reports them |
| `elapsed` | number | Seconds from the request to the result |
| `replaced` | integer | Characters that could not be encoded and became U+FFFD |
| `error` | string or null | Why it failed, with the key removed; null on success |

### The `ask` object under `--role`

With `--role`, the `ask` object holds every field above and these. `model`,
`dialect`, `tokens` and `elapsed` describe the model in `rung`. A budget refusal
between two models prints [the refusal object](#the-refusal-object) instead.

| Field | Type | Meaning |
|---|---|---|
| `role` | string | The role that ran |
| `rung` | integer | The place in the role's ladder of the model this object reports, from 1 |
| `rungs` | integer | How many models the role's ladder holds |
| `attempts` | list | One entry per model in the ladder that was tried or skipped. Skipped models come first, then the tried ones in order |
| `attempts[].rung` | integer | The model's place in the ladder, from 1 |
| `attempts[].model` | string | The model id |
| `attempts[].outcome` | string | `ok`, `skipped-paid` for a model that was not used because it is not known to be free, or the name of the failure |

### The `map` object

| Field | Type | Meaning |
|---|---|---|
| `status` | string | `ok`, `partial` when some items failed, or `aborted` when the run stopped early |
| `model` | string or null | The model called. Null with `--role`, which has several |
| `batch` | integer | Items per request, after the default was applied |
| `defaulted` | object | Which choices the CLI made for you |
| `defaulted.model` | boolean | The model came from `default_model` in the config |
| `defaulted.batch` | boolean | The batch size came from the template |
| `abort_reason` | string or null | `breaker`, `budget`, `interrupted` or `index` when the run stopped early |
| `total` | integer | Items in the items file |
| `ok` | integer | Items answered |
| `failed` | integer | Items that failed |
| `internal_errors` | integer | Failed items that hit an error inside enmaas, already in `failed`; please report them |
| `skipped` | integer | Items `--resume` skipped |
| `attempted` | integer | Items sent in this run |
| `outdir` | string | The output directory |
| `index` | string | The path of `results.jsonl` |
| `tokens` | object | Token counts from the replies of this run |
| `tokens.input` | integer | Input tokens |
| `tokens.output` | integer | Output tokens |
| `elapsed` | number | Seconds the run took |
| `budget` | object | Both token ceilings and which one stopped the run |
| `budget.per_run` | object or null | The `--token-budget` ceiling; null without the flag |
| `budget.per_run.ceiling` | integer | The `--token-budget` value |
| `budget.per_run.spent` | integer | Metered tokens of the whole job, resumes included |
| `budget.rolling` | object or null | The `[budget]` ceiling in the config; null without it |
| `budget.rolling.ceiling` | integer | The `tokens` value |
| `budget.rolling.spent` | integer | Metered tokens in the window, this run included |
| `budget.tripped` | string or null | `per_run` or `rolling` when a ceiling stopped the run |
| `failures` | list | The first 20 failed items |
| `failures[].id` | string | The item id |
| `failures[].error` | string | At most 200 characters of the error, with the key removed; a crossing redaction marker is omitted whole |
| `failures_truncated` | boolean | True when more than 20 items failed |
| `error` | string or null | Why the index could not be written, when `abort_reason` is `index` |

`results.jsonl` keeps every failure message whole. The skill gives commands
that count the failures and list them from it.

Diagnostic redaction covers raw keys and equivalent single-layer JSON string escapes. It has a fixed work limit. If safe redaction reaches that limit, the entire diagnostic becomes `[diagnostic omitted: safe redaction work limit]`, including in the index. This does not change which keys are accepted or alter saved answers.

### A hint

When a failed `ask` or `map` has a [hint](#another-gateway), its object holds
one more field. The field is absent when there is no hint.

| Field | Type | Meaning |
|---|---|---|
| `hint` | string | What to change, for a 404, a refused key or a gateway that did not answer |

### The `map` object under `--role`

With `--role`, the `map` object holds every field above and these. `model` is
null, because a role has several: each one is in `attempts`.

| Field | Type | Meaning |
|---|---|---|
| `role` | string | The role that ran |
| `rungs` | integer | How many models the role's ladder holds |
| `attempts` | list | One entry per model in the ladder, in ladder order |
| `attempts[].rung` | integer | The model's place in the ladder, from 1 |
| `attempts[].model` | string | The model id |
| `attempts[].outcome` | string | `ok` when every item it was sent passed, `partial` when some failed, `failed` when all failed, `not-used` when the run sent it nothing or stopped before it replied, `skipped-paid` when it was not used because it is not known to be free |
| `attempts[].items` | integer | Items the model was sent, each counted once |
| `attempts[].ok` | integer | Of those, the items whose last result on this model passed |
| `attempts[].failed` | integer | Of those, the items whose last result on this model failed |
| `attempts[].failure_kinds` | list | The failures of this model's failed items, by name |
| `attempts[].failure_kinds[].kind` | string | The name of the failure |
| `attempts[].failure_kinds[].count` | integer | How many items ended this model with it |

### The refusal object

`ask` and `map` print this when a rolling `[budget]` refuses the command before
any request, and exit 3.

| Field | Type | Meaning |
|---|---|---|
| `status` | string | `refused` |
| `abort_reason` | string | `budget` |
| `budget` | object | The ceiling that refused the command |
| `budget.per_run` | null | Always null: no run started |
| `budget.rolling` | object | The `[budget]` ceiling in the config |
| `budget.rolling.ceiling` | integer | The `tokens` value |
| `budget.rolling.spent` | integer | Metered tokens in the window, open runs included |
| `budget.tripped` | string | `rolling` |
| `error` | string | Why the command refused |

### The error object

`ask`, `map` and `models` print this when the command ends on an error before it
has a result, and exit 1: a missing gateway URL or key, a malformed `[budget]`
table, a bad items file, template, attachment, prompt or schema, a model whose
dialect is unknown, an index that is refused, a failed or malformed model
catalog, an interrupt before the result, or an error inside enmaas.

| Field | Type | Meaning |
|---|---|---|
| `status` | string | `error` |
| `error` | string | What went wrong |

### The `doctor` object

`doctor --json` prints one object.

| Field | Type | Meaning |
|---|---|---|
| `status` | string | `fail` when any check failed, otherwise `ok` |
| `problems` | integer | How many checks failed |
| `warnings` | integer | How many checks gave a warning |
| `checks` | list | Every check, in the order the text report lists them |
| `checks[].name` | string | The check, as in the first column of the text report |
| `checks[].status` | string | `ok`, `warn`, `fail`, or `skip` for a check that did not apply |
| `checks[].detail` | string | What was found |
| `checks[].fix` | string or null | What to do about it, when there is one clear fix |

### The `models` list

`models --json` prints a list, one entry per model, sorted by id.

| Field | Type | Meaning |
|---|---|---|
| `[].id` | string | The model id, with any copy of the key replaced by `***REDACTED***`, as in the text list |
| `[].dialects` | list of strings | The catalogs that list it: `anthropic`, `openai` or both |

### The `routes` list

`routes --json` prints a list, one entry per role, sorted by role name. A role
that the outcomes log holds but the table does not comes after those, also
sorted by name.

| Field | Type | Meaning |
|---|---|---|
| `[].role` | string | The role name |
| `[].source` | string | `packaged` for the table shipped with enmaas, `config` for the `[routes]` table, `outcomes-log` for a role that only the outcomes log holds |
| `[].ladder` | list of strings | The model ids, cheapest first. Empty for an `outcomes-log` role |
| `[].pinned` | boolean | True when the ladder holds one model |
| `[].require` | list of strings | The content checks the role requires: `schema`, `max-chars`, `anchor` |
| `[].evidence` | string | The measurement behind the entry, empty when none is given |
| `[].observed` | list | What the outcomes log holds for the role, one entry per model: the ladder's models first, in ladder order, then any other by name. Empty when the role has not run |
| `[].observed[].model` | string | The model id |
| `[].observed[].rung` | integer or null | The model's place in the ladder now, from 1. Null when the ladder does not hold it |
| `[].observed[].tried` | integer | Answers the model was asked for: one per `ask`, one per item of a `map` run |
| `[].observed[].passed` | integer | Of those, the answers that passed their checks |
| `[].observed[].failed` | integer | Of those, the answers that failed |
| `[].observed[].failure_kinds` | list | The failed answers by the name of the failure |
| `[].observed[].failure_kinds[].kind` | string | The name of the failure |
| `[].observed[].failure_kinds[].count` | integer | How many answers ended with it |

### Errors

Without `--json`, an error is one line on stderr starting `error: `. With
`--json` it is the error object above. The text has the key removed and is
printed on one line; an error that escaped the command is also cut to 200
characters. A catalog that is not a JSON object with a `data` list of objects
with a string `id` is reported by what is wrong, never by its content.

An error inside enmaas that no handler expected is reported as
`internal error (<class> at <file>:<line>)`. It never shows the error's text,
which could quote a reply or a prompt. Set `ENMAAS_DEBUG=1` to also print the
traceback to stderr, with the key removed. The traceback can hold the error's
text, so share it with care.

## Circuit breaker

The circuit breaker aborts a bulk map run on:
- 6 consecutive failures, or
- More than 50% failures in a full 20-item window

Whichever comes first. In a batched run the counts are updated after each
group is recorded, so a streak of failures inside one group is judged together
with that group's successes. This catches a run that is failing. It does nothing
for a run where every call succeeds and the spend is the problem; that is what
the token budget below is for.

## Token budget

`--token-budget N` stops a map run once it has spent N metered tokens, exiting 3
the way a tripped circuit breaker does.

**Metered means uncached input plus output.** Cached input is excluded, so
batching helps a run go further under the same ceiling. Cache writes are charged,
because writing a cache entry is real work. Reasoning is charged too, but it needs
no separate term: it is already inside the output count on both dialects.

**It stops scheduling new requests and lets in-flight ones finish.** At `--concurrency N`, up to
N-1 further requests are already in flight and will finish. With `--batch`, those
are N-1 further groups, which can be a lot of tokens. There is no fixed token
bound without bounding request size.

**The ceiling belongs to the whole job across resumes.** Every request appends a
`{"type": "request", "charge": N, "items": K, "run": "<run id>"}` row to
`results.jsonl`, and a resumed run adds up every charge row, whichever run wrote
it, before spending anything. So `--resume` on its own re-trips immediately.
The `run` field is the id of the run's open-run record (see
[Runs that stop early](#runs-that-stop-early)). It is absent when no record was
written, for example with `ENMAAS_NO_USAGE_LOG` set. A charge is written capped
at 10^18 tokens, and a row with a larger charge is not counted. To carry on,
raise the ceiling deliberately:

```bash
enmaas map --items items.jsonl --template template.txt --outdir out --token-budget 2000000 --resume
```

That is the intended friction. A budget that reset on every invocation could be
bypassed by pressing up-arrow and Enter.

**What it does not catch.** `call` retries internally, and a non-200 response
carries no usage for the client to read, so tokens burned by an attempt that
failed in transport are invisible here. That spend cannot be known from this side.

## Configuration

Config file at `~/.config/enmaas/config.toml`. `base_url` is required; everything else is optional. `install.sh --gateway URL` writes `base_url` for you.

```toml
base_url = "https://GATEWAY-HOST"   # required; your organization gives you this
key_file = "/home/you/.secrets/enmaas"   # optional; only when the key is not at ~/.secrets/enmaas
default_model = "rits/zai-org/glm-5-3"
concurrency = 4
timeout = 280

[dialect_overrides]
"rits/zai-org/glm-5-3" = "anthropic"
```

`base_url` has no default: it must be set here or in `ENMAAS_BASE_URL`, which wins when both are set. It must use `https://`; `http://` is accepted only for `localhost`, `127.0.0.0/8` and `::1`. `models`, `ask` and `map` exit 1 with a message naming the fix when neither is set; the local commands do not need it. `key_file` may name the key file when it is somewhere other than `~/.secrets/enmaas`. The other fields shown are the defaults except `dialect_overrides`.

A gateway on `localhost` or a loopback address is always reached directly. enmaas
ignores `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` and their lower-case forms for it,
because a proxy would receive the key, and plain `http://` is allowed only for
such a host. TLS settings such as `SSL_CERT_FILE` and `SSL_CERT_DIR` still apply.
Any other gateway uses the proxy variables as usual.

`default_dialect` (`"openai"` or `"anthropic"`) is the dialect for a model whose
name does not say which one it speaks. enmaas knows the dialect of names that
start with `claude-`, `gpt-`, `gemini-`, `codex-` and `rits/`. A gateway whose
models have other names needs this key, or every call needs `--dialect`. It
never changes how a model with a known name is sent. A value that is not a
dialect is ignored with a warning. See [Another gateway](#another-gateway).

The `dialect_overrides` table maps model names to dialect strings (`"anthropic"` or `"openai"`). An explicit `--dialect` flag on the command line takes precedence. Invalid dialect values are ignored with a warning.

### Prices

```toml
[prices."gpt-6-sol"]
input = 1.25
output = 10.0

[prices."gemini-"]
input = 2.0
output = 8.0
```

Rates are USD per million tokens. A key is an exact model id or a prefix covering
a family; an exact id wins. Both `input` and `output` are required and must be
non-negative numbers. A malformed entry is reported as a warning and skipped, so a
model never looks free by accident. `rits/*` models are known to be free without
an entry, and that built-in rate also beats a prefix entry: to price a `rits/*`
model, name its exact id. The gateway publishes no prices, so these can only come
from whoever knows what the account is charged.

### Routes

```toml
[routes.extract]
ladder = ["rits/deepseek-ai/DeepSeek-V4.1-Flash-1017", "rits/zai-org/glm-5-3"]
require = ["schema"]
evidence = "where the measurement is recorded"
```

Each `[routes.NAME]` table defines one role. A role with the name of a shipped
role replaces it whole: no field is taken from the shipped entry. Any other name
adds a role. Run `enmaas routes` to see the result.

- `ladder` (required): a list of one or more model ids, cheapest first. No id
  may appear twice.
- `require` (optional): the content checks a caller must supply for this role.
  The names are `schema`, `max-chars` and `anchor`.
- `evidence` (optional): free text that says which measurement put the entry
  there.

A role name uses lower-case letters, digits and single hyphens.

A ladder with more than one model must name at least one check in `require`.
Moving to another model only helps where a bad answer can be detected. Without
a content check, a wrong answer that is well formed is accepted from the first
model, and the later models are never used. For work where a wrong answer looks
like a right one, give the role one model.

**A malformed `[routes]` table is an error**, as a malformed `[budget]` table
is. Every command that reads the config exits 1 and names the problem. A role
that was dropped with a warning would send work to a model nobody chose.

`ask --role` and `map --role` run a role and refuse to start without the checks
in its `require`. See [Roles](#roles).

### Rolling token budget

```toml
[budget]
window_days = 30
tokens = 50_000_000
```

With this set, `ask` and `map` refuse to start once the usage ledger shows at
least `tokens` metered tokens inside the last `window_days` days, exiting 3. A map
run that crosses the ceiling partway through stops there rather than waiting to be
caught next time. The window matches `enmaas usage --since DAYS`. Enforcement adds up the
`charge` recorded per request, which covers every request the gateway metered,
including one that returned no text and one whose answer later failed
validation.

This lives in configuration on purpose: a standing policy you have to
remember to type on every command is no guard at all. For a one-off run against different settings, the
global `--config PATH` already exists.

**A malformed `[budget]` table is an error.** Every other key in
this file except `[routes]` degrades to its default; this one does not. A half-written budget is a
request for enforcement that cannot be honoured, and warning while running
uncapped would be the same false assurance as a flag that silently does nothing.
Both keys are required, a typo in a key name is rejected, and values must be
positive integers.

A config file that exists but cannot be parsed at all is also fatal, for the same
reason: falling back to defaults would drop a configured `[budget]` along with
everything else, so a stray typo anywhere in the file would run uncapped.

For the same reason the command refuses to start when a budget is configured and
the ledger cannot be read, when the open-run records cannot all be read, or when
`ENMAAS_NO_USAGE_LOG` disables recording. A refusal over the ledger names it and
lists up to five problems, each as a line number and a fixed reason such as
`bad count` or `not JSON`, then how many more there are. The whole message is
then cut to 200 characters, so it shows as many problems as fit, and a long
ledger path leaves room for fewer. It never shows a value
from the ledger. A ledger path that is a link, a FIFO or anything else that is
not a regular file is one problem, `<path> is not a regular file`, and nothing
waits on it.

With a budget configured, `ask` and `map` also prove the ledger can be written
before they send anything. They prove three things: the ledger opens for append
(it and the state directory are created when missing), the state directory has
room for a row, and the process file size limit lets the ledger grow by one.
For the room, they write 64 KiB to a new hidden file in the state directory and
remove it again. When any of that fails, for example because the state
directory or the ledger is read-only, the disk is full, or the ledger is at the
size limit, the command sends no request and exits 1 with `the usage ledger <path> cannot be written, so the token budget
cannot be tracked; fix it or remove the [budget] table from the config`, or with
`--json` the error object. Without that check, each run would spend, fail to
record it, and let the next run start from zero again. The check cannot see
the future: room can still run out while the request is in flight, and then the
write fails and the command warns. With
`ENMAAS_NO_USAGE_LOG` set the earlier refusal applies: the command exits 3 and
says the ledger is disabled. Without a budget, a ledger that cannot be written
never stops a command. A refusal over the open-run records names `open-runs.jsonl`:
run the command again, or delete that file if you did not create it. A
write failure after the run has finished is different: the tokens are already
spent, so the command prints a warning and that spend goes uncounted. An unreadable ledger looks exactly like one showing zero spend. With no
budget configured the ledger is never consulted for enforcement at all, so a
damaged one does not stop work; `enmaas usage` keeps reporting what it can from
the rows it understands.

If a run finishes but its usage cannot be written back, and a budget is
configured, it prints a second warning after the one every failed write prints
(see [Usage ledger](#usage-ledger)). That spend will not count against the
ceiling, so the ceiling has quietly stopped tracking.

**Not an enforcement boundary for runs side by side.** Each run reads the ledger
at startup and writes its event at the end. The check also adds what every `map`
run with an open-run record still present has charged so far, read from its
index (see [Runs that stop early](#runs-that-stop-early)). That covers runs in
progress and dead runs the command could not settle, for example because another
process held the record lock. The records are read before the
ledger, so a run that ends between the two reads is counted twice for that one
check, never zero times. When open runs add to the spend, the refusal says how
much and names `open-runs.jsonl`, so you can find a record that should not be
there. That narrows the gap but does not close it. Two runs started together against 9,000,000 spent of a 10,000,000
ceiling each see the other at zero, each believe 1,000,000 remains, and together
can spend 2,000,000. This is a guard against your own drift over time.
Enforcing a ceiling across concurrent use needs a server-side budget, which a
client cannot provide.

## Usage ledger

Every `ask` and `map` call appends one line to
`~/.local/state/enmaas/runs/usage.jsonl` (or `$XDG_STATE_HOME/enmaas/runs/usage.jsonl`).
The ledger holds metadata only: model, dialect, token counts, elapsed time and
status. `ask` and `map` never write prompts, responses, file paths or error
messages to it. `enmaas record` stores the `--command` and `--error-kind` values
you give it as they are, so keep those to tool and class names and the ledger
stays safe to share with a colleague.

```bash
enmaas usage                # all time
enmaas usage --since 7      # last 7 days
enmaas usage --json         # machine-readable
```

The summary shows totals and breakdowns by model and by command. Models with a
`[prices.*]` entry in the config are priced; `rits/*` models are known to be free;
anything else is reported as unpriced.

Every row is checked field by field. A count or charge must be an integer from 0
to 10^18, the elapsed time a finite number of zero or more, and the model,
command, dialect, status and error kind text of at most 1,024 characters.
`enmaas` writes its own rows inside those limits: counts and charges are capped at 10^18
and text is cut to 1,024 characters. A row that fails a check is treated as
damaged: `enmaas usage` skips it and warns how many rows it skipped (with `--json`
the count is also in `skipped_rows`), and a budget check refuses until it is
fixed. Model and command names from the ledger are printed on one line, with
characters that cannot be printed replaced.

Set `ENMAAS_NO_USAGE_LOG=1` to turn recording off. Without a `[budget]`, a
ledger that cannot be written never stops your command. With a `[budget]`
configured, the command refuses to start when the ledger cannot be read or
written or recording is disabled, because it cannot know what has been spent.
Whenever `ask`, `map` or `enmaas record` tries to write a row and fails, it
prints one line on stderr, budget or not: `warning: usage was not recorded:
<reason>`. For a path that is not a regular file the reason is `<path> is not a
regular file`; for any other failure it is the error class name, such as
`PermissionError`. The exit code does not change, and `--json` output on stdout
does not change. With a budget configured, a second line says the run will not
count against the ceiling. With `ENMAAS_NO_USAGE_LOG` set no write is tried, so
nothing is printed.

**The ledger file.** When any command creates the state directory, it gets mode
0700, and a new ledger gets mode 0600. A state directory that already exists,
and that you own, loses its group and other access when any enmaas command
starts, also one that opens no file in it, such as `models`, `inspect` or
`allow-read`. A command line that only prints help or the version, or that is
refused for its arguments, changes nothing. A ledger that already exists, and
that you own, loses its group and other access when a command opens it, so
`enmaas usage` alone is enough for both. The setuid, setgid and sticky bits are
removed in the same change. A directory or a file with no group or other access
is left as it is, and owner permissions are never added. If you gave a group
access to the state directory or the ledger on purpose, enmaas removes it
again: from the directory on each command, and from the ledger each time a
command opens it. A ledger with more than one hard link is not changed, because
the change would reach its other names. A state directory reached through a
symbolic link at its last component is not changed; run `chmod 700` on the
target yourself. A state directory you cannot open for reading is not changed
either. Nothing is printed, and a mode that cannot be changed does not stop the
command. The ledger is opened without following a symbolic link
and without blocking, and only a regular file is read or written. A link or a
FIFO at the ledger path is never written through: the command prints
`warning: usage was not recorded: <path> is not a regular file` and goes on. `enmaas usage` over such a path prints `warning: <path> is not a
regular file, so no usage was read from it`, reports no calls, and exits 0.

### Runs that stop early

A `map` run writes its ledger event when it ends. So that a run which never
reaches its end is still counted, it also keeps an open-run record.

**The open-run record.** When `map` starts, it adds one line to
`open-runs.jsonl` in the same directory as `usage.jsonl`. The line holds a random
run id, the absolute path of the output directory, the size in bytes of its
`results.jsonl` at the start, the start time, the process id, the model and the
dialect. It holds no prompt, answer or key. When any command creates that
directory, it gets mode 0700; a directory that already exists is made private as
described under the ledger file. The
file is created with mode 0600, and every change to it
holds a lock on `open-runs.lock` beside it; the lock file stays there. A record
file or a lock file that already exists, and that you own, loses its group and
other access when a command opens it, by the rules given under the ledger file.
The line
is removed after the run's ledger event is written, and the file is removed when
no line is left. When the ledger event could not be written, the line stays, and
a later command charges the run once the ledger can be written. The record is
kept apart from the ledger because it must be removed once the run ends, and the
ledger only grows. `ENMAAS_NO_USAGE_LOG` turns the records off with the ledger.
If the record cannot be written, `map` warns that a kill would leave its spend
uncounted, and runs anyway.

**Every record is checked before it is used.** The record file and the lock file
must belong to you. A line is skipped when a field has the wrong type, when the
model is not 1 to 1,024 printable characters, or when the start time is more
than five minutes in the future. A file larger than 1 MiB or holding more than
256 records is ignored as a whole, with a warning that names it; delete it if you
did not create it. A new `map` that cannot add its record to such a file warns
with the file's name and the reason. With a `[budget]` configured, a record file
that cannot be read makes the budget check refuse. A record that cannot be
handled is dropped with a warning that names only the kind of error, and its
spend is not counted. The lock is held only to load and rewrite the record file,
never while an index is read, and is waited for at most five seconds. After that
the command goes on without it: no record is settled, a new `map` warns that its
record could not be written, and a run that is ending leaves its record for the
next command. The budget check still counts every record it finds. Nothing read
from a record or an index is printed; only the model and dialect of a record
reach the ledger.

**Killed.** A run that is killed (for example by SIGKILL, a crash or a lost
machine) leaves its record behind. So does a run that stops on an error before
it writes its event. The next `ask` or `map` checks each record. When its process
is gone, or the record is more than 48 hours old, it adds up the charge rows in
`results.jsonl` that carry that run's id in their `run` field and come after its
starting size, writes one ledger event with `error_kind` `Killed` and that
charge, and removes the record. Rows of other runs on the same directory, such
as the run a `--resume` continues or a run started beside it, are not counted.
The token counts of that event are empty, because only the charge rows survive.
The event carries the time it was settled, not the time of the run, so its
charge falls in the rolling window as of that later command. The age limit
exists because a process id can be reused, which would keep a record alive
forever.

The indexes are read as a stream, at most 64 MiB in each pass for all records
together. A command makes two passes, one to settle dead runs and one for the
budget check, so it reads at most 128 MiB. Records are read smallest index
first. A line counts only when it is a whole charge row exactly as `map`
writes it, with the record's run id in its `run` field. No line is parsed as
JSON, so a line of any other shape costs nothing beyond the read, and a planted
line can only add spend. When a record's index does not fit
in what is left of the 64 MiB, settling it waits for the next command, and with
a `[budget]` configured the budget check refuses for that command. A record that
has the whole 64 MiB and still does not reach the end is settled, and counted by
the budget check, with what was read. Settle also removes temporary record files left in the state
directory for more than an hour.

**Interrupted.** The first SIGINT (Ctrl-C) or SIGTERM stops a `map` run. Rows
already written are complete, and the run writes its ledger event with
`error_kind` `Interrupted` and the charge of those rows. It removes its record
and prints its receipt, headed `enmaas map interrupted`, or with `--json` an
object with `status` `aborted` and `abort_reason` `interrupted`. Then it ends by
the same signal: 130 or 143 in a shell. Re-run with `--resume` to finish.

A second SIGINT or SIGTERM ends the process at once, even while it waits on a
file or a lock. A `map` record that is still there is then charged by the next
command from its rows, as `Killed`. A signal that is ignored when enmaas starts,
as in a background job started with SIGINT ignored, stays ignored.

An `ask` stopped while its request is in flight records nothing: no reply had
arrived, so there is no usage to record. It prints `error: interrupted`, or with
`--json` an object with `status` `error` and `error` `interrupted`, and ends by
the signal. A reply that had arrived is recorded: the ledger event is written
before the result is printed, and from then on the signal changes nothing.

A signal that arrives after a command has written its ledger event and started
to print its result changes nothing, including the exit status. The output and
the ledger stay as they are, and the command exits with its own code. The
installed `enmaas` command ignores SIGINT and SIGTERM from the moment the command
ends until the process exits, so a late signal cannot end it by its default
action or print a traceback.

**Index write failures.** `map` refuses to start when `results.jsonl` is a link,
is not a regular file, or belongs to another user. It exits 1 with an error, or
with `--json` the error object. When a write to it fails
during the run, for example because a FIFO was put in its place, the run sends
no further requests and ends in order. It exits 1, writes its ledger event with
`error_kind` `IndexWriteError` and every charge that was billed, removes its
record, and prints a receipt headed `enmaas map stopped: the index could not be
written` with an `error` line, or with `--json` an object with `status`
`aborted`, `abort_reason` `index` and the error in `error`.

**When spend is counted twice.** Each of these counts a run twice, once:

- A stop that lands between the ledger write and the record removal, either in
  the run itself or while a later command settles the record.
- A run that ends while another process holds the record lock for more than
  five seconds. Its record stays after its own event, and the next command
  settles it as `Killed`.
- A run still alive after 48 hours. The next command settles it as `Killed`, and
  the run writes its own event when it ends.
- A run in another container or on another host that shares the state
  directory. Its process cannot be seen from here, so it looks dead and is
  settled while it runs.

Counting too much is the safe side for a budget. The other order of the ledger
write and the record removal could lose the spend instead.

**When spend is undercounted.**

- A killed run whose `results.jsonl` grew by more than 64 MiB after it started.
  The rest is not read.
- An output directory that was deleted or replaced, or whose `results.jsonl` was,
  before the next command. Its rows are gone.
- A request in flight when the run stopped. No reply arrived, so its cost is not
  known, though the gateway may still bill it.
- A dead run whose `results.jsonl` cannot be opened, for example because of its
  permissions. Its record is kept and each command tries again, and with a
  `[budget]` configured the budget check refuses meanwhile. Once the record is
  48 hours old it is dropped with a warning, and that spend is not counted.

### Counting work this CLI did not do

The ledger only sees calls made through this CLI. If another tool talks to the
gateway directly, record the run when it finishes so `usage` stays honest:

```bash
enmaas record --model rits/zai-org/glm-5-3 --command bug-hunt \
  --input 1067793 --output 49242 --elapsed 612
```

`--command` names whatever did the work. `record` refuses a negative count, a
count above 10^12, and an `--elapsed` that is negative or not a finite number.
The ledger caps what it stores at 10^18 per count and cuts text to 1,024
characters. Add `--cached` and `--reasoning` when
you have them, `--dialect anthropic` when the call used that API shape (the
default is `openai`), and `--status error --error-kind GatewayError` for a run
that failed.

## Output protection

`ask` and `map` mark every answer file they are about to write, before the model
request, by writing a record under a hidden `.enmaas-output` directory next to
it. The guard installed by `install.sh` reads those records and denies an
assistant's ordinary attempts to read the file: the hosts' file tools and the
common shell readers. Its checks have a time budget of three seconds, and it
denies a search it cannot finish checking in that time. A very long command, of
several hundred kilobytes, can still take it longer than the budget, and its
answer can then come after the 5 second hook timeout that both hosts are given.
On Claude Code it is registered with `onFailure: "block"`, so a hook that fails
or times out blocks the call. What Codex does in that case is not confirmed.
The guard is for accidental reads;
an assistant that writes its own program to open the file is outside its scope. `enmaas inspect PATH` is the sanctioned
preview and `enmaas allow-read PATH`, run by a person, is the sanctioned
exception. Full coverage rules, resume behaviour and troubleshooting are in
[output protection](../skills/enmaas/references/output-protection.md).

`map` never writes `results.jsonl` through a symbolic link. When that path in
the output directory is a link or anything other than a regular file, `map`
stops with an error before it sends any request. A new `results.jsonl` gets
mode 0600, because it names every item and what each request cost; one that
already exists, and that you own, loses its group and other access when `map`
next runs on that directory, unless it has more than one hard link. The output
directory keeps its mode.
