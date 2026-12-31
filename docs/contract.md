---
title: The --json contract
description: The JSON envelope every facet command prints, its error codes and exit statuses.
order: 3
---

# The `--json` contract

Add `--json` to any `facet` command for machine-readable output:

```console
$ facet list --json
{"contract":1,"data":{"available":{"capabilities":"…","facets":"…","packages":"…"},"packages":[],"registry":{"path":"…"}},"facet":"0.1.0b3","ok":true}
```

The envelope is one line: no space after commas or colons, no indentation, one trailing newline. Non-ASCII text is written as it is.

The keys above are the examples, not the whole `data`: `facet describe`
adds `i18n` (localized summaries keyed by language tag, `{}` when none),
`piece_example` (the capability's first bundled example piece as TOML
text, or a synthetic minimal piece when it ships none), `example_path`
(that example's path relative to the package directory, `null` when the
text is synthetic), `secrets` (one `{name, description, required, set}`
row per credential the package declares — never a value) and
`preview_tool` (the capability's gallery tool as `{label, accepts}` —
`accepts` lists the asset kinds or file suffixes such as `.txt` it opens —
or `null` when it declares none), and `facet list
--available` adds a `facets` map with each facet's `label` and `i18n` when
`index.toml` declares them. Both are additive, so no consumer written
against this version needs to change. A capability may also declare `task`
(one id from core's closed task list), `recommended` (the machine tiers it is
the pick for: `no-gpu`, `gpu-8`, `gpu-24`), `when` (one sentence on choosing
it over its task siblings) and `timing` (measured durations, with per-language
variants beside the summary); each appears on `facet list --available` rows
and `facet describe` only when declared.

