---
title: Command reference
description: Every facet verb, its flags and its human and --json output.
order: 2
---

# Command reference

Every verb prints its human form by default and one JSON document with
`--json` (the [contract](contract.md)). `facet` and `facetmedia` are the
same command; `python -m facetmedia` works too.

The two verbs that look similar answer two different questions:

- `facet doctor` checks the **tool**: facet's own health, the package's
  tool chain, and this machine's readiness. It never downloads and never
  repairs; every failing check names a fix.
- `facet check` checks the **content**: it re-verifies one asset facet
  made against its record. It says nothing about the machine — pass it a
  capability id and it answers `invalid_input` with the hint
  `facet doctor <capability>`.

| Verb | Purpose | Lock |
|------|---------|------|
| `facet update` | download the registry at a pinned commit | exclusive |
| `facet pull` | install a facet or a package, choosing what this machine can run | exclusive |
| `facet list` | list installed and available tools | none |
| `facet find` | the capability for a task, at most three ranked options, offline | none |
| `facet describe` | show a capability's full contract | none |
| `facet skill` | print the skill for facet, one topic, or one package | none |
| `facet config` | store where a host application lives | none |
| `facet secret` | store, list, remove and rekey a tool's credentials | `set`, `rm` and `passphrase` exclusive; `list` none |
| `facet auth` | guide a tool's sign-in step by step, or sign it out (`login`, `logout`) | exclusive |
| `facet doctor` | check facet, the tool chain and this machine | shared |
| `facet check` | re-verify an asset against its record | per manifest |
| `facet run` | turn a piece into verified assets with records | per manifest |
| `facet example` | copy a capability's bundled example into a folder | none, per manifest with `--run` |
| `facet preview` | show an asset to a person or to an agent | none |
| `facet review` | list, record, review and resolve a person's correction marks beside an asset | none |
| `facet license` | accept and list model licences | `accept` exclusive; `list` none |
| `facet remove` | remove an installed tool | exclusive |
| `facet clean` | remove unused environments, server checkouts and caches | exclusive |
| `facet registry` | validate a registry checkout | none |

Verbs that lock accept `--no-wait` (fail at once with `lock_busy`, exit 6)
and `--wait-timeout SECONDS` (default 3600); while waiting, facet prints
one line to stderr naming the holder — except `pull` and `update`, which
keep that line for their run log and print it with `-v`/`--verbose`.
Two locks share the work: `state/lock` guards environments and
`state/run.lock` serializes exclusive runs, and `state/install.lock`
serializes first-time installs. Every `facet run` holds `state/lock`
shared, so `update`, `pull`, `remove` and `clean` wait while any run is
using an environment. A first-time install (a package with no environment
yet, and the model fetch that belongs to it) takes `state/install.lock` and
`state/lock` shared, so it does not wait behind a render that uses another
package. An `--ephemeral` run removes its environment at the end only if
nothing holds `state/lock`; otherwise the environment is recorded and the
next `pull`, `update`, `remove` or `clean` removes it.
Only a non-dry `facet run` of a package with `requirements.exclusive`
(the default) also takes `state/run.lock` exclusively, so light runs
and every `--dry-run` start while an exclusive run is in progress;
`--no-wait` and `--wait-timeout` bound the wait across both locks, and
the waiting message and `lock_busy` error still name the holder.
`facet check` still holds `state/lock` per the package manifest
(exclusive when `requirements.exclusive` is set, shared otherwise) and
always waits with the defaults.

## Help

`facet --help` lists the everyday verbs under three headings — `start`,
`make and check`, `maintain` — and closes with one line for the maintainer
verb: `maintainers: facet registry validate <registry-dir>`.

Every verb's help ends with an `examples:` section of real command lines,
and every positional argument is named for what it takes: `facet pull
<facet-or-package>`, `facet run <capability> <piece.toml>`, `facet license
accept <model-id>`. Each positional's help line says where its values come
from. A group verb's own help (`facet license --help`) carries the examples
for its sub-verbs too.

At a terminal, help is styled: `Options` and `Commands` panels, and one
panel per verb group on the top-level help. With `NO_COLOR` set, or without
a terminal (a pipe or a CI log), help is plain text — the same output agents
and `--json` callers see.

A group verb with no sub-verb (`facet license`, `facet config`, `facet
registry`) prints that group's help and exits 2. With `--json` it prints
the usual failure envelope, code `invalid_input`, instead.

## Colour and marks

facet's identity is textual: most of every screen stays the terminal's own
foreground, on the terminal's own background.

One accent, Señal yellow in bold, marks what the person should act on and
what is verified. Commands, flags, metavars, prompts, the selected menu row,
wizard step lines, and package names in plan tables and pull lines carry the
accent; so does verified state: `passed` in a `run` or `check` result line,
the `✓` of a finished pull line, `accepted` once a licence is accepted.
Reasons, paths, sizes, times and hints are secondary text in Hueso tenue. No
other hue appears anywhere. A failed result stays uncoloured, and its error
line on stderr is prefixed `✗ `; a warning — a gate that timed out, a forced
tier in the plan — is prefixed `! `.

Styling follows each stream on its own: with `NO_COLOR` set, or on a stream
that is not a terminal (a pipe or a CI log), every byte is the plain text it
always was — no colour and no `✗ ` or `! ` prefix. `--json` leaves stdout a
single JSON document; stderr answers for itself, so `facet run`'s gate
warnings keep their `! ` mark at a terminal even then.

## `facet update`

Downloads the registry at one reference, resolved to one exact commit, and
keeps that commit as an immutable snapshot — package runners are code from
the network, so the commit is pinned and never moves silently.

Flags: `--ref REF` (a branch, a tag, or a 40-hex commit; wins over
`$FACET_REGISTRY_REF`, which wins over `main`), and `-v`/`--verbose`, which
echoes the detailed working log on stderr — the first-use registry fetch and
the lock wait. Without it, a successful update says nothing on stderr and
that log goes to the run log only.

```console
$ facet update --ref feature/v0.1
registry 3decd7089bfbc7196d08851df7221c4ccf76d635 (ref feature/v0.1)
  ascii 0.1.0 changed
  cad 0.1.0 changed
  ffmpeg 0.1.0 changed
  kokoro 0.1.0 changed
  whisper 0.1.0 changed
```

Each package line names whether its version differs from the previous
snapshot **or** its files changed under the same version, meaning its next
`pull` or `run` rebuilds the environment: a registry fix that keeps the
version and the lock still reaches an installed package. A branch or tag is
resolved via git smart HTTP (`info/refs?service=git-upload-pack`), never
`api.github.com` (checking `HEAD` when requested, then branches, peeled
tags, lightweight tags, and the literal ref name; an unknown ref fails with
`<ref>: ref not found in registry`), and a 40-hex commit is used as given
with no lookup; the archive is then fetched for that exact commit.
`GITHUB_TOKEN` is optional and sent only when set (Basic auth for git HTTP,
Bearer for archive downloads). When a host rate-limits the fetch, the error
reports any reset time (`X-RateLimit-Reset` or `Retry-After`) in UTC and,
without a token, suggests setting `GITHUB_TOKEN`. On any network outage or
rate limit, the error exits `8` and points to the pinned snapshot or
`FACET_REGISTRY=/path/to/checkout`.
Installing environments is never touched.
A registry whose `index.toml` sets `min_facet` above the running facet is not
activated: the previous catalog stays in use, the command still exits `0`,
and stderr says `catalog needs facet <version> or newer; run \`uv tool
upgrade facetmedia\` to update facet`. `--json` carries the same fact as
`data.catalog_blocked` (see [the contract](contract.md)). Any command that
fetches the catalog, including the first-use fetch, behaves this way. With no
previous catalog to fall back to, a catalog that needs a newer facet is
installed as before. A fetched catalog that fails to load for any other reason
is refused, the previous catalog stays, and the command exits non-zero as
described under the exit codes below, naming the first errors.
Lock: exclusive (`update` is the writer the other heavy verbs wait for).

Exit codes: `0` clean; `2` cannot load a registry it downloaded (deleted on
refusal); `8` the reference resolve, the tarball download, or an existing
snapshot's validation failed. On any failure the previous snapshot stays in
use. When a downloaded snapshot does not validate, the failure's hint always
names the attempted ref, where it came from (`--ref`, `$FACET_REGISTRY_REF`, or
the builtin `main` default), the validation problem (for example a missing
`index.toml`), and what to try instead.

## `facet pull`

Installs a facet, choosing the packages of it that this machine can run.
Name one or more facets or packages; a name that is both (today `cad`)
means the facet. A name that is neither fails with `invalid_input` (exit 2)
and prints the names that would have worked: `facets:` with every facet and
`packages:` with every package of the registry, both sorted. With `--json`
the same names arrive in `error.details` instead.

```console
$ facet pull image
rembg 0.1.0  disk 1.2 GB  models 0.5 GB  install: fits this machine
comfy-xl 0.1.0  disk 8.0 GB  models 8.1 GB  install: fits this machine
install 2 packages? [default: no] y
✓ rembg 0.1.0   812 MB   27.6s
✓ comfy-xl 0.1.0   8.4 GB   1m 09s
2 packages · 9.2 GB · 1m 37s
```

Each package gets one line with its include or skip reason, decided in this
order: the platform, `--cpu` against a GPU package, a missing GPU or one
whose vendor the package does not support, declared VRAM and RAM, a missing
host application (with the exact `facet config set <key> <path>` fix), and
finally its tier group. A package whose
models need acceptance still installs: its reason reads `fits this
machine, N flow(s) locked` (singular for one) and the locked flows print
below the plan with their unlock commands. When no package
of the request fits, `pull` installs nothing and fails with `machine_cannot`
(exit 5), its details carrying the plan and every skip reason. Packages sharing
a `tier_group` are alternatives of one tool; `--tier NAME` prefers that
tier, even when it does not fit: its row then reads `! install (forced)` at a
terminal (`install (forced)` in plain text) and
its reason starts with a warning saying what it does not meet, so a forced
install is never mistaken for a fitting one. Without `--tier`, facet picks
the member with the highest declared VRAM that fits, or the lowest one,
skipped with its reason.

