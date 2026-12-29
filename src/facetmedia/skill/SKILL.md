---
name: facet
description: Make images, audio, voice, video, cad, text, presentations and published posts with facet's isolated packages.
---
# Facet

Facet makes things through isolated packages. Each package declares one
**facet** (its domain: `voice`, `audio`, `image`, `video`, `cad`, `text`,
`presentation`, `publish`) and one or more capabilities named
`<package>.<name>`.
A capability's **kind** is the asset it writes (`audio`, `text`, `cad`,
`post`, ...); it picks the viewer. A package's **weight** is derived, never
declared: `light` runs anywhere, `cpu-heavy` needs the machine to itself,
`gpu` needs a GPU.

## The loop

```bash
facet list --available                  # packages and capabilities, by facet, with weights
facet describe <capability> --json      # inputs, example piece, licences, download size
facet doctor <capability>               # can this machine run it
facet license accept <model> --yes      # when the doctor asks for it
facet run <capability> <piece> --json   # make the asset; the record judges it
facet preview <asset> --json            # read a failed asset before fixing it
facet preview <folder> --json           # every recorded asset below it, with its preview state
facet check <asset>                     # re-judge one asset after a fix
```

## Discover

Start with `facet list --available`: packages grouped by facet with their weight. Filter with `facet list --available --facet voice`. With `--json`
each package row adds `facet` and `weight`. `facet describe <capability>
--json` adds `facet` beside `kind`, `weight`, and `skill` (the command that
prints that package's how-to), plus `secrets`: one `{name, description,
required, set, obtain, produced_by}` row per credential the package declares
— never a value (`obtain` says where to get it, `produced_by: "auth"` means
the `auth` verb mints it) — and `preview_tool`: the capability's gallery
tool as `{label, accepts}` (`accepts` lists the asset kinds or file
suffixes such as `.txt` it opens) or `null` when it declares none. `facet auth login [<package>]` (`facet auth <package>` is an alias; bare `facet auth` = `facet auth login`) signs tools in.
At a terminal with no package it offers one package at a time — a single choice with nothing preselected and no `all` row, ending in `done` — and only packages declaring a secret that are not already fully signed in (`set` packages are hidden). After each flow the menu repeats with states recomputed until `done`, cancel or none left; when all are `set` it prints `every package is signed in; sign out with facet auth logout <package>, or renew one with facet auth login <package>`.
It asks only for typed secrets not already stored (the `auth` verb mints the rest), strips surrounding whitespace from typed values, keeps stored values silently with no keep-or-replace question, and ends `signed in`/`partly set`/`failed`/`skipped`; on `failed`/`partly set` the hint starts `to start over: facet auth logout <package>`, or `to renew: facet auth login <package>` when every required secret is already stored. Naming an already-signed-in package at a terminal renews it: the `auth` verb runs again, typed secrets are kept, and a produced secret is replaced only when the verb returns a new value (a cancelled or failed renewal keeps everything). A package with no `auth` verb and all-typed secrets prints a one-line hint to run `facet secret set <package> <name>` and changes nothing. With `--json` or off a terminal it just runs the `auth` verb once. Store a secret directly with `facet secret set <package> <name>`.
`facet auth logout [<package>]` removes every stored secret of that package at once, with no per-secret question — even an all-typed package like `x` — then prints `<package>: removed a, b, c`, the local-only notice and a `facet auth login <package>` hint; with no package it offers only packages holding a stored secret, and nothing stored is a no-op (`removed: []`). Nothing is revoked server-side.

`summary` and a facet's name are English by default. When the registry declares localized texts, `facet describe --json` carries them under `i18n`,
keyed by language tag (`{"es": {"summary": "…"}}`, `{}` when none), and
`facet list --available --json` carries each facet's `label` and `i18n`
under `data.facets` (`{"text": {"label": "Text", "i18n": {"es": {"label":
"Texto"}}}}`).

## Run

`facet describe` prints `piece_example`: the capability's bundled example piece, or a minimal valid one when it ships none — the starting point for a piece file. `facet run` pulls the package when needed, runs it isolated, and writes the asset plus its record.
Read the record, not only the asset. On WSL, facet finds a Windows Blender or FreeCAD install on its own, after the config key, env var and `PATH`: Blender in `Program Files/Blender Foundation/Blender <version>/blender.exe`, FreeCAD in `Program Files/FreeCAD <version>/bin/` under `/mnt/c`; highest compatible wins, `facet config set` overrides.

Every verb with `--json` prints one envelope on stdout:

```json
{"contract": 1, "ok": true, "facet": "0.1.0b3", "data": {...}}
{"contract": 1, "ok": false, "facet": "0.1.0b3", "error": {"code": "invalid_input", "message": "...", "details": {}, "hint": null}}
```

A `facet run` whose asset fails verification prints `ok:false` **with** both `data` and `error` (`code: "verification_failed"`, `message` listing each failed asset's `<metric> <measured> (threshold <T>)` reason and `Delivered to <out_dir>.`, `details.assets` the failed paths, a `facet check <first>` hint), logs the same failure per asset, and exits 3; `facet example --run`
inherits it, so a reader of only `ok`, or only the exit code, sees the failure.

An unhealthy `facet doctor` is the exception: it prints `ok:false` **with**
`data` and no `error` (`data.healthy` is `false`), and exits with the first
failing class, so the envelope and the exit code always agree.

A success envelope may also carry an optional top-level `notices` list, present
only when it is not empty. Today its only kind is `{"kind": "update",
"package", "installed", "available"}`: an installed package has a newer version
in the registry. It never changes `data`, `ok` or the exit code; installing it
is the person's `facet update` and `facet pull --package <name>`.

Branch on the exit code, not the prose:

| Exit | Code | When |
|------|------|------|
| 0 | — | success |
| 1 | `internal` | unexpected error; the traceback is in the run log |
| 2 | `invalid_input` | bad arguments, an invalid piece, an unknown capability |
| 3 | `verification_failed` | the asset was made but its check failed |
| 4 | `license_not_accepted` | a model needs acceptance first |
| 5 | `machine_cannot` | RAM, disk, platform, a doctor check, or a missing required secret fails |
| 6 | `lock_busy` | the lock is held and `--no-wait` was given |
| 7 | `not_installed` | the package is not installed |
| 8 | `download_failed` | a download failed or its sha256 did not match |
| 9 | `runner_failed` | the package runner crashed or broke its protocol |
| 10 | `license_needs_person` | `license accept` without a terminal |
| 11 | `confirmation_required` | a real outward or paid `run` without `--yes` and no terminal to ask; bare `facet auth` with no terminal to choose on |

## Publish

A capability of kind `post` is **outward**: it sends the piece to the lab's
brand account instead of writing a file. It cannot be undone, may cost money,
and the network may keep it as a draft or private. Follow these rules:

- **Dry run first.** `facet run <capability> <piece> --dry-run` sends
  nothing; a paid capability quotes its price instead. Show the person the
  preview or quote (the text, media, account, warnings and cost) first.
- **`--yes` only when the post is meant to go out or money is meant to be spent.** Without it, a real run
  at a terminal asks; with `--json` or no terminal it fails with
  `confirmation_required` (exit 11). Never imply it from another flag.
- **Never twice by accident.** A real run refuses an output folder whose
  receipt already exists with `invalid_input` (exit 2): tell the person both
  ways to send it again on purpose — remove the receipt, or use `--out` for
  another output folder.
- **A repost names its target.** A repost, quote, or reshare carries `target`
  (the post it points at) from the run result onto the receipt and into `verify`.
- **Report the state as it is.** The receipt's `state` is what the network
  really holds. Read it (`published`, `draft`, `private`, `scheduled`,
  `processing`, `unknown`) and report exactly that; never call a draft,
  private or `processing` post published. When a send or read-back answers
  `processing`, `verified_at` stays `null` and `facet check <receipt>`
  settles it later (`data.settled: false` with a `still processing` warning
  for up to 24 hours, then `unknown` on timeout). Name each receipt `warnings` item.
- **Credentials are the person's.** Tell them what to create in the account
  and which `facet secret set <package> <name>` or `facet auth <package>` to run — in their own terminal (`facet auth` alone opens the guided single-choice menu, see **Auth** above). Never ask for a secret in the conversation and
  never pass one to `facet secret set` yourself; check with `facet doctor`.
  Credentials live in an encrypted vault under the facet home (`facet secret
  passphrase` sets or removes a passphrase). The encryption protects against
  reading the vault file, copying it to another machine or user, and backups.
  It does not protect against a program running as the same user on the same
  machine when there is no passphrase, since that program can derive the same
  key.

## Fix

When `verify` fails, run `facet preview --json`: it names the field that broke and the viewer that shows it. Fix the piece, run again, then `facet check <asset>` to re-judge. `facet check` never makes anything; it only re-verifies.

## Corrections

Read `facet review <asset> --open --json` before correcting an asset.
A mark names a second or a place and the version it was made on.
Correct with `facet run` under a new or the same name, then `facet review resolve <asset> <id> --in <new-asset>`.
Check a stale mark against the current asset before trusting it.
When the person gives a correction in chat with a second or a place, record it with `facet review add` before acting, so the correction survives the conversation.

## Share

Heavy packages wait for each other: only one exclusive package runs at a time, while light runs and every `--dry-run` start without waiting. `facet run` waits for the lock it needs; pass `--no-wait` to fail at once with `lock_busy` instead. Light verbs (`list`, `describe`, `skill`, `preview`) never take the lock and work offline from the registry snapshot in use.

## Each package's how-to

`facet skill <package>` prints that package's skill: when to use it, one complete piece per capability, what `verify` measures, and the pitfalls. Start there before writing a piece. `facet license accept` is per model and `facet pull image` installs a whole facet, choosing the packages this machine can run (`facet pull --package NAME` names one); the skill's `## On this machine` section says what is true here right now.

## Judgment & gaps

Treat facet critically, not passively: if a verb hits friction, an unclear error, a missing input, or forces a recurring manual workaround that belongs inside facet, call it out to the person instead of silently working around it. Invite them to open an issue (with the command, exit code, and what was missing) at `https://github.com/UniverLab/facetmedia/issues` for core CLI, contract, auth, or verify gaps, or `https://github.com/UniverLab/facetmedia-registry/issues` for package, capability, or skill gaps.