A pull whose package ships a model with terms reports the flows that stay
locked until the owner accepts: `data.locked_flows` on a single-package
pull, and `locked_flows` on every `data.plan` row of a planned pull. Each
entry names the locked `capability` (plus `flow` when the capability maps
flows to models: one row per locked flow, free flows omitted) and, per
locking model, its `id`, `spdx`, `terms_url`, `commercial_cap` (the
manifest's commercial cap, `""` when the manifest declares none) and the
exact `facet license accept <model>` `command` that unlocks it. A pulled
model that stays locked carries `"status": "locked"` with the same
`command` in its `models` record; `downloaded` and `present` keep their
meaning. Every `data.plan` row carries `commercial_caps`: `{id, commercial_cap,
state}` for each model that declares a cap, `state` one of `locked`,
`accepted` or `free`. A `facet run --dry-run` carries the same list for the
models it gates, in `data.commercial_caps`. The error envelope keeps its shape: a refused run still fails with
`license_not_accepted` (exit 4), the model, its terms URL and the accept
command, and each model in its details also carries `commercial_cap`.

Every `facet pull` result (the planned pull, `--plan` included, and the
single-package pull) carries `data.registry: {"commit": "<full commit>",
"fetched": "<YYYY-MM-DD>"}`: the registry snapshot the plan read, and the UTC
date its file was last written. The key is omitted when no snapshot is
recorded, such as with `FACET_REGISTRY` set. Additive, so no consumer needs
to change.

An experimental package carries `"experimental": true` on its row: the
`facet pull` plan, installed and skipped entries (and single-package pull
`data`), `facet list` rows, `facet describe`, the skill state (core facet
rows and package state), and `facet doctor` package sections. The key is
omitted when the package is not experimental, so existing consumers keep
parsing. It promises no stability guarantee: the package's verbs and output
may change between versions.

## Credentials

Credentials live in one encrypted vault, `<home>/secrets/vault.enc`. The
encryption protects against reading the vault file, copying it to another
machine or user, and backups. It does not protect against a program running
as the same user on the same machine when there is no passphrase, since that
program can derive the same key. `facet secret passphrase` sets, changes or
removes the passphrase; without a terminal the passphrase comes from
`FACET_SECRETS_PASSPHRASE`, and a vault that cannot be opened fails with
`machine_cannot` and is never overwritten.

A stored secret never appears in any output: not in `data`, not in an
error's `message`, `hint` or `details`, not in a record, a preview or a log.
Every surface reports a secret's name, its one-line description and whether
it is set — never a value. `obtain` says where to get the value, `link`
names the exact page to open for it, and `produced_by: "auth"` marks a
secret the package's `auth` verb mints; all three travel beside the
description and are `null` unless the manifest declares them. `facet secret
list` answers
`{"secrets": [{"description": "…", "link": null, "name": "app-password", "obtain": null, "package": "bluesky", "produced_by": null, "required": true, "set": true}]}`,
and `facet describe` carries the same rows under `data.secrets` for the
capability's package. `facet secret list` also answers `data.states`: one
`{"package": "bluesky", "state": "partly set", "missing": ["app-password"]}`
per package, where `state` is `set`, `partly set` or `not set` and `missing`
names the secrets still needed — every required one not stored and, while
no produced secret is stored, the produced ones too.

A `facet run` whose package declares a required secret that is not stored
fails with `machine_cannot` **before the runner starts**:
`error.message` names the missing secret or secrets, `error.hint` is the
exact `facet secret set <package> <name>` (or `facet auth <package>` when
the package provides that verb), and `error.details` carries
`{"package": "…", "missing": ["…"]}`. The runner of that package receives
its own set secrets as `FACET_SECRET_<NAME>` environment variables and no
other package's; any occurrence of one of those values in the runner's
stdout or stderr is replaced with the fixed mask `***` before facet keeps,
logs or shows it. A runner's stdout/stderr streams live to facet's stderr
while it runs (PYTHONUNBUFFERED=1); masked output stays masked.

Every runner request carries `renewals_file`: the path of a per-call, empty
file (UTF-8, one `name=value` line per renewal) where a verb may record a
refreshed secret through the runner SDK. It also carries `package`: the
manifest `name` the runner's `secret()` uses to name the exact
`facet secret set <package> <name>` command when a secret is not set
(`secret()` raises `SecretNotSet`, a `KeyError` subclass; raising it exits
`1` as `runner_failed`, while raising `ValueError` exits `2` as
`invalid_input`, both with one `error: <message>` line and no traceback). After the verb ends, by success,
failure or exception, facet stores each renewed value the package declared
(the last line wins when a name is renewed more than once),
deletes the file and its directory in every case, and masks every renewed
value the same way as a stored one — including the output tail in an error's
`details.output` and the kept log. A name the package did not declare is
skipped and reported once as a warning: in `data.warnings` on success, or in
`error.details.warnings` on failure (a failure envelope carries no `data`).
If storing a renewed secret fails, the file is deleted anyway and the error
is `machine_cannot` with the message
`the renewed secret was lost; run facet auth`.

With `--json`, stdout carries exactly one JSON document: an **envelope**
with the contract version. Progress goes to stderr, and every invocation
writes a debug log under `~/.facet/logs/<YYYY-MM-DD>/`, so stdout is safe
to parse.

## The envelope

### Success

```json
{"contract":1,"data":{"package":"ffmpeg","pulled":true,"…":"…"},"facet":"0.1.0b3","ok":true}
```

`contract` is the contract version — the source constant `CONTRACT_VERSION`,
currently `1`; it changes only on a breaking change to a `--json` output.
Within a contract version, no envelope or `data` key is ever renamed once
released: a JSON consumer written against one version keeps parsing every
later run of it. `facet` is the facet version. `data` holds the verb's
result.

### Notices

A success envelope may carry an optional top-level `notices` list. The key is
present only when the list is not empty; a consumer that does not know it
keeps working.

```json
{"contract":1,"data":{"…":"…"},"facet":"0.1.0b3","notices":[{"available":"0.2.0","installed":"0.1.0","kind":"update","package":"comfy"}],"ok":true}
```

`kind: "update"` names an installed package whose version in the registry
snapshot is newer than the one on disk; `installed` and `available` are those
two versions. The notice never changes `data`, the envelope's `ok`, or the
exit code: `facet update` pins the registry, and `facet pull --package <name>`
installs the newer version.

### Warnings

A success or failure envelope may carry an optional top-level `warnings` list.
Consuming commands stay silent about registry drift (a capability summary
over 120 characters, a key the loader does not recognise in a package
entry, capability, input or `i18n` table, or a secret whose English
`obtain` says `"Stored by facet auth login"` or `"Produced by facet auth
login"` — case-insensitive — without `produced_by = "auth"`): it changes
neither their output nor their envelope. `facet update` and `facet doctor` instead carry the
count under `data.registry_warnings` and print at most one line naming the
command that lists them. `facet registry validate` reports each case as
`file: k1, k2: problem`, grouped per file, and exits 0; with `--strict` it
reports them as errors and exits 2.

### Catalog blocked (`facet update`)

When the fetched registry's `index.toml` sets `min_facet` above the running
facet, `facet update` keeps the previous catalog and exits `0`. The success
data then carries `catalog_blocked: {"min_facet": "<version>", "facet":
"<running version>"}`, and stderr gets one line: `catalog needs facet
<version> or newer; run \`uv tool upgrade facetmedia\` to update facet`.

### Failure

```json
{"contract":1,"error":{"code":"invalid_input","details":{},"hint":null,"message":"argument VERB: invalid choice: 'nope' (choose from update, pull, list, describe, example, run, check, preview, doctor, auth, remove, clean, skill, license, config, secret, registry)"},"facet":"0.1.0b3","ok":false}
```

`code` is from the table below, `message` is one line, `hint` is an
optional fix, and `details` holds structured extras (an error list, a log
path, the known ids). A piece that fails validation carries one
`<field>: <rule>` (or `<field>: <problem>`) line per error in `hint`, so
that hint can be several lines; every other hint is one line. A value that
does not match its `pattern` carries the pattern as the rule, so it says
what the value must match:

```json
{"contract":1,"error":{"code":"invalid_input","details":{"errors":[{"field":"name","problem":"pattern","rule":"must match ^[a-z0-9-]+$"}]},"hint":"name: must match ^[a-z0-9-]+$","message":"invalid inputs for whisper.transcribe"},"facet":"0.1.0b3","ok":false}
```

Without
`--json`, a failure prints its message (and hint, when there is one) to
stderr instead of JSON; at a terminal the message is prefixed `✗ ` and the
two lines are styled, while a pipe, a log file or `NO_COLOR` gets the bare
lines. A failing `pull` or `update` also repeats the last
20 lines of its run log on stderr, then a `log: <path>` line, with or
without `--json` and `--verbose`; stdout stays a single JSON document.

A `facet run` whose asset fails verification is `ok:false` **with** both
`data` (the records, `assets` and `out_dir`) and an `error` of code
`verification_failed`: `message` is `<k> of <n> assets failed verification:
<path> (<reason>); ... Delivered to <out_dir>.` (each reason lists the
verifier when present and every recorded metric as `<metric> <measured>
(threshold <T>)`, or `<metric>=<measured>` without a threshold, falling back
to `verification failed` when no metrics are present), `details.assets` lists
the failed asset paths, `hint` is `facet check <first failed asset>`, and the
exit code is 3. The run log records one warning line per failed asset with the
same `<path> (<reason>)` detail. `facet example --run` inherits the same
envelope. So a reader of only `ok`, or only the exit code, sees the failure.

An unhealthy `facet doctor` is the one envelope that reports `ok:false`
**with** `data` and no `error`: `data.healthy` is `false`, and the exit
code is the first failing class.

### A paid run: quote and yes

A capability with `paid = true` is a file capability that spends money. Its
runner's `dry-run` verb returns `{"quote": {amount, currency, basis}}`; facet
checks all three. The quote is asked for before any spend, and the spend
itself follows only a yes.

`facet run <piece> <capability> --dry-run` prints the quote and exits `0`. It
sets `data.dry_run` to `true` and `data.quote` to the quote, and writes no
asset. A real run prints the quote first, then asks at a terminal; anything
but yes exits `0` with `data.sent` `false` and nothing spent. With `--json` or
without a terminal, a real run needs `--yes` and otherwise exits `11` with the
quote in `details.quote`. With `--yes` the run continues as a file run, and
`data.quote` stays in the envelope next to `data.assets`.

### An outward run: dry run, yes, and the receipt

A capability of kind `post` is **outward**: it sends a request out instead
of writing a file. The network may keep the post as a draft or private, and
the request cannot be undone and may cost money, so the envelope carries
four additions and nothing else changes for a file capability.

`facet run <piece> --dry-run` calls the runner's `dry-run` verb, which sends
nothing and writes nothing into the output folder. `data.dry_run` is `true`
and `data.preview` is what would be sent: one entry per post with its
`text`, `account`, `media`, `warnings` and the runner's `cost` estimate
(`null` when the network does not charge). `data.assets` is absent.

A real outward run needs `--yes`. At a terminal without it, facet shows the
dry-run preview and asks; anything but yes prints `nothing sent` and exits
`0`, as a declined `facet pull` does. With `--json` or without a terminal it
fails with `confirmation_required` (exit 11), `details.preview` carrying the
same preview. `--yes` is never implied by another flag or setting.
`data.sent` is `false` for a declined run.

Before any confirmation or runner call, a real outward run checks whether the
receipt it would write already exists in the output folder — the
**receipt-exists rule**. If it does, the run fails with `invalid_input`
(exit 2): `details.receipt` is the path, and the hint says the piece was
already sent and how to send it again on purpose (remove the receipt, or
choose another output folder with `--out`). A dry run in that situation still
prints its preview and adds a warning about the receipt. The rule applies to
outward capabilities only; other capabilities keep their behaviour.

A real outward run's envelope carries one entry in `data.assets` with
`kind: "post"`, and the receipt is that asset. `data.sent` is `true` for a
real run and absent for a dry run:

```jsonc
{
  "receipt": 1,                       // receipt format version
  "network": "bluesky",               // the network, as the runner named it
  "account": "lab.test",              // the account that sent it
  "state": "published",               // published | draft | private | scheduled | processing | unknown
  "posts": [{"id": "at://…", "url": "https://…"}],
  "target": "at://…",                  // optional: the post this post points at (a repost, quote, or reshare); omitted when the post points at nothing. posts[0].id stays the id of the sent post itself, never the target
  "caption_sha256": "…",               // optional: SHA-256 of the caption the package sent, as 64 lowercase hex characters; facet stores it and passes it to the read-back, and never computes or compares it. Omitted when the package returns none
  "warnings": ["thumbnail upload failed"], // optional: the parts of the send that failed, as the runner's post.warnings named them, with secret values masked; omitted when there are none. A re-check keeps them in data.warnings
  "sources": [                        // the assets the post carried
    {"path": "card.png", "id": "sha256:…", "generated": false}
  ],
  "cost": {"amount": "0", "currency": "USD"},   // as the runner reported it; null when free
  "ai_label": {"withheld": true, "inherited": true, "reason": "piece declares ai_generated = false"}, // optional: present only when the piece declares ai_generated = false and a source inherited generated = true; omitted otherwise
  "sent_at": "2026-11-17T19:44:03Z",  // ISO 8601, UTC
  "verified_at": "2026-11-17T19:44:03Z"         // null when unverified or still processing
}
```

The receipt's file name comes from the piece, never from the run id: the
piece `talk.toml` writes `talk.post.json` beside its other outputs (a piece
read from stdin uses the capability's short name). `sources[].generated` is
true when the source's own record lists a non-empty `provenance.models`, or
when any asset it was made from is generated (each `provenance.inputs` entry
resolved relative to the piece folder, or by its record id); anything else
is not generated. A piece may declare top-level `ai_generated`: `true` marks
every source generated, `false` marks none, and then the run data and the
receipt carry `ai_label` recording that the label was withheld by declaration
and what the inherited value was. Absent, the inherited value stands.
`cost` is passed through without interpretation. The receipt is recorded like
any asset, with `verification.metrics` carrying the read-back's `state`,
`media` count, and `target` when the receipt carries one.

A real outward run is never retried by facet. Once the runner reports that a
request left, facet keeps the receipt even if a later step fails: the receipt
then carries `state: "unknown"` and `verified_at: null`, and the error says
the post may exist and where to check (`details.urls`). That includes a `run`
verb that exits 0 but answers outside the protocol: the receipt facet writes
still exists, so the receipt-exists rule can refuse a second send, and it
says only `unknown` — the package's name as the network and the account the
dry run named, because the runner said nothing facet could read.

Verification of a `post` asset reads the post back from the network. It
passes only when the state read back equals the receipt's state and the media
count matches, so facet never reports `published` for a post the network
holds as a draft or private. When the receipt carries a `target`, the
read-back must point at the same target, so a later `facet check` fails a
repost, quote, or reshare that no longer points where it was sent. A receipt
without a `target` reads back exactly as before. When the receipt carries a
`caption_sha256`, the read-back request carries it in `post` too, and facet
never compares it: the package owns the hash. The package computes it as the
SHA-256 of the UTF-8 bytes of the caption after converting CRLF to LF and
stripping its surrounding whitespace. A receipt without it reads back exactly
as before. `unknown` is also a valid
read-back state when the network forbids read-back: it passes when the
receipt's `run` state was `unknown` too, and fails verification otherwise.
`--no-verify` is refused for an outward capability with `invalid_input`
(exit 2).

When either `run` or the read-back right after a send answers `processing`,
the upload was accepted and the network is still handling it: facet writes
the receipt with `state: "processing"`, `posts` and `sources` kept, and
`verified_at: null`, exits `0`, and in text output prints
`the upload is still being processed; run facet check on the receipt later`.

`facet check` on a receipt in `processing` reads it back first and decides in
this order:

1. Read-back is `published`, `draft`, `private` or `scheduled` with matching
   media count (and matching `target` when the receipt carries one): passes
   (`0`, `settled: true`) at any age, rewrites the receipt with that state and
   `verified_at` in ISO 8601 UTC (updating its record).
2. Read-back is `processing` within 24 hours of `sent_at` (UTC): passes (`0`,
   `settled: false`), leaves the receipt in `processing`, adds `"still
   processing"` to `data.warnings` and prints `warning: still processing`.
3. Any other read-back within 24 hours: fails verification (`3`, `ok: true`
   with `data.passed: false`, `settled: false`) and leaves the receipt in
   `processing`.
4. Any non-settled read-back more than 24 hours past `sent_at`: fails with
   `verification_failed` (`3`, `ok: false` carrying `data` and error message
   `the upload has been processing for more than 24 hours; check the network`),
   and moves the receipt to `unknown` (`settled: true`, `verified_at: null`).
   That `unknown` receipt can be checked again later.

`facet check --json` always includes `data.settled` (`false` only while the
receipt stays `processing`) and `data.warnings` (a list, empty when nothing
is reported).

### Exit codes

Branch on the exit code without parsing prose:

| Code | Exit | When |
|------|------|------|
| (success) | 0 | |
| `internal` | 1 | unexpected error; the traceback goes to the run log under `~/.facet/logs/<YYYY-MM-DD>/`, and `message`/`details.log` name the file |
| `invalid_input` | 2 | bad arguments, a piece file that fails validation, an unknown capability, a registry checkout that fails `facet registry validate`, a runner that rejected the input (exiting `2`, e.g., a `ValueError` in the SDK), a `run` asset that would overwrite one of the run's inputs, `--dry-run` or `--yes` on a capability that is neither outward nor paid, `--no-verify` on an outward one, a real outward run whose receipt already exists, and a real paid run into a folder that already holds its capability's result |
| `verification_failed` | 3 | the asset was made but its check did not pass; for a `post`, the state the network holds is not the state the receipt reports |
| `license_not_accepted` | 4 | a model needs a person's acceptance that is not recorded |
| `machine_cannot` | 5 | the machine or facet's own health does not meet the requirements (RAM, disk, platform, a failing `facet doctor` check when no target is named; a named target is judged on its own package), or a `run` whose package needs a required secret that is not stored. A missing GPU is `machine_cannot` only when `nvidia-smi` answers that it finds no card or the program does not exist |
| `lock_busy` | 6 | the lock is held and `--no-wait` was given, or the wait timed out; or the GPU is unreadable (`nvidia-smi` did not answer within ten seconds, or is cooling down after such a timeout, and no earlier reading is cached): the GPU is unknown, not missing, `pull` and `run` fail with it and `try again once nvidia-smi responds`, and `find` keeps the GPU capability runnable with the same message as its reason |
| `not_installed` | 7 | the package is not installed, or its files changed in the registry since it was installed: `run --no-pull`, re-verifying an asset of it, or a `facet doctor` target |
| `download_failed` | 8 | a model, environment, server or source, or registry download failed, or its sha256 did not match |
| `runner_failed` | 9 | the package runner crashed or broke the runner protocol |
| `license_needs_person` | 10 | `license accept` was run without an interactive terminal |
| `confirmation_required` | 11 | a pull installs more than one package and no interactive terminal can confirm it; a real outward or paid `run` without `--yes` and without an interactive terminal; bare `facet auth`, `facet auth login` or `facet auth logout` with no interactive terminal to choose on; bare `facet secret set` with no interactive terminal to choose on. For the first two, rerun with `--yes` once the preview is what you meant to send; `details.preview` carries it. For auth, name the package: `facet auth <package>` or `facet auth logout <package>`; `details.packages` lists the registry's package names. For secret set, name the package and secret: `facet secret set <package> <name>` |
| — | 130 | interrupted with Ctrl+C; prints `cancelled`, and installs or records nothing that had not already completed |
| — | 141 | the reader of stdout closed the pipe early, as `facet list --available \| head` does; facet stops with nothing on stderr and no run-log entry, the status a shell reports for a writer killed by SIGPIPE |

Bad arguments exit 2 and, with `--json`, still print an `invalid_input`
envelope on stdout.

## The asset record

Every asset facet makes gets a record beside it, `<asset>.facet.json`
(with JSON formatting when written; this shows the content, not the
layout). Record keys are never renamed within the record version either,
for the same reason. Annotations in `⟨…⟩`.

```jsonc
{
  "record": 1,                        // record format version — this document
  "id": "sha256:615f1b28…",           // "sha256:" + the asset's digest; the asset's name
  "name": "intro",                    // the asset's base name, as a piece named it
  "kind": "audio",                    // the capability's kind; "post" for a receipt
  "mime": "audio/wav",
  "bytes": 12,                        // size of the asset
  "created": "2026-10-23T01:02:03Z",  // UTC, when the record was written
  "path": "intro.wav",                // relative to the record; no absolute paths
  "properties": {                     // the tool's own measurements of the asset
    "duration_s": 9.641,
    "lufs": -16.0,
    "peak_dbfs": -1.4,
    "sample_rate_hz": 24000
  },
  "provenance": {
    "capability": "kokoro.speak",     // what made it (<package>.<name>)
    "package": {
      "name": "kokoro",
      "version": "0.1.0",
      "lock_sha256": "c3aa9e26…"      // the package's uv.lock digest when it ran
    },
    "tool": { "name": "kokoro-onnx", "version": "0.6.1" },
    "models": [                       // models used, with what identifies their bytes
      {"id": "kokoro-82m-v1.0-onnx", "sha256": "b6e491fc…"},
      {"id": "faster-whisper-small", "revision": "536b0662…"}
    ],
    "params": {"language": "es", "speed": 1.0, "text": "Hola.", "voice": "ef_dora"},
    "params_sha256": "33531443…",     // digest of the params as given
    "inputs": [                       // path inputs, hashed before the run started
      {"path": "ref.png", "id": "sha256:8c7dd6f5…"}
    ],
    "seed": null,                     // number, when the tool is seeded
    "facet": "0.1.0b3",               // facet version that ran
    "registry": {"commit": "e475dbac…", "path": null}
                                      // the snapshot commit in use, or null path
                                      //   when FACET_REGISTRY pointed at a checkout
  },
  "verification": {                   // what verify measured and judged
    "status": "passed",               // "passed" | "failed" | "skipped" (--no-verify)
    "verifier": "faster-whisper-small@536b0662",
    "metrics": {"wer": 0.0},
    "thresholds": {"wer_max": 0.05}
  },
  "license": {                        // licences the asset was made under
    "commercial_use": true,           // false when any licence forbids it
    "accepted": [],                   // models accepted for this run
    "tools": [                        // the tool and its notable dependencies
      {"subject": "kokoro-onnx", "spdx": "MIT"},
      {"subject": "phonemizer", "spdx": "GPL-3.0-or-later"}
    ],
    "models": [                       // only the models this run used
      {"id": "kokoro-82m-v1.0-onnx", "spdx": "Apache-2.0", "commercial_use": true}
    ]
  }
}
```

A non-commercial restriction travels with the asset this way: a consumer
reads `license.commercial_use` instead of re-resolving anything. `check`
re-verifies the asset against this record; `preview` embeds it as data.

An input may be a file or a directory of files. A directory is one asset:
its id is a content hash of its tree — every regular file under it, in
relative-path order, each with its own sha256 — and empty subdirectories
do not change it. A record beside a directory asset (`<dir>.facet.json`
next to the tree) describes the tree the same way: `bytes` is the sum of
the file sizes, and `check` re-verifies it like any asset.

Paths in a record are relative to the record's directory; no absolute path
appears anywhere in one.

A parameter is treated as a path only when the filesystem confirms it is
one. Text that cannot be a path — a string too long for a file name, or
holding characters no path may have — stays text: the record keeps it as
given, and `check` re-verifies a record holding it normally, never
treating it as a missing or oversized file.

## `facet find`

`facet find <need> --json` prints `data` as
`{"query","tier","input_kind","options"}`: `tier` is this machine's tier
(`no-gpu`, `gpu-8` or `gpu-24`), `input_kind` is the `--input` file's kind or
`null`, and `options` is at most three rows of
`{capability, package, for, why, runnable, reason, installed, size_bytes,
license, cost, next}`. `reason` is `""` when `runnable` is true; `cost` is
`"paid"` or `"free"`. No match is a success with `options: []`, exit `0`. The
envelope and the error codes are unchanged.