Each row carries two sizes. `disk` is the disk the package needs,
`requirements.disk_gb`, which the registry already declares with the
package's models included. `models` is the declared download: the sum of
the `bytes` of the package's models that are not present yet, and `0 GB`
when all of them are. The models size is the only declared download
anywhere — the browser, FFmpeg, the node runtime and binary artifacts
declare none, they are not counted, and nothing is fetched to measure them.

A plan that installs more than one package is shown and asks once at a
terminal, defaulting to no; anything but yes installs nothing and exits 0. `--yes`
skips the question. Without a terminal, or with `--json`, such a plan
fails with `confirmation_required` (exit 11) unless `--yes` or `--plan` is
given. An experimental package never needs an extra confirmation by itself:
its plan row reads `(experimental)` in muted text after the name in the
terminal table (`  experimental` at the end of the plain-text row). A single
package installs as before, with no question: naming it positionally or with
`--package` keeps today's output and the same `--json` keys (`package`,
`version`, `env`, `python`, `already_installed`, `downloaded_bytes`,
`seconds`, `models`, `locked_flows`), plus `registry` (the snapshot, see
above) when one is recorded, plus `experimental: true` when the package is
experimental (omitted otherwise) and the notice `<name> <version> is
experimental: no stability guarantee; verbs and output may change` in text;
`--yes` changes nothing there, and never accepts a licence.

When a package lists `experimental_vendors` and the card facet would use is of
one of those vendors, `pull --plan` prints a warning line such as `<name> is
experimental on AMD GPUs: it has not been run on this card yet`, and its
`--json` envelope carries the same text in `warnings`. The warning never
refuses: exit codes do not change, and a package without the key, or a machine
of another vendor, prints nothing new.

Every pull first says which registry snapshot its plan read, as one line
before the plan: `registry snapshot <7 characters of the commit>, fetched
<YYYY-MM-DD>.`, the date being the UTC day the snapshot file was last written (by
`facet update`, or by the first-use fetch). A snapshot 7 or more days old ends the line with a hint to run
`facet update` to read newer packages. A package published after the snapshot is
invisible to the plan, so that hint is the way to see it. With `--json` no
line is printed; the data carries `registry: {"commit": "<full commit>",
"fetched": "<YYYY-MM-DD>"}` instead. With `FACET_REGISTRY` set there is no
snapshot to name, so neither the line nor the key appears.

With no facet and no `--package` at a terminal, `facet pull` opens a
wizard instead of failing. It walks through numbered steps: the banner
(the facetMedia word on one line in DOS Rebel while its widest line fits
the terminal, in the narrower TheDraw font ansiltr4 otherwise) and the
detected machine (GPU and VRAM, RAM, free disk under the facet home, and
each host app); then a facet checklist driven with the arrow keys and
toggled with the space bar, each line showing the facet, this machine's
plan for it, and their total disk. All facets start unchecked; check the
ones to install; installed packages are marked. Accepting shows the combined
plan as a table, asks once (`[default: no]`), and installs with the same
progress and summary as `facet pull <facet>`. Ctrl+C exits the wizard with
code 130, printing `cancelled`, and installs nothing that had not already
completed. Without a terminal, or with `--json`, the bare pull fails with
`invalid_input` (exit 2), naming the facets and the two forms
`facet pull <facet>` and `facet pull --package <name>`.

A registry package whose `requires_facet` excludes this core is skipped before
its manifest is read. Human output names each skipped package and the facet
version it needs, with `uv tool upgrade facetmedia`; explicitly pulling one
fails with `machine_cannot` (exit 5). JSON envelopes are unchanged.

Flags: `--package NAME` (repeatable, installs that package explicitly and
cannot be mixed with positional names), `--tier NAME`, `--cpu`, `--yes`,
`--plan` (print the plan and install nothing; with `--json` it returns
`data.plan`), `--verify-models` (recompute the sha256 of models already
present), and `-v`/`--verbose`.

At a terminal, each package that installs shows its phases live on one line
under a header that names it (`→ comfy-xl 0.1.0`), in this order:
`environment` (the uv build, the server and source checkouts, the node
runtime — a spinner with the elapsed time that becomes a bar once the
download declares its length), `models` (bytes downloaded out of the
declared bytes it still has to fetch, a bar with the percentage and MB/s)
and `artifacts` (the browser, FFmpeg, binary and npm tarballs, a bar once
a size is known and a spinner before). When the package finishes, that
block is replaced by a single line with its name, version, size and time:

```console
✓ kokoro 0.1.2   812 MB   27.6s
```

The size is the bytes this pull downloaded for that package; a pull that
downloaded nothing says `already present` instead. Sizes read in MB under
1 GB with no decimals and in GB from there up with one (`812 MB`,
`10.5 GB`), and the columns line up across packages. A package that was
already installed shows `· kokoro 0.1.2   already installed`; a failure
shows `✗ kokoro 0.1.2   failed in 12.3s: <one-line error>` and stops the
pull there. An experimental package appends `experimental` in muted text to
its finished, already-installed and failed summary lines, and
`  experimental` to its plain-text `installed` and `skipped` lines. After
the last package comes the total line, `16 packages · 14.2 GB · 12m 41s`,
counting every package of the plan, followed by the
`skipped <name>: <reason>` lines. A host-application package draws no phase
line.

Without a terminal — a pipe or a CI log — stderr keeps one plain
`start phase` / `end ✓ phase (X.Xs)` line per phase and no carriage-return
animation, and the same one-line-per-package summary is printed once each
package finishes. `--json` draws no line at all and its envelope is
unchanged. The detailed working log, the plan and uv's resolution
included, still goes to the run log under
`logs/<YYYY-MM-DD>/<run-id>.log`; on stderr it appears only with
`-v`/`--verbose`, which replaces the progress lines with that transcript.
When a pull fails, its last 20 log lines and the `log: <path>` line are
printed to stderr even without `--verbose`.

When the packages to install need more disk than is free under the facet
home, the pull fails before any download with `machine_cannot` (exit 5)
and details naming the needed and free GB and each package's size. The
`--json` result carries `data.plan`, `data.installed`, `data.skipped` and
`data.downloaded_bytes`; when one package fails, the pull stops there and
the summary lists what was installed before the failure. Each `data.plan`
row carries the same two sizes as its text line — `disk_gb` and
`model_download_bytes` — plus `install`, `forced` (true only for a tier the
machine does not fit), `reason` and `locked_flows`, and `experimental: true` when the
package is experimental (omitted otherwise); `data.installed` and
`data.skipped` entries carry `experimental: true` the same way. A
`locked_flows` entry names the locked `capability` (plus `flow` for a
capability with a per-flow model mapping: one row per locked flow) and,
per locking model, its `id`, `spdx`, `terms_url`, `commercial_cap` and the
exact `facet license accept <model>` `command` that unlocks it; a flow
whose models are all accepted, or need none, is not listed.

Each `data.plan` row also carries `commercial_caps`: one entry per model of the
package that declares a `commercial_cap`, with its `id`, its `commercial_cap`
text and its `state` (`locked` until accepted, `accepted`, or `free` when no
acceptance is needed), so a cap is named whether or not the model is accepted.
The text output prints one `commercial cap <model> (<state>): <cap>` line per
such model. `facet run --dry-run` names the caps of the models it gates the same
way, in `data.commercial_caps`.

Each package installs into `~/.facet/envs/<package>/<version>/`: a
uv-managed Python, the exact dependency set of the package's `uv.lock`,
and its models, downloaded once into `~/.facet/models/direct/` (or the
`hf/` cache) and checked by sha256. Nothing goes global.

```console
$ facet pull --package ffmpeg
→ ffmpeg 0.1.0
✓ ffmpeg 0.1.0   96 MB   5.9s
```

When a package's manifest declares `uses`, its shared modules are copied
from the registry's `lib/` into the environment as `facet_lib/<name>.py`
in the same step that installs `facet_runner_sdk`. The environment records
their fingerprint in a `.registry` marker, and a pull whose lock hash,
marker and `.package` fingerprint all still match is `already installed`;
a change in any of them rebuilds the environment. A package without `uses`
writes no `.registry` and keeps the lock-only behaviour.

The `python-env` environment also carries a `.package` marker: a sha256
over the sorted relative paths and the bytes of every file under the
package directory (`__pycache__/` and `*.pyc` excluded). It covers the
whole package — the runner, helper modules, flows, scenes and skill files —
so a registry edit that keeps the version, the lock and the entry file
still makes the environment stale, and the next pull rebuilds it from
scratch.

A package that declares `[browser]` also gets the shared Chromium build:
`facet pull` downloads the Chrome for Testing archive once from
`https://cdn.playwright.dev/builds/cft/<version>/linux64/chrome-linux64.zip`,
verifies its sha256, and extracts it into the shared browser directory
`~/.facet/browsers/chromium-<revision>/`, which every package declaring the
same channel and revision shares. The executable lands at
`chromium-<revision>/chrome-linux64/chrome`. The runner's environment carries
`PLAYWRIGHT_BROWSERS_PATH` pointing at `~/.facet/browsers`, so the
package's own `playwright` finds the browser without downloading it, and
`FACET_BROWSER` with the absolute path of that executable, so drivers that
take an explicit `executablePath` need no host Chrome. Browser builds are
only available on Linux x86-64; on any other host `pull` of a package
declaring `[browser]` refuses with `machine_cannot` (exit 5).

A package that declares `[engine.server]` also gets its pinned checkout at
`~/.facet/servers/<package>/<version>/<shortrev>/` with its own venv, and
`installed` then means both the client environment and that checkout.

A package that declares `[engine.source]` gets a pinned checkout at the same
path, a shallow branchless fetch of exactly its `rev` with no server venv;
`installed` then means both the client environment and that checkout. The
plan names it as `source <repo> @ <shortrev>`.

A package that declares `[engine.node]` instead installs a pinned Node
runtime under `~/.facet/runtimes/node/<version>/` and its npm package
tarballs under `~/.facet/node_pkgs/<name>/<version>/`, each verified by
hash, with no Python environment built. It also stages the package
directory at `~/.facet/envs/<package>/<version>/package/` — the whole
directory, so the entry's helper files come with it — and writes
`.complete`, holding the sha256 of the entry file's bytes, then `.package`
with the whole-directory fingerprint; `already installed` also means that
staged copy is current, and a pull whose `.complete` or `.package` no
longer matches restages the tree from scratch, so an edited skill or helper
file at the same version comes with it. A package
that declares `[engine.binary]` downloads its pinned zip once into
`~/.facet/bin/<name>/<version>/`, verified by sha256, with the executable
bit set on the declared `bin`.

