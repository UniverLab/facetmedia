---
title: facet
description: Install creation tools in pinned environments and drive them through one verifiable --json contract.
order: 1
---

# facet

facet installs creation tools — text to speech, transcription, audio
editing, CAD, ASCII art — each in its own pinned environment, and exposes
them to people and agents through one verifiable `--json` contract: a
command that makes an asset, a record that proves what made it and that the
asset passes its own check. It is an **internal preview**: the interface may
change between betas.

Creating something means choosing twice, on two axes:

- A **facet** is a domain of creation that groups packages. v0.1 ships four
  facets: `voice` with kokoro and whisper, `audio` with ffmpeg, `cad` with
  cad, and `text` with ascii. The full table of packages lives in the
  registry's [package list](https://github.com/UniverLab/facetmedia-registry#packages),
  and every package documents itself in its own
  `packages/<name>/README.md` there, plus a package skill that
  `facet skill <package>` prints.
- A **kind** is the kind of asset a capability writes, and it picks the
  preview and the viewer that show it. The facets and the kinds are
  independent: `whisper.transcribe` belongs to the `voice` facet and writes
  the `text` kind, because a transcription is text even though the tool is
  about voice.

The packages live in [UniverLab/facetmedia-registry](https://github.com/UniverLab/facetmedia-registry),
a repository facet reads offline from one pinned commit. Every page in this
guide:

- [Command reference](commands.md) — every verb with its flags, lock
  behaviour and exit codes.
- [The `--json` contract](contract.md) — the envelope, the error code table
  and the asset record.
- [Previews](preview.md) — how facet shows an asset to a person or to an agent.
- [Review marks](review.md) — record a person's corrections beside an asset and resolve them.
- [Licences](licenses.md) — accepting model terms.
- [Adding a package](adding-a-package.md) — joining the registry as a
  package author.

## Install

```bash
uv tool install facetmedia
```

Supported platforms: Linux (x86_64) and WSL2 on Windows 10/11. The install
command works anywhere `uv` runs, but every other platform is refused on the
first command with `machine_cannot` (exit 5): native Windows is told to use
WSL2, and macOS is refused because no registry package runs there yet. A home
on a Windows drive such as `/mnt/c` is refused too. GPU packages need an
NVIDIA card unless their manifest lists `amd` in `gpu_vendors` (see
[adding a package](adding-a-package.md)); on WSL2 an NVIDIA card is the
Windows NVIDIA driver, nothing installed inside Linux.

## The first run

Pin the registry, then run the registry's own example — a short Spanish
narration with kokoro:

```bash
facet update --ref feature/v0.1
facet example kokoro.speak --run
```

`run` on a capability id is the shape of everything: it installs the
package if it is missing (a uv-managed Python, the exact `uv.lock` of that
package, its models downloaded once and hash-checked), validates the piece,
runs the tool inside that environment, verifies the asset, and writes the
record `<asset>.facet.json` beside it. Print the same run as one JSON
document with `--json`.

## Install a facet

`facet pull image` installs the packages of a facet that this machine can
run: it reads each package's declared platform, GPU, VRAM, RAM, disk and
host application, shows the plan with one reason per package, and asks
before installing more than one. `facet pull --package rembg` names a
single package when you want fine control. Use `--plan` to see what a pull
would do without installing anything. While a package installs, one live
progress line follows it through `environment`, `models` and `artifacts`;
when it finishes, that block becomes one line with the package's name,
version, size and time, and the pull closes with a total. Add `--verbose`
for the detailed working log instead, which is also written to the file
under `logs/`.

## Where things live

Everything facet installs or remembers lives under one directory, `~/.facet`;
nothing goes to the system. Set `FACET_HOME` to move it, `export
FACET_HOME=/data/facet`. The directory is created on first use:

```
~/.facet/
├── bin/                 # managed binary extractions, one per package version
├── browsers/            # shared Chromium builds, one per channel-revision
├── cache/uv/            # uv's cache (UV_CACHE_DIR)
├── data/                # one persistent data dir per package, never deleted by facet
├── envs/                # one environment per package version
├── logs/                # one debug log per invocation
├── models/
│   ├── direct/          # models with a url source
│   └── hf/              # Hugging Face cache (HF_HOME)
├── python/              # uv-managed Python interpreters
├── registry/            # extracted registry snapshots (one dir per commit)
├── secrets/             # encrypted vault (vault.enc, 0600) for every package's credentials
├── servers/             # pinned tool checkouts, one per package version and rev
├── state/               # registry.json, installed.json, update-check.json, leftovers.json, licenses.json, lock files
└── tmp/                 # scratch, same filesystem, for atomic renames
```

Environments are persistent and safe to keep: three locks share the work.
`state/lock` guards environments — every run holds it shared, so
`update`, `pull`, `remove` and `clean` wait while a run is using one.
`state/run.lock` serializes heavy runs: only a non-dry run under an
exclusive manifest takes it exclusively, so light runs and `--dry-run`
previews start without waiting while one runs. `state/install.lock`
serializes first-time installs: a package with no environment yet, and
the model fetch that belongs to it, take it together with a shared
`state/lock`, so they do not wait behind a render that uses another
package. An `--ephemeral` environment is removed at the end of its run
when nothing holds `state/lock`; otherwise the next `remove`, `clean`,
`update` or `pull` removes it. A crashed job leaves no stuck lock; the
kernel holds all three.
`facet remove` and `facet clean` are how disk comes back when you
want it back, with one exception: a package's own data under
`data/<package>/` — the state a package keeps between runs — survives both,
and deleting that directory by hand is the only way to discard it. Every
invocation leaves a debug log under `logs/<YYYY-MM-DD>/<run-id>.log`, and
state files are written through atomic renames, so a machine that powers off
mid-write keeps its state.

## Package versions and update notices

Versions are per package, never per facet. A successful pull records the
version it installed in `state/installed.json`, whatever the package's engine;
`facet remove` deletes the entry. The installed version of a package is its
entry's version, or — for a package installed before facet kept that file —
the snapshot's version when the package is installed.

`facet list` shows each package's version in the snapshot and, for an
installed package, the installed version; when they differ it adds
`update: <installed> → <snapshot>`. `--json` carries `installed_version` and
`update_available` per package.

While facet is being used — `pull`, `run`, `check`, `preview`, `list` and
`doctor` — it also looks for newer versions, at most once every 24 hours and
within a 3-second budget. It resolves the ref `facet update` pinned and reads
each installed package's manifest at that commit; when a version is newer, a
terminal gets one line on stderr after the verb's own output:

```
updates: comfy 0.1.0 → 0.2.0, moss 0.1.0 → 0.1.1 — run facet update, then facet pull --package <name>
```

With `--json` the same news travels in the envelope's optional `notices` list.
A failed check says nothing and is retried after an hour. Nothing updates by
itself: the pinned registry is what keeps an asset reproducible, so installing
the newer version is always a person's `facet update` and `facet pull
--package <name>`. `FACET_NO_UPDATE_CHECK=1` disables the check and the
notice.

## The registry and how it is pinned

facet never reads the registry online: it reads a snapshot it downloaded at
one exact commit.

```bash
facet update                        # pin main
facet update --ref feature/v0.1     # pin a branch during v0.1 development
facet update --ref <40-hex commit>  # pin one commit
```

- The reference defaults to `$FACET_REGISTRY_REF`, else `main`; `--ref`
  wins over the variable. So during v0.1 development,
  `export FACET_REGISTRY_REF=feature/v0.1` is how facet is tested against
  the registry's work branch.
- Package runners are code that arrives from the network, so the commit is
  always pinned and never moves silently: `state/registry.json` records the
  commit, and every later command reads that snapshot offline until the
  next `facet update`.
- A branch or tag is resolved through git smart HTTP
  (`info/refs?service=git-upload-pack`), never `api.github.com`, and a
  40-hex commit skips resolution altogether; the archive is then fetched for
  that exact commit. `GITHUB_TOKEN` is optional and used only when already
  set in the environment to raise limits.
- When a host rate-limits or the network is down during `facet update` (or a
  first-use fetch by commands such as `facet list` or `facet pull`), facet
  exits `8` and keeps any previously pinned snapshot in place. Rate-limit
  errors include any reset time (`X-RateLimit-Reset` or `Retry-After`) in
  UTC; keep working offline with the pinned snapshot or pass
  `FACET_REGISTRY=/path/to/checkout`.

For development and tests, `FACET_REGISTRY=/path/to/checkout` selects a
local checkout instead — facet validates it, as `facet registry validate`
does, and never downloads. While `FACET_REGISTRY` is set, `facet doctor`'s
orphans check reports only incomplete installs: environments and models
installed from the pinned registry are never flagged as stale or orphaned.

## How an agent starts

An agent learns facet from facet itself:

````bash
$ facet skill
---
name: facet
description: Make images, audio, voice, video, cad, text, presentations and published posts with facet's isolated packages.
---
# Facet

Facet makes things through isolated packages. Each package declares one **facet** (its domain: `voice`, `audio`, `image`, `video`, `cad`, `text`, `presentation`, `publish`) and one or more capabilities named `<package>.<name>`. A capability's **kind** is the asset it writes (`audio`, `text`, `cad`, `post`, ...); it picks the viewer. A package's **weight** is derived, never declared: `light` runs anywhere, `cpu-heavy` needs the machine to itself, `gpu` needs a GPU.

## The loop

```bash
facet find "<task>"                    # the capability for a task, at most three ranked options
facet list --available                 # packages and capabilities, by facet, with weights
facet describe <capability> --json     # inputs, example piece, licences, download size
facet doctor <capability>              # can this machine run it
facet license accept <model> --yes     # when the doctor asks for it
facet run <capability> <piece> --json  # make the asset; the record judges it
facet preview <asset> --json           # read a failed asset before fixing it
facet check <asset>                    # re-judge one asset after a fix
```
````

The default text stays under 8 KB: the loop above, `facet find`, the
publish and licence rules, and a `## Registry` line with one line naming
the topics. `facet skill <topic>` prints one section in full (`discover`,
`run`, `publish`, `fix`, `corrections`, `share`, `how-to`, `judgment`).

`facet skill` never installs anything into an agent directory; skills live
in the registry snapshot and change with `facet update`. `facet skill
<package>` prints one package's skill.