Nothing is written or downloaded before the doctor's readiness checks
(compatibility, platform, RAM, disk, GPU, host libraries — plus the
package's own `doctor` verb at quick depth when it is already installed)
pass. Acceptance never blocks a pull: a model needing it is skipped, its
pull record reads `locked` with the exact `facet license accept <model>`
command, and the locked flows print with their unlock commands. A `doctor` row that
names one of the package's declared `[[secrets]]` credentials never fails
the pull: after the installed line the pull prints
`sign in with facet auth login <package>` while one of its required
secrets is still not stored. A backend-owned
model (`backend = true`, served by the backend, never fetched) needs no
download and is reported as `backend-owned`, but its terms still gate the
run. An interrupted pull
is repaired by the next pull; the markers written last —
`.complete` marking "installed" and `.package` recording the files it was
built from — are what a later pull compares against.
Lock: exclusive.

Exit codes: `0` (`already installed` is also `0`, and a declined
confirmation installs nothing with `0`); `2` a name neither a facet nor a
package carries, mixing positional names with `--package`, or naming
nothing; `5` a readiness check
fails, or the packages to install need more disk than is free under the
facet home; `8` the environment build, a model download or its hash
failed; `11` a multi-package plan without a terminal to confirm it and no
`--yes` or `--plan`. Acceptance never fails a pull; it fails a run of a
locked flow with `4` until the owner accepts.

## `facet list`

Packages grouped by facet. Each package line carries its name, its weight
(`light`, `cpu-heavy`, `gpu`) and its version in the current snapshot; an
experimental package adds `  experimental` (taken from `index.toml` when
present, otherwise its manifest), an installed package adds `installed
<version>` and, when the snapshot's version is newer, `update: <installed>
→ <snapshot>`. A package installed at an older version stays in the plain
list after `facet update` moves the snapshot ahead, with its `update:` line.

Flags: `--available` (also list packages not installed), `--facet NAME` (one
facet's packages). A package requiring a newer facet is omitted; human output
names it, the facet version it needs and `uv tool upgrade facetmedia`. JSON
continues to list only packages this core loaded, with no new envelope key.

```console
$ facet list --available
voice:
  kokoro  cpu-heavy  0.1.0
    kokoro.speak  audio  Narration from text on CPU (Spanish and English), checked by transcription
  whisper  cpu-heavy  0.1.0
    whisper.transcribe  text  Transcript, subtitles and timed words from an audio file on CPU, checked by confidence and optional reference text
audio:
  ffmpeg  light  0.1.0
    ffmpeg.convert  audio  Convert, resample or cut a clip
    ffmpeg.mix  audio  Lay voice layers over a music or ambience bed, with the bed ducked under the voice
    ffmpeg.normalize  audio  Bring clips to a loudness target (EBU R128, two-pass) without clipping
cad:
  cad  light  0.1.0
    cad.drawing  cad  2D plan from an ezdxf script: DXF with an audit, SVG and PNG views
    cad.solid  cad  3D part from a CadQuery script: STEP, STL and a line view
text:
  ascii  light  0.1.0
    ascii.banner  text  A text banner in the lab's figlet font (DOS Rebel by default).
    ascii.image  text  Image to ASCII art (density, stroke, braille or shape matching), checked by re-rendering.
```

Without `--available` and nothing installed, facet names the answer instead
of printing nothing: ``no packages installed; `facet list --available`
shows the registry's``. `--json` adds the machine data: per package
`name`, `version`, `facet`, `weight`, `vram_gb`, `compatible`, `installed`,
`installed_version` (string or null), `update_available`,
`experimental: true` (omitted when false),
sizes and its capabilities; an `available` summary of the registry's package,
capability and facet counts; and the registry it read. With `--available`, a
`facets` map carries the `label` and `i18n` of every facet `index.toml`
declares (see [adding-a-package.md](adding-a-package.md#indextoml)). Lock: none.

Exit codes: `0` (an empty list is a success with data, never an error).

## `facet find`

`facet find "<need>"` turns what you want to do into at most three ranked
options, from the manifests alone. It matches the need in Spanish or English
against each capability's task, summary, when and ids. Nothing calls a model
and nothing touches the network.

```console
$ facet find "transcribir audio" --input talk.mp3
1. whisper.transcribe: Turn speech in audio into text
   why: matched task transcribe; recommended for gpu-8; installed
   runs here: yes
   download: 0 bytes; licence: MIT; cost: free
   next: facet run whisper.transcribe <piece.toml>
```

The options come in this order: those this machine can run first; then the
one recommended for its task at this machine's tier (`no-gpu`, `gpu-8` for
under 16 GB of VRAM, `gpu-24` for 16 GB or more); then the installed ones;
ties break by match strength, then by id. An option that cannot run here
says why, the same reason `facet pull` would refuse. `--input` adds the
file's kind (from its extension) as evidence. When nothing matches, the
command says so, suggests `facet list --available` and exits `0`.

Use `--json` for the envelope in [the contract](contract.md#facet-find).
Exit codes: `0`.

## `facet describe`

One capability's whole contract: inputs (JSON Schema), the piece example
`facet example` would copy, verification thresholds, requirements,
licences, and what a pull would still download.

Flags: `--json` carries everything; the human form is a summary.

```console
$ facet describe kokoro.speak
summary: Narration from text on CPU (Spanish and English), checked by transcription
package: kokoro 0.1.0 (Kokoro TTS (kokoro-onnx), hexgrad (model) · thewh1teagle (kokoro-onnx))
inputs: clip (array, required), language (string, default es), speed (number, default 1.0), target-lufs (number, default -16.0), voice (string, default ef_dora)
installed: no
```

`preview` names the capability's viewer and `preview_tool` its gallery
tool (`{"label", "accepts"}`, or `null` when it declares none).

`piece_example` in the `--json` data is the capability's first bundled
example piece — the text `facet example <capability>` copies, with its
top-level `capability` key removed — so it validates as it stands. A
capability that ships no example gets a synthetic minimal valid piece
instead, and `example_path` is then `null`; when there is one it is the
example's path relative to the package directory
(`examples/demo.toml`). `i18n` carries the capability's localized
summaries by language tag (`{"es": {"summary": "…"}}`), `{}` when the
manifest declares none; `summary` stays the English default. When the manifest declares them, `--json` also carries `task`, `recommended` (the claimed machine tiers), `when` and `timing` (with `timing_i18n` variants); the human form stays a summary. `secrets` carries one `{name, description, required, set, obtain, produced_by}` row per credential the capability's package declares — never a value (`obtain` says where to get it; `produced_by: "auth"` means the package's `auth` verb mints it). An experimental package prints `experimental: no stability guarantee; verbs and output may change between versions` after `installed:` and carries `experimental: true` in `--json` (omitted when false). Lock: none.

Exit codes: `0`; `2` an unknown capability id, listing the known ids in
`details.known`; a package name lists its capability ids in
`details.capabilities`.

## `facet skill`

Prints the skill for facet (no argument), one topic, or one package. The
default text is at most 8 KB: the work cycle, `facet find`, the publish
rules, the licence rules, and one line naming the topics. `facet skill
<topic>` prints one section in full — `discover`, `run`, `publish`, `fix`,
`corrections`, `share`, `how-to` or `judgment`. A package skill adds —
under `## On this machine` — what is true right now: installed or not,
each model's licence state, and, unless `--no-doctor`, the quick doctor's
checks with a fix for every failing one. This is how an agent starts.

Flags: `--reference REF` (one reference file of that package's skill; the
doctor is skipped), `--no-doctor`.

The text is printed with each paragraph and each list item on one line, so
a narrow window or a phone wraps it once, cleanly, whether or not the source
file is wrapped. Front matter, headings, tables, block quotes, code blocks
and their contents are printed exactly as written; at most one blank line
separates two blocks. No word, link or inline code is changed. The same
applies to `--reference`.

```console
$ facet skill ascii
---
name: ascii
description: ASCII art from images and figlet banners in the lab's font, verified.
---
# ASCII

Turn images into ASCII art and write banners in the lab's figlet font. Both capabilities write the `text` kind and are checked by `verify`.

## When to use

- `ascii.banner` for CLI and README banners in the lab's style. The default font `dos_rebel` is the font of the UniverLab README banners.
- `ascii.image` for text renderings of images: plates, diagrams, photos that must live in a terminal, a README, or a commit message.
```

Skills are never installed into any agent directory; they live in the
registry snapshot and change with `facet update`. An experimental package
carries `experimental: true` on its facet entry in `state.facets` (omitted
when false), and its package skill adds `- status: experimental — no
stability guarantee; verbs and output may change between versions.` under
`## On this machine` (with `experimental: true` in `state`, omitted when
false). Lock: none.

When no registry can be loaded, `facet skill` still prints the core skill
plus a `## Registry` section with one line of advice, and exits `0`:

- A snapshot that fails validation prints a diagnosis naming the commit and
  the problem, states that re-running update with the same ref fails
  identically, and points at a different `--ref` or `$FACET_REGISTRY_REF`.
- Any other load error (a download failure that is not a validation
  failure, an empty home on first use, a corrupt state) prints `Run
  \`facet update\` (will try ref '<ref>'), then \`facet skill\` again.`,
  naming the default ref it will try.

Exit codes: `0`; `2` an unknown package, capability, topic or reference.

## `facet config`

Stores where a host application lives. facet never installs Blender or
FreeCAD: a host-app package names a dotted key (`blender.path`) and
`<home>/config.toml` holds the binary's path. The known keys are exactly
the `config_key` values the active registry's host-app packages declare, so
an unknown key is `invalid_input` with the known keys in `details.known`.
The file is written atomically, and stdout carries only the JSON envelope.

- `facet config set <key> <value>` — store one path.
- `facet config get <key>` — one value, plus whether the file carries it.
- `facet config list` — every known key, its application and its value.

Resolution tries the config key, then the package's environment variable
(`BLENDER_EXE` / `FREECAD_EXE`), then `PATH`. Under WSL it finally searches
the app's standard Windows install folders under `/mnt/c` — Blender in
`Program Files/Blender Foundation/Blender <version>/blender.exe`, FreeCAD in
`Program Files/FreeCAD <version>/bin/` (`freecadcmd.exe`, then `FreeCAD.exe`)
— probing each folder and picking the highest version that meets the
package's minimum. A hit prints as
`blender 5.2.0 at /mnt/c/.../blender.exe (Windows install Blender 5.2)`.
Config, env and `PATH` keep priority and are never overridden; outside WSL
nothing new is searched.

```console
$ facet config set blender.path "/mnt/c/Program Files/Blender Foundation/Blender 4.2/blender.exe" --json
{"contract":1,"data":{"key":"blender.path","path":"/home/me/.facet/config.toml","value":"/mnt/c/Program Files/Blender Foundation/Blender 4.2/blender.exe"},"facet":"0.1.0b3","ok":true}
$ facet config list --json
{"contract":1,"data":{"keys":[{"app":"blender","key":"blender.path","set":true,"value":"/mnt/c/Program Files/Blender Foundation/Blender 4.2/blender.exe"}],"path":"/home/me/.facet/config.toml"},"facet":"0.1.0b3","ok":true}
```

Lock: none.

Exit codes: `0`; `2` an unknown key, an empty value, or a config file that
is not valid TOML.

## `facet secret`

Holds the credentials a tool needs: an app password, API keys, OAuth tokens.
A package declares the credentials it uses in its manifest (`[[secrets]]`,
see [adding-a-package.md](adding-a-package.md#secrets)). Every package's
credentials live in one encrypted vault, `<home>/secrets/vault.enc` (mode
`0600`, inside an owner-only `0700` `secrets/` directory), written
atomically and outside every environment, piece and record. Nothing deletes a
value but `facet secret rm`: not `facet remove`, not `facet clean`. On first
use, facet migrates any legacy per-package plain files under `secrets/` into
the vault and removes them; a migration interrupted halfway loses nothing.

- `facet secret set <package> <name>` — store one declared secret. The value
  is read from a masked prompt at a terminal (one `*` per character, never
  the value) and from stdin otherwise; it is
  never taken from the command line, where the shell's history and the
  process list would keep it. With no package and no name, when standard
  input and output are both terminals, `facet secret set` walks the person
  through choosing an installed package, then a credential, then its value,
  repeating until every required credential is set or the person quits with
  `done`. With no installed packages it prints `nothing selected` and exits
  `0`. With `--json` and no arguments it never prompts: the missing
  `<package> <name>` is `invalid_input`, exit 2. Off a terminal, bare
  `facet secret set` also never prompts: `confirmation_required`, exit 11,
  with a hint to name the package and secret. Cancelling the choice prints
  `nothing selected` and exits `0` with nothing stored; a package that
  declares no secrets says so and exits `0`.
- `facet secret list [<package>]` — every declared secret of one package, or
  of every package that declares any, with whether each is set. A secret that
  says where to get it adds an `obtain:` line, one that names its page adds
  a `link:` line, and one the browser sign-in
  mints adds a `produced by:` line. A package not fully set first gets a
  line such as `bluesky: partly set: missing app-password`.
- `facet secret rm <package> <name>` — remove one; a secret that is not
  stored is a no-op with exit 0.
- `facet secret passphrase` — set, change or remove the vault passphrase by
  re-encrypting the vault. The passphrase is read from a hidden prompt at a
  terminal and from stdin otherwise; an empty value removes the passphrase.

```console
$ printf '%s' "$BLUESKY_APP_PASSWORD" | facet secret set bluesky app-password
bluesky app-password set
$ facet secret list bluesky
bluesky app-password required set: the app password from the Bluesky settings
$ facet secret passphrase
secrets passphrase set
```

Without a passphrase the vault still uses a machine-bound key, so runs and
agents use secrets with no prompt. With a passphrase, a run that needs a
secret asks for it at a terminal; without a terminal the passphrase comes
from the environment variable `FACET_SECRETS_PASSPHRASE`, and when that is
absent the run fails with `machine_cannot` and a hint naming that variable.
A vault that does not decrypt (another user or machine, a wrong passphrase,
or a damaged file) fails with `machine_cannot` and a hint to set the secrets
again, and is never overwritten.

**What the encryption protects against:** reading the vault file, copying it
to another machine or user, and backups. **What it does not protect
against:** a program running as the same user on the same machine when there
is no passphrase, since that program can derive the same key.

A name the package did not declare is `invalid_input`, and so is an empty
secret value. Neither `list` nor any failure ever prints a stored value: a
row carries the name, the description, whether the secret is required,
whether it is set, and — when the manifest declares them — where to get it
(`obtain`), the exact page to open (`link`), and whether the `auth` verb
mints it (`produced_by`).

Lock: `set`, `rm` and `passphrase` take it exclusively; `list` takes none.

Exit codes: `0` (including a cancelled choice or a package that declares
no secrets); `2` an unknown package, a name the package did not declare,
an empty secret value, or bare `set --json` (missing `<package> <name>`);
`5` the vault cannot be opened; `11` bare `set` with no terminal to
choose on.

## `facet auth`

Signs tools in interactively, and signs them out again.
`facet auth login [<package>]` is the explicit form of the same flow:
`facet auth <package>` is its alias, so every doc, skill and hook that names
it keeps working, and bare `facet auth` behaves exactly like
`facet auth login`. A package may provide an `auth` verb for flows that need
a browser — OAuth for X, YouTube or TikTok: the verb announces its
sign-in address with `announce_url` (see
[adding-a-package.md](adding-a-package.md#the-auth-verb)), facet prints it
unmasked after `open this address and sign in:` so it can be copied, and
opens it once in the browser at a terminal, printing `opened in your
browser`. Under `--json` or off a terminal nothing is opened. The verb then
listens on a loopback port and writes the tokens it obtained.
A name the manifest did not declare fails a sign-in with `invalid_input`:
a sign-in can never store a credential the package did not declare.

With no package, when standard input and output are both terminals,
`facet auth` and `facet auth login` run a guided wizard. It offers each
installed package that declares a secret and is not fully signed in, one
at a time: a single choice with nothing preselected, ending in a `done`
row, naming what is still missing (`partly set: missing signin-method,
access-token`). A package that is already signed in is never offered:
signed in means every required secret is stored and, for a package whose
sign-in step produces secrets, one produced secret too. An optional secret
left unset does not keep the package on offer, but a package holding only
some of its secrets is. A package whose installed version is older than
the registry's is listed with the suffix `, outdated: facet pull <package>`;
choosing it prints `<package> is outdated; run facet pull <package>, then
try again`, returns to the menu, and runs nothing and asks for no secret.
After the
chosen package's flow ends, the menu shows again with the states
recomputed, until the person picks `done`, cancels, or nothing is offered.
When every package declaring a secret is signed in, it prints
`every package is signed in; sign out with facet auth logout <package>, or renew one with facet auth login <package>`
and exits `0`. For the chosen package the wizard asks only for the typed
secrets the `auth` verb does not produce that are not already stored: it
prints the secret's description and where to get it, reads the value with
masked echo (one `*` per character, never the value), strips surrounding
whitespace, and stores it through the same
path `facet secret set` uses. A value already stored is kept silently and
never asked about; a required secret may not be left empty, an optional
one is skipped with an empty answer. Afterwards the package's `auth` verb
runs when it has one; a failure prints the one-line reason and offers
`retry`, `skip` or `quit`, keeping the secrets already stored. Packages
with no `auth` verb get the typed prompts and the check only. Each package
ends with one summary line — `signed in`, `signed in (package out of date)`,
`partly set`, `failed` or `skipped` — from `facet doctor <package> --full`.
When only the installed package is out of date, it prints
`package out of date: facet pull <package>` before
`<package>: signed in (package out of date)` and does not suggest
logging out. When the check ends `failed` or `partly set`, the printed
hint starts with
`to start over: facet auth logout <package>`, or, when every required
secret is already stored, `to renew: facet auth login <package>` (renewal
never removes secrets), followed by the check's detail and fix. The verdict reflects only that package's own readiness
and doctor checks: an unrelated facet-wide failure (for example a state file
that does not parse) still reports
`<package>: signed in` with no start-over hint. When no installed package declares a secret, it says so,
names `facet pull <package>` first, and exits `0`.

With a package, at a terminal and without `--json`, the same per-package
flow runs for that package alone. An already signed-in package is renewed:
the `auth` verb runs again with the same guidance as a first sign-in, the
typed secrets already stored are kept and never asked for again, and a
stored secret the verb produces is replaced only when it returns a new
value — a cancelled, failed or empty renewal keeps every stored value.
Renewal never removes secrets; `facet auth logout <package>` does. A
package with no `auth` verb whose secrets are all typed has nothing to
renew: it prints `<package> has no sign-in step; its secrets are typed. To
change one: facet secret set <package> <secret>` and exits `0` without
changing anything. An outdated
package exits `0` without running anything or asking for secrets — printing
`<package> is outdated; run facet pull <package>, then try again` at a
terminal or off a terminal, and returning `{"package": "<package>", "outdated": true}`
under `--json`. With `--json`,
or off a terminal, it behaves exactly as before: the package's `auth`
verb runs once and stores what it returns, with no prompts and no doctor
check. With `--json` and no package neither prompts: the missing
`<package>` is `invalid_input`, exit 2. Off a terminal, both also never
prompt: `confirmation_required`, exit 11, with a hint to name the package
plus the `facet secret set <package> <name>` command for each typed
secret still missing. Cancelling at any prompt stops cleanly:
`nothing changed` when nothing was stored in this run, otherwise the names
stored, and exit `0`. Interrupting while the browser sign-in is still
waiting is the same clean cancel — no `retry` question is asked, and a
second Ctrl-C pressed while the runner is being stopped never becomes an
internal error. A value is never printed, logged or passed on;
runners still receive secrets only through their environment.

```console
$ facet auth login youtube
youtube oauth-token: the token shown after the browser sign-in
  where to get it: the provider's developer console
youtube oauth-token set
youtube: stored oauth-token
youtube: signed in
$ facet auth youtube
youtube: signed in
```

A package that is not installed is refused (`not_installed`, exit 7, with
`facet pull <package>`). The verb's temporary directory is removed in every
case, so the tokens it wrote exist only in the encrypted vault afterwards.

### `facet auth logout [<package>]`

Removes every stored sign-in secret of a package at once, with no
per-secret questions. With a package it resolves that package the same way
the login path does — it must exist, be installed (including an outdated
version) and declare an `auth` verb — then removes every declared secret
that currently holds a value in
one step through `facet secret rm`'s path. With no package, at a terminal,
it first offers each installed package holding at least one stored secret,
one at a time: a single choice with nothing preselected, ending in a
`done` row. A package whose installed version is older than the registry's
is listed with the same suffix, `, outdated: facet pull <package>`, and
can still be signed out: the stored secrets it declared are removed
locally. A blank answer, EOF or `done` removes nothing and exits `0`,
and a package holding no stored secret stays a no-op that reports
`removed: []`. Afterwards it prints `<package>: removed a, b, c`, then the
local-only notice and the `facet auth login <package>` hint.

Logout is local only. It removes stored secrets and never calls the network,
so it never revokes anything server-side: a token already issued stays valid
at the provider until it expires. Signing back in is `facet auth login
<package>`.

```console
$ facet auth logout x
x: removed oauth-token, oauth-secret
removed on this machine only; nothing was revoked on the server
sign back in with `facet auth login x`
```

With a package `logout` never prompts, so it also works under `--json`
(the data keeps its `package`, `removed`, `path` shape); with no package
the missing `<package>` is `invalid_input`, exit 2, and off a terminal it
refuses with `confirmation_required`, exit 11, instead of guessing. As a
locking verb it accepts `--no-wait` and `--wait-timeout`.

Lock: exclusive; `login` holds it around each store and the sign-in,
`logout` around the removals. Exit codes: `0` (including a cancelled choice,
`nothing changed`, `nothing stored`, or no package declaring a secret); `2`
an unknown package, a returned name the manifest did not declare, bare
`facet auth --json` or `facet auth login --json` (missing `<package>`), or
bare `facet auth logout --json`; `7` the package is not installed; `9` the
verb crashed or returned no `secrets` map; `11` bare `facet auth`,
`facet auth login` or `facet auth logout` with no terminal to choose on.
With a package, `--json` or off a terminal still refuses a package with no
`auth` verb.

## `facet doctor`

Questions about the tool: facet's nine own checks, then, per target, the
readiness checks and the package's `doctor` verb at two depths — `quick`
(about 10 s, writes nothing), which runs by default, and `full` via `--full`
(up to 30 s, a throwaway output that facet removes; it also starts each
package's server and runs it once). It reports; it never downloads or
repairs.

Flags: `--full` (the full depth), `--quick` (accepted; the default; both
flags together are `invalid_input`, exit 2), plus a target: nothing (facet
and every installed package), a package name, or a capability id. On a
terminal, stderr carries one live `checking <package> (n/total)` line per
package (`, full` with `--full`), erased before the report is printed;
a pipe and `--json` stay silent. The
`secrets` check lists every credential the package declares with whether it
is set — never a value — and fails on a required one that is not stored with
the exact `facet secret set` or `facet auth` command; it never gates a pull
or a run. The readiness list ends with `shared_modules`, which reports a stale `facet_lib`
copy with the fix `facet pull <package>`; a stale copy also fails the
`installed` check, so `facet doctor <package>` exits non-zero until the pull
runs. Just before it, `browser` reports a
declared Chromium extraction whose `.facet-verified` marker does not hold the
declared sha256 or whose executable is missing, with the same fix, and
`ffmpeg` reports a declared FFmpeg extraction whose `.facet-verified` marker
does not hold the declared sha256 or whose `bin/ffmpeg` or `bin/ffprobe` is
missing, with the same fix. A package that declares `[engine.server]` reports a missing or
unverified checkout under `installed`, also with the fix `facet pull
<package>`; the server is probed, never started. A package that declares
`[engine.source]` reports its missing or unverified checkout the same way,
as the `source` check. A package that declares
`[engine.node]` reports a missing or unverified extraction, or a staged
runner that is not current, under `installed` with the same fix; a
verified runtime the host cannot execute is not pull-fixable. An installed
`python-env` or `node` package whose files changed in the registry since
the pull reports under `installed` as `the package's files changed in the
registry since it was installed`, with the fix `facet pull <package>`.
None of these gates a run by itself. The `gpu` check reads three sources: the
NVIDIA `nvidia-smi` binary on `PATH` (or, on WSL2, the driver's own
`/usr/lib/wsl/lib/nvidia-smi` when `PATH` misses it), the amdgpu sysfs
under `/sys/class/drm`, and, on WSL2 only when sysfs finds no AMD card, the
display adapters listed through `/usr/lib/wsl/lib/libdxcore.so` (falling back
to the Windows display-adapter registry key). `doctor` and the plan read the
same three sources, so a host whose driver keeps the binary off `PATH` still
reports the GPU's name, total and used VRAM instead of `none`, and a package
that requires a GPU no longer refuses for want of one it has. A card found
through the WSL2 route reports its name with a ` (WSL2)` suffix and zero used
VRAM. For an AMD card found through WSL2 the package's server and runner get
`HSA_ENABLE_DXG_DETECTION=1` and `ROCPROFILER_REGISTER_ENABLED=0`, and `LD_LIBRARY_PATH`
keeps its value and appends the directories named by `FACET_ROCDXG_LIB` (a list
separated by colons, when set), `/opt/rocm/lib` and `/usr/lib/wsl/lib`, the ones that
exist. Any other machine gets its environment unchanged. `doctor` and `facet pull`
refuse before any download when `librocdxg.so` or `libatomic.so.1` cannot be found,
or when `/dev/dxg` or `libdxcore.so` is missing or unreadable, and name the fix:
for `librocdxg.so`, the machine owner runs `wget https://github.com/ROCm/librocdxg/releases/download/v1.2.2/rocdxg-roct_1.2.2_amd64.deb && sudo dpkg -i rocdxg-roct_1.2.2_amd64.deb`,
or, without root, unpacks that `.deb` with `dpkg -x` into a folder and sets
`FACET_ROCDXG_LIB` to its `opt/rocm/lib`; for `libatomic.so.1`, the machine owner runs
`sudo apt install libatomic1`, or, without root, runs `apt-get download libatomic1`,
unpacks it with `dpkg -x` into a folder and adds its `usr/lib/x86_64-linux-gnu` to
`FACET_ROCDXG_LIB`; for the device and `libdxcore.so`, run `wsl --update` in Windows
and update the AMD driver. facet never downloads, installs or uses `sudo` for these
libraries. The plan reads the GPU only when a
package in it needs one. After a successful `nvidia-smi` reading, a later timeout
(over ten seconds) or the sixty-second cool-down that follows keeps answering with
that last good reading for the rest of the process without waiting for the driver
to finish. When there has been no good reading yet and `nvidia-smi` did not
answer, `find`, `pull`, `run` and `doctor` treat the GPU as unknown and say
`could not read the GPU now, try again: nvidia-smi gave no usable answer yet`
(with both limits) instead of saying the GPU is missing; `pull` and `run`
fail with `lock_busy` (exit 6, so a retry later can succeed) and `find`
keeps GPU capabilities marked runnable with that message as the reason. A real
absence where `nvidia-smi` answers with no GPU still reports no GPU as before. A
backend-owned model (`backend = true`,
served by the backend,
never fetched) needs no download: the `models` check stays ok and notes
`backend-owned: <id>`, while a missing acceptance is a warning on the
`licenses` check with its `facet license accept <model>` command (exit 4
comes only from a run that uses the model).

```console
$ facet doctor
healthy
depth: quick
--full also starts each package's server and runs it once
facet:
  ✓ python: python 3.13.12
  ✓ uv: uv 0.13.5 (x86_64-unknown-linux-gnu)
  ✓ home: /tmp/opencode/facet-docs exists, is writable, and is POSIX
  ✓ state: every state file parses
  ✓ lock: free
  ✓ registry: 3decd7089bfbc7196d08851df7221c4ccf76d635: at the pinned commit, validates
  ✓ disk: free 635.44 GB at /tmp/opencode/facet-docs
  ✓ orphans: no orphaned environments, servers or models
  ✓ gpu: none
ascii (installed):
  ✓ compatible: requires_facet >=0.1.0b1,<0.2 satisfied by facet 0.1.0b3, protocol 1
  ✓ platform: linux in [linux]
  ✓ ram: total 19.53 GB, available 16.49 GB, need 1.0 GB
  ✓ disk: free 635.44 GB, need 0.00 GB (1.01 GB already installed)
  ✓ gpu: none
  ✓ host_libs: the package needs no host libraries
  ✓ wsl_amd_libs: not a WSL2 AMD package
  ✓ installed: installed at /tmp/opencode/facet-docs/envs/ascii/0.1.0
  ✓ licenses: no model requires acceptance
  ✓ secrets: no secrets declared
  ✓ models: 1 model(s) present
  ✓ browser: no browser declared
  ✓ ffmpeg: no ffmpeg declared
  ✓ shared_modules: no shared modules declared
  ✓ imports: PIL 13.0.0, numpy 2.5.4, pyfiglet 1.0.4 import
  ✓ figlet_font: dos_rebel is installed with pyfiglet
  ✓ mono_font: sometype-mono 64308 bytes, opens with Pillow
ffmpeg (installed):
  ✓ compatible: requires_facet >=0.1.0b1,<0.2 satisfied by facet 0.1.0b3, protocol 1
  ✓ platform: linux in [linux]
  ✓ ram: total 19.53 GB, available 16.44 GB, need 1.0 GB
  ✓ disk: free 635.43 GB, need 0.00 GB (1.01 GB already installed)
  ✓ gpu: none
  ✓ host_libs: the package needs no host libraries
  ✓ wsl_amd_libs: not a WSL2 AMD package
  ✓ installed: installed at /tmp/opencode/facet-docs/envs/ffmpeg/0.1.0
  ✓ licenses: no model requires acceptance
  ✓ secrets: no secrets declared
  ✓ models: the package has no models
  ✓ browser: no browser declared
  ✓ ffmpeg: no ffmpeg declared
  ✓ shared_modules: no shared modules declared
  ✓ binary: ffmpeg 7.0.2-static at ffmpeg-linux-x86_64-v7.0.2
  ✓ encoders: flac, libmp3lame, libopus, pcm_s16le
  ✓ imports: numpy 2.5.4, pyloudnorm 0.2.0, soundfile 0.13.1
```

An experimental package's heading reads `<name> (installed, experimental):`
or `<name> (not installed, experimental):`, and its `--json` section
carries `experimental: true` (omitted when false).

When the package lists `experimental_vendors` and the card facet would use is
of one of those vendors, its section prints the warning `<package> is
experimental on AMD GPUs: it has not been run on this card yet` (in `--json`,
the same text in `warnings`). It never changes the exit code.

Every failing line carries `→ fix: <command>`. Exit codes, in order of the
first failing class: `0` healthy; `5` `machine_cannot` (a facet check, a
readiness check, or a package doctor check); `4` `license_not_accepted`;
`7` `not_installed`; `9` `runner_failed` (a doctor verb crashed).

A model whose licence is not accepted yet is a warning, not a failure. Its
`licenses` and `models` rows pass and name the model with the exact
`facet license accept <model>` command, and the same text appears in
`warnings`. So a package whose only gap is a pending licence exits `0`
(or `7` if it is not installed). The run that uses the model still refuses
with `license_not_accepted` (exit 4) until it is accepted.

Each facet check carries a `severity`: `error` for every check except
`orphans`, which is `warning` when it lists orphaned environments, servers
or models (fix `facet clean`); a warning never changes the exit code. With
no target, every failing `error` facet check counts toward `machine_cannot`.
With a target (a package or a capability id) the exit code comes from that
package's section alone: every failing facet check, an unreadable registry
included, is reported as a warning instead. The `--json` data has a
top-level `warnings` list, always present and empty when there is nothing to
report, with one `{name, detail, fix}` entry for each failing facet check
that does not count toward the exit code. The text output prints one
`warning: <name>: <detail> (<fix>)` line per entry after the facet section.

With `--json`, `facet doctor` exits nonzero if and only if its envelope reports
`ok:false`; an unhealthy envelope keeps `data` (with `data.healthy:false`)
and carries no `error`. The `lock` check inspects both `state/lock` and
`state/run.lock`: a held lock passes and names its live holder (falling
back to `state/run.lock.json` when an exclusive run holds `state/lock`
shared), while a free lock with a leftover or stale `state/lock.json` or
`state/run.lock.json` fails with `remove <path>` as its fix. Lock: shared.

## `facet check`

Content only: re-verifies an asset against its record — the bytes have not
changed, and the runner's `verify` verb still passes with the same
metrics. It never judges a machine.

Flags: none; the argument is the asset or its `<asset>.facet.json` record.

```console
$ facet check /tmp/opencode/facet-docs/assets/canopy.txt
/tmp/opencode/facet-docs/assets/canopy.txt passed
$ facet check /tmp/opencode/facet-docs/assets/canopy.txt --json
{"contract":1,"data":{"asset":"/tmp/opencode/facet-docs/assets/canopy.txt","capability":"ascii.banner","fresh":{"metrics":{"columns":60,"rows":9},"passed":true,"thresholds":{},"verifier":"ascii-pyfiglet"},"passed":true,"recorded":{"metrics":{"columns":60,"rows":9},"status":"passed"},"settled":true,"warnings":[]},"facet":"0.1.0b3","ok":true}
```

The argument is the asset or its record; the printed line and `data.asset`
carry the same path, resolved. `fresh` carries the new verification next
to the `recorded` one, `settled` is a boolean (`false` only while a `post`
receipt stays in `processing`), and `warnings` is always a list (empty when
there is nothing to report); text output prints a `warning: <text>` line for
each warning.

When the asset is a `post` receipt in `processing`, `facet check` reads it
back first and settles it when the network finishes:

- If the read-back is `published`, `draft`, `private` or `scheduled` and its
  media count equals the receipt's `sources` count, the check passes (`0`,
  `settled: true`) at any age and rewrites the receipt with that state and
  `verified_at` set to the current UTC time (updating the sibling record).
- If the read-back is still `processing` within 24 hours of `sent_at` (UTC),
  the check passes (`0`, `settled: false`), leaves the receipt as it is,
  adds `still processing` to `warnings` and prints `warning: still processing`.
- Any other read-back within 24 hours fails (`3`, `ok: true` with
  `passed: false`, `settled: false`) and keeps the receipt in
  `processing`.
- Any non-settled read-back more than 24 hours past `sent_at` fails (`3`,
  `ok: false` envelope carrying `data` and error `verification_failed` with
  `the upload has been processing for more than 24 hours; check the network`)
  and moves the receipt to `unknown` (`settled: true`, `verified_at: null`),
  which can be checked again later.

A record
whose asset is not installed re-installs nothing: `not_installed` (7) with
`facet pull <package>`. The package's server starts for verify only when
the asset's capability declares `verify_uses_server = true` in the
manifest (default `false`); otherwise the runner gets no
`FACET_SERVER_URL`, the same environment as a quick doctor. A package whose files changed in the registry since
the pull is refused the same way, with
`<package> <version> changed in the registry since it was installed` —
`check` never verifies with stale code. Lock: taken per the package manifest
(shared or exclusive), always waiting with the defaults — `check` rejects
the waiting flags.

Exit codes: `0` when the fresh verdict passes (including a `processing`
receipt whose read-back is still `processing` within 24 hours); `3`
`verification_failed` when it does not (the envelope stays `ok: true` except
when a `processing` receipt times out past 24 hours, which emits `ok: false`
with `data`);
`2` a missing file or a record whose capability is unknown; `4` a model
whose acceptance lapsed; `7` the package is not installed, or its files
changed in the registry since the pull.

## `facet run`

The verb that makes things: `facet run <capability> <piece.toml | ->`.
A piece is a TOML file such as `facet example <capability> <folder>`
copies and prints the command for, or hand-written; `-` reads the piece
as JSON on stdin instead. It validates the
piece against the capability's inputs first — before any pull, install or
gate, so an invalid piece is refused with `invalid_input` (exit 2) and
nothing is installed — then pulls the package if needed, runs the tool in
the package's own environment, verifies every asset, and writes the
records.

Flags: `--out DIR` (default: the piece's directory), `--no-verify`,
`--no-pull` (fail `not_installed` instead of pulling an absent or changed
package), `--timeout SECONDS` (kill the runner's process group),
`--ephemeral` (install for this run, remove the environment after),
`--dry-run` and `--yes` (outward and paid capabilities only, see below), and
`-v`/`--verbose`.

When the package lists `experimental_vendors` and the card facet would use is
of one of those vendors, `facet run` prints the warning `<package> is
experimental on AMD GPUs: it has not been run on this card yet` on stderr,
and its `--json` envelope carries the same text in `warnings`. The run goes on:
the warning never refuses and never changes the exit code.

### A paid capability

A capability with `paid = true` writes ordinary files but spends the person's
own money on their provider account. Its run starts with a quote: the runner's
`dry-run` verb answers the amount, the currency and the basis it was worked out
from, and facet prints it as `quote: ... nothing spent`.

`facet run <piece> <capability> --dry-run` prints the quote and exits `0`. It
writes no asset and needs no key. A real run shows the quote and asks at a
terminal; anything but yes spends nothing and exits `0`. Without a terminal, or
with `--json`, a real run needs `--yes` and otherwise exits `11`. With `--yes`
the run goes on as any file capability does: the assets are verified (unless
`--no-verify`) and placed, and `data.quote` records what was agreed.

`--no-verify` stays refused for an outward capability only. On a paid capability
it is accepted and skips the verify verb, as it does for any file capability,
and the records say so.

A real paid run never replaces an existing result. When the output folder
already holds this capability's result, the run exits `2` (`invalid_input`)
before the provider is called and before any quote is shown as accepted. The
message names the folder; pass `--out` with an empty folder to keep both. A
`--dry-run` into such a folder is allowed, because it writes nothing.

### An outward capability

A capability of kind `post` is outward: it sends the piece out rather than
writing a file. Two flags shape a run of one, and both are refused on any
other capability with `invalid_input` (exit 2):

- `--dry-run` calls the runner's `dry-run` verb. It sends nothing, writes
  nothing into the output folder, and shows what would be sent per post: the
  rendered text, the media, the target account, warnings (the network's
  length, a link that raises the cost) and the runner's cost estimate. At a
  terminal it prints those lines; with `--json` it is `data.preview` and
  `data.dry_run: true`.
- `--yes` sends without asking. Without it, a run at a terminal shows the
  dry-run preview and asks; anything but yes prints `nothing sent` and exits
  `0`. With `--json` or without a terminal it fails with
  `confirmation_required` (exit 11) and the preview in `error.details`.
  No other flag or setting implies `--yes`.

A real outward run writes a **receipt** beside the piece's other outputs —
`<piece>.post.json`, or `<capability>.post.json` for a piece read from
stdin — and its record, exactly like any other asset:

```console
$ facet run bluesky.send talk.toml --yes
talk.post.json talk.post passed
out .
```

The receipt names the network, the account, the post ids and URLs, the state
the network answered (`published`, `draft`, `private`, `scheduled`,
`processing`, or `unknown` when the network forbids read-back), the
source assets with their record hashes, the cost as the runner reported it,
and `sent_at`/`verified_at` as ISO 8601 in UTC. A part of the send that failed
(a thumbnail, a playlist, a caption) is kept in the receipt's `warnings` list,
present only when there is one. Each warning is printed to stderr as
`! <warning>`, written to the run log, and listed in the send's `--json`
`data.warnings`; secret values in the text are masked first. The summary line
then reads `published with N warning(s)` instead of `published`, so a part
that failed is never reported as a clean publish. Verification reads the post
back: it passes only when the state and the media count match, so a post the
network holds as a draft is never reported as published, while a network that
forbids read-back passes when both `run` and `verify` answer `unknown`.
When either `run` or the read-back right after a send answers `processing`,
the receipt is kept with `state: "processing"` and `verified_at: null`, the
run exits `0` and prints `the upload is still being processed; run facet
check on the receipt later`; `facet check <receipt>` settles it once the
network finishes handling the upload.
`--no-verify` is refused for an outward capability (exit 2).

Before anything is confirmed or sent, a real run refuses an output folder
that already holds its receipt: `invalid_input` (exit 2), the hint naming
both ways to send it again on purpose — remove the receipt, or choose
another output folder with `--out`. A dry run still renders its preview and
adds a warning. facet never retries an outward run; when the runner reports
that a request left but a later step failed, the receipt is kept with
`state: "unknown"` and the error says the post may exist and where to
check.

A package that talks to a network declares its credentials (see
[adding-a-package.md](adding-a-package.md#secrets)). A dry run needs none:
it sends nothing and previews without an account, warning for each required
secret that is not stored. A real run requires them: it refuses one whose
required secret is not stored before the runner starts — set them with
`facet secret set` or `facet auth`.

An install this run does itself follows the `facet pull` rules: the live
phase line at a terminal and the one line naming the package, its version,
size and time when it finishes; one plain `start`/`end` line per phase
without one; nothing extra on stderr with `--json`; and the detailed
transcript — the plan and uv's resolution — on stderr only with
`-v`/`--verbose`. The transcript always goes to the run log.

An installed package whose files changed in the registry since the pull is
rebuilt before the run, exactly as an absent one; with `--no-pull` it fails
with `<package> <version> changed in the registry since it was installed`
and the hint `run facet pull <package>, or drop --no-pull`.

For a package that declares `[engine.server]`, the run probes the tool's
health endpoint and, when nothing answers, starts it on a free port, points
the client at it with `FACET_SERVER_URL`, and stops its whole process group
when the run ends — a server lives for one run, never as a daemon.

For a package that declares `[engine.source]`, the runner's environment
carries `FACET_SOURCE_DIR` with the path of its pinned checkout; the runner
puts it on `sys.path` itself.

A package that declares a required secret (`[[secrets]]` with
`required = true`) refuses a real run whose value is not stored, before any
pull and before the runner starts: `machine_cannot` (exit 5) naming the missing
secret and the exact `facet secret set <package> <name>` — or
`facet auth <package>` when the package provides that verb. The runner
receives its own set secrets as `FACET_SECRET_<NAME>` variables and never
another package's, and any stored value it prints is replaced with `***`
before facet keeps or shows that output — except a sign-in address the
runner announces with `announce_url`, which facet shows unmasked on stderr
(and still keeps and logs masked).

```console
$ facet run ffmpeg.normalize normalize.toml
take-voice.wav take-voice passed
out .
```

The piece is a TOML table with one `inputs` map — data, never code:

```toml
# normalize.toml
[[inputs.clip]]
name = "take-voice"
audio = "take-raw.wav"
```

A piece may declare `ai_generated` as a top-level boolean key: `true` marks
every source of the piece generated, `false` marks none as generated even
when a record says a model made it (facet then prints one line saying the AI
label was not sent because the piece declares `ai_generated = false`), and
omitting it keeps the value facet inherits from each source's record. Any
other value is refused.

An invalid piece fails before anything is written, listing every problem
at once:

```console
$ facet run ffmpeg.normalize empty.toml
invalid inputs for ffmpeg.normalize
clip: required
$ facet run ffmpeg.normalize empty.toml --json
{"contract":1,"error":{"code":"invalid_input","details":{"errors":[{"field":"clip","problem":"required"}]},"hint":"clip: required","message":"invalid inputs for ffmpeg.normalize"},"facet":"0.1.0b3","ok":false}
```

Each entry in `details.errors` carries `field` and `problem`; a `pattern`
failure also carries the field's manifest `description` as `rule` when it is
non-empty, and the hint repeats one `<field>: <rule>` (or `<field>:
<problem>`) line per error.

With `--json` on success, `data` carries `capability`, `out_dir`,
`pulled`, `downloaded_bytes` and one full record per asset. Failed assets
and their records are kept so an agent can inspect them. When an asset
fails verification the envelope is `ok:false` with both that `data` and an
`error` of code `verification_failed` (`message` lists each failed asset
with its recorded `<metric> <measured> (threshold <T>)` reason and states
`Delivered to <out_dir>.`, `details.assets` lists the failed asset paths,
`hint` is `facet check <first failed asset>`), the run log records one
warning line per failed asset with the same reason, text output appends the
reason to the failed asset's line when the record carries metrics before `out <dir>`, and the exit code is
3; `facet example --run` inherits the same envelope. Lock:
every run holds `state/lock` shared, so `update`, `pull`, `remove` and
`clean` wait while it runs; a first-time install takes `state/install.lock`
and does not wait behind a render. An `--ephemeral` environment is removed
at the end of the run only when nothing holds `state/lock`; otherwise it is
recorded and the next `remove`, `clean`, `update` or `pull` removes it, and
the run still returns its result at once. A non-dry run of an `exclusive`
package also takes `state/run.lock` exclusively to serialize against other
exclusive runs, while light runs and every `--dry-run` start without waiting.

Exit codes: `0` every asset passed; `3` an asset was made but failed its
check; `2` bad arguments, an invalid piece, an unknown capability, a runner
that rejected the input, or an asset that would overwrite a path input of the
same run; `4` a model the
piece selects needs acceptance — only the gated models the piece actually
selects are required (see [licenses.md](licenses.md)); `5` the machine
gate refuses, including a required secret that is not set (the hint names
`facet secret set` or `facet auth`); `7` `--no-pull` on an
absent or changed package; `9` the runner crashed or broke the protocol.

A run whose runner exits non-zero before it writes any file leaves no
`.facet-tmp-*` folder in the output folder: facet removes the run's temporary
folder and does not list it in `state/leftovers.json`. A run that wrote a file
before it failed keeps that folder and records it there, for `facet clean` to
remove.

## `facet example`

Copies a capability's bundled example — a working piece the package ships
under `examples/` in the registry snapshot — into a folder, with every
file and folder its inputs reference, so a person has something to run
and preview. The destination defaults to `./<capability with dots as
dashes>`; an existing non-empty destination fails instead of mixing.

```console
$ facet example kokoro.speak
laboratorio.toml
facet run kokoro.speak /home/you/work/kokoro-speak/laboratorio.toml --out /home/you/work/kokoro-speak/out
```

The destination prints resolved to an absolute path, so the next command
runs as-is from anywhere.

The printed files are what was copied, then the exact next command.
`--list` prints every example of the capability instead of copying, and
`--name NAME` copies the example with that file stem. With `--run` facet
also runs that next command — through the same code path as `facet run`,
which installs a missing package — and with a terminal it then previews
the first asset exactly as `facet preview` shows it. `--out DIR` picks
the asset directory for `--run` (default `<dest>/out`); `--no-open`
passes through to the preview.

When `--run` does not open the preview — no terminal, `--no-open`, or
`--json` — the text output ends one line after `out <dir>`, naming the
path `facet preview` takes for the run's first asset:

```console
$ facet example kokoro.speak --run
laboratorio.toml
facet run kokoro.speak /home/you/work/kokoro-speak/laboratorio.toml --out /home/you/work/kokoro-speak/out
laboratorio.wav laboratorio passed
out /home/you/work/kokoro-speak/out
preview: facet preview <first asset>
```

With `--json`, `data` carries `dest`, `piece` and `files`, and with
`--run` it adds the run's data under `data.run`, the same command as
`data.preview_command`, and stops there; a `--list` answer carries
`capability` and `examples` instead, each example with its `piece` stem
and registry `path`.

Lock: none for the copy; with `--run` the run takes the lock per the
package manifest, like `facet run` itself. The copy accepts the lock
waiting flags only because `--run` passes them through to the run.

Exit codes: `0` clean (with `--run`, the run's exit code); `2` an unknown
capability, a capability with no example, a `--name` with no example of
that stem, or an existing non-empty destination — the no-example message
names the capability and lists the capabilities of that package that do
have examples.

## `facet preview`

Shows one asset, or a whole folder as one gallery: to an agent as data, to
a person through the capability's viewer — see [preview.md](preview.md).
The preview never starts the package's server, even for a capability with
`verify_uses_server = true`. A `document` asset takes the same route: the
viewer is served on 127.0.0.1, the printed URL is its
`http://127.0.0.1:<port>/viewer/index.html?asset=<name>` page — never a
`file://` URL — the PDF is served at `/asset/<name>`, and the `--json`
`images` array carries the page PNGs, at most 10, with the `preview`
object saying `page_count` and `truncated` one way or the other.

A fresh preview — one whose file is not older than the asset — is shown
without the package: the finished piece already holds what the viewer
needs. Only a preview that must be rebuilt asks for the package, and with
it gone fails with `not_installed` and the hint `facet pull <package>`.

The argument is optional. A folder, or no argument at all (the current
directory), previews every asset below it that has a sibling record as one
gallery; `--json` lists them in path order, the served gallery shows them
newest first — see [preview.md](preview.md). Starting the gallery starts no
runner and each asset is `fresh`, `stale` or `missing`. Opening a `stale` or
`missing` card whose package is still installed builds its preview through
the runner's `preview` verb; a failed build answers 500 and leaves the card.

A gallery card may offer tool buttons from installed packages: each card's
`tools` lists the `{"package", "label"}` entries whose
`preview_tool.accepts` matches it, and `/gallery.json` also carries the
`tool_token`. `POST /tool/<n>/<package>` starts that package's long-running
`serve` verb for the card's asset — `inputs` of `asset`, `port` and `token` —
and answers `{"url"}` once the tool's `/health` turns healthy (up to 15 s),
or 502 with the tool's last lines. The request needs the gallery's own
`X-Facet-Token`, this server's `Origin` when present, and
`127.0.0.1:<port>` as `Host`; anything else gets 403. Stopping the gallery
stops the tools it started. `facet preview --json` and the one-asset
server are unchanged.

Flags: `--no-open` (print the viewer URL only), `--port PORT`,
`--idle-timeout SECONDS` (stop the server after idle; default 600),
`--kind KIND` (folder mode only: keep one asset kind).

```console
$ facet preview assets/canopy.txt --json
{"contract":1,"data":{"asset":"assets/canopy.txt","images":[],"preview":{"fields":{"columns":60,"font":"dos_rebel","rows":9},"kind":"text","preview":1,"summary":"DOS Rebel · 60×9"},"record":{"name":"canopy","kind":"text","…":"the full record"}},"facet":"0.1.0b3","ok":true}
$ facet preview out/thesis.pdf --json              # a document: pages ride on images
{"contract":1,"data":{"asset":"out/thesis.pdf","images":["/abs/out/preview/page-01.png","…","/abs/out/preview/page-10.png"],"preview":{"kind":"document","page_count":11,"pages":["preview/page-01.png","…","preview/page-11.png"],"preview":1,"summary":"a footnoted draft","truncated":true},"record":{"name":"thesis","kind":"document","…":"the full record"}},"facet":"0.1.0b3","ok":true}
$ facet preview assets/canopy.txt --no-open
http://127.0.0.1:39651/viewer/index.html?asset=canopy.txt
$ facet preview out/thesis.pdf --no-open           # a document: its viewer, same route
http://127.0.0.1:39651/viewer/index.html?asset=thesis.pdf
$ facet preview pieces --kind image --json         # a folder: one entry per asset
{"contract":1,"data":{"assets":[{"asset":"caja/caja-product.png","bytes":48213,"capability":"conjure.image","created":"2026-11-12T10:04:11Z","duration_s":null,"facet":"image","kind":"image","preview":{"preview":1,"…":"the parsed preview"},"preview_state":"fresh","verified":true},"…"],"folder":"pieces"},"facet":"0.1.0b3","ok":true}
$ facet preview pieces --no-open                    # the gallery page, one server
http://127.0.0.1:39651/gallery/index.html
```

Lock: none.

Exit codes: `0` (data, or the server started and stopped cleanly again);
`2` a missing asset, a folder with no assets left, or a record whose
capability is unknown; `7` the package is not installed and the preview
must be rebuilt; `9` its `preview` verb broke the protocol.

## `facet review`

Lists, records, reviews and resolves a person's correction marks beside an asset:
"at 12.4 s, «muellemente» sounds bad". The marks live in
`<asset>.review.json`, a `{"review": 1, "marks": [...]}` document beside
the asset like its preview file. The file is not part of the asset: it
changes neither the asset's id nor its record, and `facet check`,
`facet prune`, `facet clean` and `facet doctor` ignore it.

Each mark carries an id (`m1`, `m2`, … — the next integer of that file,
never reused), the `asset_id` it was made on, the locator, the `text`
(1 to 2000 characters), an `author` (`person` unless `--author` says
otherwise, 1 to 200 characters), a `status` (`pending`, `observed` or
`approved`, and `resolved` once closed), the UTC `created` time,
`updated` once the review records what it found, a `note` while the
mark is `observed`, and once resolved, a `resolved` entry with the time,
an optional note, and the corrected asset's id. A mark starts as
`pending`; `observed` needs a `--note` saying what is wrong.

The locator depends on the asset's kind. Audio and video take
`--at SECONDS` with optional `--to SECONDS` (later than `--at`),
seconds from the start of the asset. Images take `--point X,Y` or
`--box X,Y,W,H` in the image's own pixels from the top left. A locator
outside the recorded duration or size is refused, and any other kind is
refused naming the supported kinds — both `invalid_input`. `add`
requires exactly one locator form.

```console
$ facet review add out/voice.wav --text "muellemente sounds bad" --at 12.4
m1 pending {"t_s": 12.4}: muellemente sounds bad
$ facet review out/voice.wav
m1 pending {"t_s": 12.4}: muellemente sounds bad
$ facet review status out/voice.wav m1 observed --note "muellemente sounds bad"
m1 observed {"t_s": 12.4}: muellemente sounds bad (muellemente sounds bad)
$ facet review resolve out/voice.wav m1 --in out/voice-fixed.wav --note retry
m1 resolved {"t_s": 12.4}: muellemente sounds bad -> <fixed-asset-id> (retry)
```

An asset with no marks yet prints `no marks`.

- `facet review <asset>` (or `facet review list <asset>`) lists the
  marks in id order; `--open` keeps only the unresolved ones
  (`pending`, `observed`, `approved`), `--pending` keeps only the ones
  still waiting for review.
- `facet review add <asset> --text TEXT [--author NAME]` records the
  correction as a pending mark.
- `facet review status <asset> <id> {approved, observed, pending}
  [--note TEXT] [--author NAME]` records what the review found;
  `observed` needs a non-empty note, the other states keep no note, and
  a resolved mark is refused.
- `facet review resolve <asset> <id> --in <corrected-asset>
  [--note TEXT]` closes an unresolved mark; the corrected asset needs a
  record and an id of its own.

Every verb takes `--json`: the list answers
`{"asset", "asset_id", "marks"}` with each mark as stored, plus
`stale: true` on an unresolved mark whose `asset_id` is no longer the asset's
current id; `add`, `status` and `resolve` answer the mark. Nothing is sent
anywhere. Lock: none.

Exit codes: `0`; `2` a bad locator, an empty or over-long text, a bad
author, a bad status, `observed` without a note, an unknown mark id, a
mark on an asset without a record, changing or resolving a resolved
mark, or a corrected asset without a record or with the same id as the
mark's.

## `facet license`

See [licenses.md](licenses.md) for the whole picture.

```console
$ facet license list
termsy-weights CC-BY-NC-4.0 not accepted
```

- `facet license accept [<model-id>]` — accepts in the terminal. With an id,
  facet asks for that exact id back; with no id at a terminal it opens the
  wizard, which lists the pending models to pick with the arrow keys (or
  `done` to quit), shows the chosen terms in a panel and asks for the id.
  An empty answer cancels, recording nothing. The positional is optional
  and shown as `<model-id>`; off a terminal, with `--json` or with `--yes`
  it must be given. Ctrl+C exits with code 130, printing `cancelled`.
- `facet license accept <model-id> --yes` — accepts without asking, for an
  agent a person directs.
- `facet license list` — every model requiring acceptance, with status.
  `list` takes no lock and prints nothing when none does.

`accept` holds the lock exclusively, once per acceptance. Exit codes: `0`
(recorded, cancelled at the prompt, or nothing to accept); `2` an unknown
model (lists the known ones in `details.known`), a mistyped confirmation
(nothing is recorded, and the message names the expected id), or no model
with `--yes`, `--json` or no terminal (the message names the pending ids
and `facet license accept <model-id>`); `10` `license_needs_person` when a
named model is accepted not on a terminal and without `--yes`.

## `facet remove`

Removes every environment and server or source checkout of one package. The models
stay — downloading them again is the expensive part; `--models` deletes
them too, but only those no other installed package lists.

Flags: `--models`.

```console
$ facet remove ascii
/tmp/opencode/facet-docs/envs/ascii/0.1.0
freed 86478727 bytes
```

When the package keeps its own data under `<home>/data/<package>/`, the
output adds a `kept <path> (the package's own data; delete it by hand to
discard it)` line: that directory is never deleted by facet. With `--json`
the same directory is in `data.kept`, a list that is absent when the
package has no data directory yet.

Removing an uninstalled package is a no-op with exit 0, so a script may
remove twice. Lock: exclusive.

Exit codes: `0`, always the no-op case included; `2` an unknown package
name is not an error here — a package not in the registry is a no-op too;
`6` the lock is busy and `--no-wait` was given.

## `facet clean`

Removes what nothing uses and reports what it freed. Nothing is collected
on its own; this verb is the only garbage collector.

Flags: `--dry-run` (list what would go, delete nothing). Use `--dry-run`
first: its `uv-cache` entry is the size of the whole cache, while a real
sweep reports what pruning freed.

```console
$ facet clean --dry-run
/tmp/opencode/facet-docs/cache/uv 280264681 bytes uv-cache
would free 280264681 bytes
```

It removes stale environment versions, environments of packages the
snapshot no longer has, server and source checkouts that are stale,
unfinished or of a gone package, unlisted models, old snapshots, tmp scratch, kept
leftover directories of failed runs, logs older than 30 days, and prunes
uv's cache. Environments in the active snapshot are kept, and so is every
package's own data under `<home>/data/<package>/`: that directory is never
collected. Lock: exclusive.

Exit codes: `0`; `2` bad arguments; `6` the lock is busy and `--no-wait`
was given.

## `facet registry validate`

Validates a registry checkout or snapshot: every manifest, every runner
entry, every skill, every viewer, every model — all problems reported at
once, not only the first. Run it in a registry's CI before merging.

Flags: `--strict` reports drift (an overlong summary, an unknown key in a
package entry, capability, input or `i18n` table, or a secret whose
English `obtain` says `"Stored by facet auth login"` or `"Produced by
facet auth login"`, case-insensitive, without `produced_by = "auth"`,
reported as `secrets[N].produced_by: value: obtain says auth stores it`)
as errors instead of warnings; the argument is the directory.

```console
$ facet registry validate ../facetmedia-registry
$ facet registry validate ../facetmedia-registry --json
{"contract":1,"data":{"packages":["ascii","cad","ffmpeg","kokoro","whisper"],"path":"../facetmedia-registry","valid":true},"facet":"0.1.0b3","ok":true}
```

A clean registry prints nothing and exits 0 — no news is the clean news.
Problems print to stderr as `file: key: problem`, and with `--json` the
same list is in `details.errors`. Drift prints here as
`warning: <file>: <keys>: <problem>`, and with `--json` the same lines
are under `warnings`; `--strict` moves them into `details.errors`.
Other commands stay silent about drift: `facet update` and `facet doctor`
carry the count as `data.registry_warnings` and print at most one line
naming `facet registry validate` (see [the contract](contract.md)).
Unlike the user commands, which skip what
they cannot load, validate stays strict: a package needing a newer facet is
reported as `package.toml: requires_facet: needs facet ...`, a malformed
`index.toml` `min_facet` (not a PEP 440 version) as an error naming
`index.toml: min_facet`, an unknown
facet label table as `index.toml: facets.<name>: unknown to facet ...`, and
an `experimental` flag that disagrees with `index.toml` (where an omitted
index entry counts as `false`) as `package.toml: experimental: value:
disagrees with index.toml`, and a second capability claiming a tier already
recommended for its task as `package.toml:
capabilities.<name>.recommended.<tier>: already recommended for <tier>:
<first capability>`.
Lock: none.

Exit codes: `0` clean or drift warnings only; `2` problems found (drift
counts as problems only with `--strict`).
