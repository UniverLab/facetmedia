---
title: Adding a package
description: "How to write a registry package: its manifest, runner, skill and tests."
order: 7
---

# Adding a package

A **registry** is the repository facet installs from
([UniverLab/facetmedia-registry](https://github.com/UniverLab/facetmedia-registry)).
A **package** is one directory in it, and its **manifest** is that
directory's `package.toml`. Adding a tool means adding a package directory
to the registry — never touching facet's core.

Where the two kinds of change go:

- A package that joins an **existing facet** (a new `text` package, say)
  is a registry pull request: page author, registry CI, maintainer review.
  See the registry's [CONTRIBUTING.md](https://github.com/UniverLab/facetmedia-registry/blob/main/CONTRIBUTING.md)
  for the entry criteria and the step-by-step.
- A **new facet** (a domain of creation no package has yet) arrives only
  with a reviewed facet release, because it extends facet's own facet
  list.

## The registry layout

```text
index.toml                        # the package list
packages/<name>/package.toml      # the manifest
packages/<name>/pyproject.toml    # the environment's dependencies
packages/<name>/uv.lock           # the pinned lock, authoritative
packages/<name>/runner.py         # the package runner
packages/<name>/runner.js         # a node package's entry, staged with it
packages/<name>/skill/SKILL.md    # the package skill
lib/<name>.py                     # shared modules packages may declare
viewers/<viewer>/index.html       # person-facing viewers
schemas/preview/<kind>.schema.json  # one preview schema per asset kind
```

facet reads this layout offline from one pinned commit (see
[index.md](index.md#the-registry-and-how-it-is-pinned)). `facet registry
validate <dir>` loads every part and reports **every** problem at once;
run it before opening the pull request — the registry's CI does the same.

## Bundled examples

A package may ship working pieces under `examples/` — TOML files facet's
`example` verb copies into a folder so a person has something to run and
preview. Each `.toml` at any depth under `examples/` is assigned to a
capability by the first rule that applies:

1. a top-level `capability = "<id>"` key in the file (`facet run` reads
   only `[inputs]`, so the key is harmless there) — **recommend this rule
   for new examples**, because it keeps working when stems and inputs change;
2. the file stem equals the capability's short name (`diagram.toml` is an
   example of `hyperframes.diagram`);
3. its `[inputs]` validate against exactly one capability of the package,
   through facet's existing input validation.

A file that matches none, or several capabilities under rule 3, is not an
example. Keep every file and folder an example's inputs reference beside
the piece, so the copy still runs.

The first example of a capability in path order is what `facet describe`
shows as that capability's `piece_example`.

## `index.toml`

```toml
version = 1

[facets.text]
label = "Text"

[facets.text.i18n.es]
label = "Texto"

[[packages]]
name = "textured"
experimental = true   # optional, default false
```

`version` is `1`. An optional `min_facet` (a PEP 440 version, such as `0.2.0`)
is the minimum facet version that may activate this catalog. An older facet
keeps the catalog it already has and says so on `facet update`; a malformed
value is an error that `facet registry validate` reports. Each entry names one
directory under `packages/`; names
are unique and match `[a-z][a-z0-9-]*`, and the directory's `package.toml`
`name` must equal it. An entry may mark its package `experimental`; the flag
defaults to `false` and must agree with the manifest's own `experimental`
key — `facet registry validate` rejects a disagreement, naming the
manifest's `experimental` key.

Each facet in facet's own list (`voice`, `audio`, `image`, `video`, `cad`,
`text`, `presentation`, `publish`) may carry a `[facets.<facet>]` table with the
facet's English `label` (1 to 40 characters). An optional
`[facets.<facet>.i18n.<lang>]` table adds one `label` per language, with
`<lang>` a lowercase language tag (`es`, `pt`). `facet registry validate`
rejects a facet name outside that list, a missing or over-long `label`, a
malformed language tag, and any unknown key. Older cores ignore facet label
tables they do not know, including their localized labels. Declaring neither
is valid.
`facet list --available --json` reports what `index.toml` declares under
`data.facets`, keyed by facet name:

```json
{"data":{"facets":{"text":{"i18n":{"es":{"label":"Texto"}},"label":"Text"}}}}
```

## `package.toml`

```toml
name = "textured"                     # equals the directory name
version = "0.1.0"                     # manifest and lock version, not the tool's
requires_facet = ">=0.1.0b1,<0.2"     # PEP 440 specifier against facet's own version
protocol = 1                          # runner protocol version
provider = "the upstream project · the library"   # both, separated by ·
tool_name = "Textured"
description = "One line: what this package makes."
facet = "text"                        # voice | audio | image | video | cad | text | presentation | publish
```

Every key above is required, and text values may not be empty; unknown
keys are an error at every level, named by their dotted key — except drift:
an unknown key in an index `[[packages]]` entry, a capability, an input,
or an `i18n` table loads silently, and only strict validation
(`facet registry validate --strict`) rejects it. Two of them
carry facet's compatibility rules:

- `requires_facet` is evaluated with `packaging` against facet's version,
  prereleases included. A package that uses a new core feature raises this
  floor to the facet release that brought the feature; older cores skip that
  package before reading the rest of its manifest. `facet list` and `facet
  pull` name skipped packages and say `uv tool upgrade facetmedia`. An
  explicitly named skipped package fails with `machine_cannot` (exit 5).
  `facet update` also lists compatibility per package.
- `protocol` must equal `1`, the runner protocol this facet speaks.

`facet` names the domain of creation the package belongs to; a package
that makes speech and one that transcribes it are both `voice`. A new
facet value arrives only with a facet release.

The package's **weight** is derived from what the manifest already
declares, never declared again: `light` (no GPU, not exclusive, models
totalling at most 100 MB), `cpu-heavy` (no GPU, but exclusive or more
than 100 MB of models), `gpu`.

### `[engine]` and `[transport]`

```toml
[engine]
type = "python-env"   # or "node" / "host-app" / "binary"; see the engine sections below
python = "3.12"       # required for python-env, forbidden for node, host-app and binary

[transport]
type = "cli"          # the only transport in v0.1
entry = "runner.py"   # relative to the package directory for every engine but binary, no ".."
```

`invocation_template` may be omitted; the default is
`{{python}} -I -u {{entry}} {{verb}} --input {{input}} --result {{result}}`.

### `[requirements]`

```toml
[requirements]
gpu = false           # default false
gpu_vendors = ["nvidia"] # default ["nvidia"]; "nvidia" and/or "amd", needs gpu = true
experimental_vendors = [] # default []; vendors from gpu_vendors the package has not run on yet
ram_gb = 2            # default 0
vram_gb = 0           # default 0; needs gpu = true when above 0
disk_gb = 1.2         # default 0
exclusive = true      # default true: an exclusive run waits for other exclusive runs only
platforms = ["linux"] # default ["linux"]
host_libs = []        # shared libraries by soname, e.g. "libGL.so.1"
host_hint = ""        # how a person installs them
```

facet never installs host libraries; `host_hint` is what the readiness
check prints, and `exclusive = false` is what lets a run start without
waiting for an exclusive run and overlap with other light runs. `vram_gb`
above 0 needs `gpu = true`; `doctor`, `pull` and `run` refuse a machine
whose GPU reports less VRAM than the package needs. `vram_gb` is the card's
commercial size, not a GiB count: a card passes when it reports at least 97 %
of `vram_gb` × 1024 MiB, so a 24 GB card (about 24560 MiB) satisfies
`vram_gb = 24`. The same rule applies to NVIDIA and AMD cards.

`gpu_vendors` names the GPU vendors the package runs on. The default is
`["nvidia"]`; an empty list, an unknown vendor, or a list on a package with
`gpu = false` is a manifest error that names the package and the key. The
package runs on the card with the most memory among the cards whose vendor
it lists, NVIDIA first on a tie. Only when the machine has no card of a
listed vendor is the package refused: the plan skips it, and `doctor` and
`run` refuse it with `<package> does not support AMD GPUs yet (it supports:
nvidia)`, where `AMD` is the vendor of the machine's largest card.

`experimental_vendors` lists vendors from `gpu_vendors` on which the package
has not been run yet. Each value must appear in `gpu_vendors`, and the key needs
`gpu = true`; otherwise it is a manifest error that names the package and the
key. When the card facet would use is of a listed vendor, `facet pull --plan`,
`facet doctor <package>` and `facet run` print a warning such as `<package> is
experimental on AMD GPUs: it has not been run on this card yet`. The warning
never refuses: exit codes do not change, and `--json` carries the same text in
`warnings`. A machine of any other vendor, or a package without the key, prints
nothing new.

### Tier groups

Two optional top-level keys mark packages that are alternatives of one
tool:

```toml
tier_group = "comfy"  # packages sharing it are alternatives
tier = "standard"     # unique within the group, e.g. "standard" or "xl"
```

Both keys are given together or neither is, and `facet registry validate`
rejects a duplicate `tier` in one group. `facet pull` includes exactly one
member of each group: the one with the highest declared `vram_gb` that
fits, and `--tier NAME` prefers that tier even when it does not fit.

### `experimental`

One optional top-level key marks a package experimental:

```toml
experimental = true   # optional boolean, default false
```

Any other type is a manifest error naming `experimental`, like other
malformed fields. The flag is metadata only: it never changes whether a
verb runs, and pulling or running an experimental package needs no extra
confirmation. What it promises is the opposite of stability: no stability
guarantee — the verbs and their output may change between versions. `facet
pull` labels the package in its plan and summary, `facet list`, `facet
describe` and `facet doctor` mark it, and the core and package skills say
it is experimental, all taken from this flag so the surfaces cannot drift
from it.

### `[[licenses]]`

One entry for the tool and each notable dependency in its environment:

```toml
[[licenses]]
subject = "ezdxf"
spdx = "MIT"
```

### `[[models]]`

Model ids are unique across the whole registry. A model is fetched either
from a direct URL or from a Hugging Face repository, never both:

```toml
[[models]]
id = "my-weights-v1"
spdx = "CC-BY-NC-4.0"
commercial_use = false          # default false
requires_acceptance = true      # true for NC models or models with terms
terms_url = "https://example.com/terms"
commercial_cap = ""             # optional: the commercial cap, e.g. a revenue limit
url = "https://example.com/my-weights.safetensors"   # https:// or file://
sha256 = "<64 lowercase hex characters>"
bytes = 325505369               # required, positive
path = "my-weights-v1/my-weights.safetensors"        # relative, no ".."
```

Or from Hugging Face, replacing `url` and `sha256` with:

```toml
hf_repo = "Systran/faster-whisper-small"
revision = "<40-hex commit>"
```

`bytes` is required in both forms — `pull` checks sizes before and after a
download, models need no acceptance when `requires_acceptance = false`,
and a model needing acceptance refuses every run that uses it with the exact
`facet license accept <id>` command, while `doctor` only warns with that same
command (see [licenses.md](licenses.md)).

A model the backend serves instead of facet fetching declares no source at
all — `backend = true` with no `url`, `sha256`, `path`, `hf_repo`,
`revision` or `bytes` (naming any of them is a manifest error):

```toml
[[models]]
id = "omnivoice-v1"
spdx = "CC-BY-NC-4.0"
commercial_use = false          # default false
requires_acceptance = true      # true for NC models or models with terms
terms_url = "https://example.com/omnivoice-terms"
backend = true                  # served by the backend: never fetched, never hash-checked
```

A backend-owned model may name the provider that hosts it with
`provider = "<name>"`, a non-empty string. It is optional: a package that
omits it loads as before. A local model (one with a source) that names a
provider is a manifest error.

```toml
[[models]]
id = "omnivoice-v1"
spdx = "CC-BY-NC-4.0"
backend = true
provider = "omnivoice"          # the host; optional, valid only with backend = true
```

The record of an image such a model makes names only the model id and its
provider: facet never holds those bytes, so it records no size and no hash.
A post counts that image as generated, because its record lists a model.

`pull` skips a backend-owned model entirely and reports it as
`backend-owned`; `run` still requires acceptance for the pieces that select
it (see [licenses.md](licenses.md)).

Any `[[models]]` entry, backend-owned or not, may declare
`acceptance_repos`: a list of non-empty backend repo ids whose catalogue
gate the model conditions. When absent it defaults to an empty list, and
each repo id may be owned by at most one model across the whole registry.

## Secrets

A package that talks to a network service needs credentials: an app
password, API keys, or OAuth tokens a browser sign-in produces. It declares
them — never a value — in an optional top-level `[[secrets]]` list, the same
per-entry shape `[[models]]` uses:

```toml
[[secrets]]
name = "app-password"                # [a-z][a-z0-9-]*, unique in the package
description = "The app password from the account's settings, not the login one"
required = false                     # default false; true refuses a run without it
obtain = "Account settings > Security > App passwords"  # optional: where to get it
link = "https://account.example.com/settings/security"  # optional: the exact page to open
produced_by = "auth"                 # optional: only "auth"; the auth verb mints it
```

`description` is one line, non-empty, and is what `facet secret list` and
`facet describe` print beside the name. `obtain` is optional: one line of at
most 300 characters telling the person where to get the value, printed next
to the description by the same surfaces and by the `facet auth login`
wizard. `link` is optional: the exact `https://` page to open for the value,
at most 200 characters with no spaces or newlines, printed as an `open:`
line of its own by the same surfaces, so the person lands on the page
instead of hunting through a portal. `produced_by` is optional and its only
allowed value is `"auth"`:
it marks a secret the package's `auth` verb produces, so the wizard never
asks for it by typing and the person sets it only through the browser
sign-in. `facet registry validate` rejects a malformed or duplicate `name`,
a missing or empty `description`, a non-boolean `required`, an empty or long
or multi-line `obtain`, a `link` that is not an `https://` address within
200 characters and without spaces or newlines, any `produced_by` other than
`"auth"`, and any unknown key inside an entry. An English `obtain` saying
`"Stored by facet auth login"` or `"Produced by facet auth login"`
(case-insensitive) without `produced_by = "auth"` is reported as a drift
warning (`facet registry validate --strict` rejects it as an error).

A value is stored by a person, never by the package: `facet secret set
<package> <name>` reads it from a masked prompt at a terminal (one `*` per
character, never the value) or from stdin, `facet secret
list [<package>]` shows only names and whether each is set, and `facet
secret rm <package> <name>` removes one. Every package's credentials live in
one encrypted vault, `<home>/secrets/vault.enc` (owner-only, mode `0600`,
inside an owner-only `0700` directory), written atomically; it survives every
`facet remove` and `facet clean`, and only `facet secret rm` deletes a value.

`facet secret passphrase` sets, changes or removes the vault passphrase by
re-encrypting the vault (read from a hidden prompt at a terminal, from stdin
otherwise; an empty value removes the passphrase). Without a passphrase the
vault still uses a machine-bound key, so runs and agents need no prompt.
With a passphrase, a run that needs a secret asks for it at a terminal;
without a terminal the passphrase comes from `FACET_SECRETS_PASSPHRASE`, and
when that is absent the run fails with `machine_cannot` and a hint naming
that variable.

**What the encryption protects against:** reading the vault file, copying it
to another machine or user, and backups. **What it does not protect
against:** a program running as the same user on the same machine when there
is no passphrase, since that program can derive the same key.

### A Hugging Face token for gated models

A model that Hugging Face gates (`requires_acceptance`) answers HTTP 401
until an account that accepted its licence on the model page sends an access
token. A package opts in by declaring one secret with the reserved name
`huggingface-token`, an ordinary `[[secrets]]` entry like any other:

```toml
[[secrets]]
name = "huggingface-token"
description = "A Hugging Face read token from the account that accepted the licence"
```

The person stores it with `facet auth login <package>` (or `facet secret set
<package> huggingface-token`), and `facet pull` sends it as a bearer header.
Facet sends it only to `huggingface.co`, never to a CDN host a redirect points
at. It is not read at all for a plan (`facet pull --plan`) or a dry run
(`facet run --dry-run`). Without a stored token the download goes out without
one.

When Hugging Face refuses a download with HTTP 401 or 403, facet does not
retry it. It stops with `download_failed` and says which host refused and
for which model. The hint depends on what was sent: with no token stored and
a `terms_url` on the model, it asks the person to accept the licence at that
page and then store the token with `facet auth login <package>`; with a token
sent, it says the token was refused and asks them to check that it is a read
token and that its account accepted the licence at the same page. A model
without a `terms_url` gets the same hints without the licence page.

### The `auth` verb

A flow that needs a browser registers an `auth` verb, and `facet auth
<package>` runs it interactively:

```python
from facet_runner_sdk import Request, Runner, announce_url

runner = Runner()


@runner.verb("auth")
def auth(req: Request) -> dict:
    announce_url("https://accounts.example.com/sign-in?client_id=...")
    token = wait_for_the_browser_flow()  # listen on loopback for the redirect
    return {"secrets": {"oauth-token": token}}
```

Announce the sign-in address with `announce_url`: facet prints it unmasked
so the person can copy it, and opens it once in their browser. The address
must start with `https://`; anything else is refused with `ValueError`
and nothing is printed. Any other
line the runner prints is masked exactly as before, so a secret the runner
received never leaves facet unmasked. The address may carry the package's
`client-id`, but a runner must never put a client secret or a token in it:
announcing one is still showing it to the person, only without the mask.

The verb's only channel back is the result file, so it returns a `secrets`
map: each key must be a name the manifest declared, and a key it did not
declare fails the whole flow with `invalid_input` and stores nothing. facet
writes the returned values into the encrypted vault and removes the verb's
temporary directory in every case, so nothing the flow wrote survives
outside the vault. `facet auth` requires the package to be installed and
holds the lock exclusively; it is never gated by the required-secret check,
because producing the secrets is its whole job.

### Reading a secret in a runner

The runner of a package that declares secrets receives its own set values as
environment variables, named `FACET_SECRET_<NAME>`: the manifest's
`app-password` becomes `FACET_SECRET_APP_PASSWORD`. It never sees another
package's secrets. Read one through the SDK instead of spelling the variable
out, so a name's spelling stays facet's business:

```python
from facet_runner_sdk import Request, Runner, secret

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict:
    token = secret("app-password")  # SecretNotSet naming the fix when it is not set
    ...
```

`secret(name)` raises `SecretNotSet` (a `KeyError` subclass, so existing
`except KeyError` handlers keep working) when the value is not set, so a
runner never sends an empty credential. A verb that raises it fails with
one `error: <message>` line on stderr and no traceback, exiting `1`
(`runner_failed`); the message names the exact
`facet secret set <package> <name>` command. A verb that raises
`ValueError` also prints one `error: <message>` line without a traceback,
but exits `2`, which facet maps to `invalid_input` (see
[The runner protocol](#the-runner-protocol)). When a package declares a required secret that is
not stored, `facet run` fails before the runner starts with
`machine_cannot`, naming the exact `facet secret set` or `facet auth`
command. Any occurrence of one of the package's stored values in what its
runner prints is replaced with the fixed mask `***` before facet keeps or
shows it — except a sign-in address announced with `announce_url`, which
facet shows unmasked on stderr and still keeps and logs masked.

A verb that refreshes a token must keep the new value so the next run does not
force the user to sign in again. Call `renew_secret(name, value)` right after
the network returns a new token; facet stores the declared value after the verb
ends, by success, failure or exception, and masks it like any stored secret.
Renewing the same name twice keeps the last value; an empty name or value,
or one containing a newline, is refused with `KeyError`:

```python
from facet_runner_sdk import Request, Runner, renew_secret, secret

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict:
    token = secret("oauth-token")
    token = refresh_if_needed(token)  # may return a rotated token
    renew_secret("oauth-token", token)  # keep it for the next run
    ...
```

## Shared modules

Packages run in separate environments, so a helper they both need is kept
once in the registry and copied into each environment at pull time:

```text
lib/<name>.py    # <name> matches [a-z][a-z0-9_]*
```

A module starts with a docstring whose first line is a one-line summary,
and carries a line naming the distributions it imports beyond the
standard library — or exactly `stdlib`:

```python
"""Normalise text before synthesis.

Requires: charset-normalizer, regex
"""
```

A package declares the modules it uses in an optional top-level key of its
`package.toml`:

```toml
uses = ["textnorm"]
```

`facet registry validate` rejects a name with no `lib/<name>.py`, a
duplicate, and a module whose `Requires:` names a distribution that is
absent from the package's `pyproject.toml` dependencies. Distribution
names are compared normalised, the PEP 503 way, so `Charset_Normalizer`
matches `charset-normalizer`.

At pull time each declared module lands in the environment's site-packages
as `facet_lib/<name>.py`, next to an empty `facet_lib/__init__.py`, and a
runner imports it with `from facet_lib import textnorm`. Only declared
modules are copied. A package that declares no `uses` gets nothing new,
exactly as before.

The environment remembers what it copied in a `.registry` marker next to
`.complete`. The fingerprint in that marker is the pinned snapshot commit
when the registry is a snapshot, or, with `FACET_REGISTRY` set, an
`override:<sha256>` over the used modules (sorted by name) and the
package's `package.toml`. A changed lock hash **or** a changed fingerprint
makes the environment stale, so the next `facet pull` rebuilds it and
rewrites `.complete` and `.registry`. `facet doctor` reports a stale copy
with the fix `facet pull <package>`; that fix never gates a pull or a run.

Beside those two markers the environment carries a third one, `.package`:
a sha256 over the sorted relative paths plus the bytes of every file under
the package directory (`__pycache__/` and `*.pyc` excluded). It covers the
whole package — the runner, helper modules, flows, scenes and skill files —
so a registry edit that keeps the version, the lock and the entry file
still triggers a rebuild: a missing or differing `.package` reads as stale
once, and the next `facet pull` — or a `facet run`, which pulls a stale
package the way it pulls an absent one — rebuilds from scratch and rewrites
it. `facet run --no-pull` refuses a stale package with `not_installed`, and
so does `facet check`: neither verifies with stale code. A package that
declares `uses` is stale as well when its shared modules differ from the
registry in use, so switching registries refreshes them the same way.

## Browser artifact

A package that renders — presentation slides, the video facet's render
path — needs a real Chromium, and v0.1 has no browser engine of its own.
The package declares the build it needs in an optional top-level
`[browser]` table of its `package.toml`:

```toml
[browser]
channel = "chromium"                  # the only channel in v0.1
revision = "1254"                     # a Playwright-compatible build revision
version = "158.0.8127.18"             # the Chrome for Testing version
sha256 = "<64 lowercase hex>"         # of the official Chrome for Testing archive
```

`facet registry validate` rejects an unknown channel, a missing `revision`,
a missing `version`, a `version` that is not four dot-separated integers,
and a `sha256` that is not 64 lowercase hex characters.

`facet pull` downloads `chrome-linux64.zip` for the declared `version` from
the official Chrome for Testing CDN
(`https://cdn.playwright.dev/builds/cft/<version>/linux64/chrome-linux64.zip`),
with the same three attempts and backoff as
model downloads, verifies the archive's sha256, and extracts it once at
`<home>/browsers/chromium-<revision>/` — Playwright's own
`<name>-<revision>` layout, the same one `~/.cache/ms-playwright` uses,
never a nested `<channel>/<revision>` directory. The executable lands at
`chromium-<revision>/chrome-linux64/chrome`. An extraction whose
`.facet-verified` marker does not hold the declared sha256, or whose
executable is missing, is fetched again;
a verified one is never re-downloaded.

Any engine may declare it: a `python-env`, `node`, `binary` or `host-app`
package's pull fetches the browser before its own engine step.

The browser is shared: one extraction per channel and revision under
`<home>/browsers`, never per package and never inside an environment —
environments are rebuilt, the browser is not. The runner environment gets
`PLAYWRIGHT_BROWSERS_PATH` pointing at `<home>/browsers`, so the package's
own `playwright` pip dependency finds the browser without downloading
anything itself, and `FACET_BROWSER` with the absolute path of the
`chrome-linux64/chrome` executable, so drivers that take an explicit
`executablePath` (puppeteer, Playwright) need no host Chrome.
Browser builds are only available on Linux x86-64; on any other host `pull`
of a package declaring `[browser]` refuses with `machine_cannot` (exit 5).
`facet doctor` reports a declared browser whose extraction
is missing or unverified with the fix `facet pull <package>`; like
`installed`, `models` and `shared_modules`, that check never gates the pull
that fixes it.

## FFmpeg artifact

A package that encodes video — the video facet's encode path — needs a
real FFmpeg with `ffprobe`, and v0.1 has no video engine of its own. The
package declares the build it needs in an optional top-level `[ffmpeg]`
table of its `package.toml`:

```toml
[ffmpeg]
version = "n8.1.3-27-g8dca1586f4"   # the static build's version
url = "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/…/ffmpeg-n8.1.3-27-g8dca1586f4-linux64-gpl-8.1.tar.xz"
sha256 = "<64 lowercase hex>"       # of the upstream `.tar.xz` archive
```

`facet registry validate` rejects a missing `version`, `url` or `sha256`,
a `url` that does not start with `https://`, a `sha256` that is not 64
lowercase hex characters, and any unknown key.

`facet pull` downloads the archive from the declared `url`, with the same
three attempts and backoff as model downloads, verifies the archive's
sha256, and extracts it once at `<home>/ffmpeg/<version>/`, stripping the
archive's single top directory: the binaries land at
`<version>/bin/ffmpeg` and `<version>/bin/ffprobe`, and a
`.facet-verified` marker holds the declared sha256. An extraction whose
marker does not hold the declared sha256, or whose `bin/ffmpeg` or
`bin/ffprobe` is missing, is fetched again; a verified one is never
re-downloaded. An archive without exactly one top directory, or without
both binaries, fails the pull with `download_failed`.

Any engine may declare it: a `python-env`, `node`, `binary` or `host-app`
package's pull fetches the FFmpeg build before its own engine step, right
after `[browser]`.

The FFmpeg build is shared: one extraction per version under
`<home>/ffmpeg`, never per package and never inside an environment —
environments are rebuilt, the FFmpeg extraction is not. The runner
environment gets `FACET_FFMPEG` and `FACET_FFPROBE` with the absolute
paths of the two binaries, and `<home>/ffmpeg/<version>/bin` prepended to
`PATH`, so tools that call `ffmpeg` by name use the shared build.
FFmpeg builds are only available on Linux x86-64; on any other host
`pull` of a package declaring `[ffmpeg]` refuses with `machine_cannot`
(exit 5). `facet doctor` reports a declared FFmpeg build whose extraction
is missing or unverified with the fix `facet pull <package>`; like
`installed`, `models` and `shared_modules`, that check never gates the
pull that fixes it.

The build itself is GPL-3.0: `facet describe` and run records list it
through the package's own `[[licenses]]`, the way every dependency
licence is declared there.

## A paid capability

A file capability spends money when its provider account is the person's own.
It declares `paid = true`, which is accepted on any file capability and refused
together with `outward`:

```toml
[capabilities.render]
summary = "Render an image on the person's own provider account."
kind = "image"
paid = true
```

A paid package must also answer the `dry-run` verb with its quote, and
`facet registry validate` refuses a paid package whose runner has no such verb.
The verb sends nothing, needs no key and no network, writes no asset, and
returns the price with its basis:

```json
{"quote": {"amount": 0.04, "currency": "USD", "basis": "one 1024px image at the provider's list price"}}
```

facet shows that quote before any money is spent. A real paid run never
replaces a result: a folder that already holds the capability's result is
refused before the provider is reached, and the run names the folder so it
can be given an empty `--out`. A `--dry-run` into such a folder is still
allowed, since it writes nothing. The rules are in
[commands.md](commands.md#a-paid-capability).

## An outward capability

A capability of kind `post` sends something out — a post on the lab's brand
account — instead of writing a file. It is the one kind that must declare
`outward = true`, and an outward capability must be kind `post`;
`facet registry validate` rejects either half alone:

```toml
[capabilities.send]
summary = "Send text with images to the lab's brand account."
kind = "post"
outward = true
```

The post is irreversible, may cost money and may stay a draft, so facet
keeps the guarantees in [contract.md](contract.md#an-outward-run-dry-run-yes-and-the-receipt)
and the package only speaks to its network. It declares three verbs:

- **`dry-run`** sends nothing. For each post it answers the rendered
  `text`, the target `account`, the `media` paths, its `warnings` and the
  `cost` estimate (`{"amount", "currency"}`, or `null` when the network does
  not charge):

  ```python
  @runner.verb("dry-run")
  def dry_run(req: Request) -> dict:
      return {
          "posts": [
              {"text": text, "account": account, "media": media, "warnings": warnings, "cost": cost}
          ],
          "warnings": [],
      }
  ```

- **`run`** sends once and reports what the network answered. It returns the
  usual `tool` plus a `post` object, and no `assets` of its own: facet writes
  the receipt.

  ```python
  @runner.verb("run")
  def run(req: Request) -> dict:
      return {
          "tool": {"name": "bluesky", "version": "0.1.0"},
          "post": {
              "network": "bluesky",
              "account": account,
              "state": "published",  # published|draft|private|scheduled|processing|unknown
              "posts": [{"id": post_id, "url": public_url}],
              "cost": {"amount": "0", "currency": "USD"},
              "warnings": [],  # optional: parts of the send that failed (thumbnail, playlist, ...)
          },
      }
  ```

- **`verify`** re-reads the post and answers what the network holds now
  (`published`, `draft`, `private`, `scheduled`, `processing`, or `unknown`
  when the network forbids read-back). It passes only when that equals the
  receipt (or settles a `processing` upload later via `facet check`):

  ```python
  @runner.verb("verify")
  def verify(req: Request) -> dict:
      # req.post names the receipt's network, account, state, posts, and optional
      # target and caption_sha256.
      return {"state": read_state(), "media": read_media()}
  ```

The **receipt** facet writes is `<piece>.post.json`: `network`, `account`,
`state`, `posts`, optional `target` (for a repost, quote, or reshare — never
replacing `posts[0].id`), optional `caption_sha256`, `sources`, `cost`,
`sent_at` and `verified_at`. A `run` may return `post.warnings`: a list of
strings naming each part of the send that failed (a thumbnail, a playlist, a
caption). facet keeps them in the receipt's optional `warnings`, prints each as
`! <warning>`, logs it, and says `published with N warning(s)`; it masks stored
secret values first, so the text never needs to hide them. Omit it, or send an
empty list, when every part went through. A `run` may return `post.caption_sha256`: the
SHA-256 of its caption as 64 lowercase hex characters, computed by the package
after converting CRLF to LF and stripping surrounding whitespace, over the
UTF-8 bytes. facet stores it, passes it to `verify` in `req.post`, and never
computes or compares it; the caption text is never stored. Omit it when the
package has no hash to return. `sources`
carries each asset the post carried with its record `id` and `generated`,
which facet derives from the source's own record and the records it was made
from — a non-empty `provenance.models` list anywhere in that chain means a
model made it, and a source with no record and no generated input is not
generated. A piece may still declare top-level `ai_generated` to force every
source one way or the other; `false` withholds the label and the receipt
records that in `ai_label`. The `dry-run` and `run` requests carry those `sources`, so
a network with a disclosure flag sets it from `generated` without asking the
agent; `verify` carries them plus `post`.

Because the post may go out even when a later step fails, the runner must
report `run` **only** once the request left: facet keeps the receipt then,
seals it to `unknown`, and never retries. A `verify` that cannot reach the
network raises, and facet reports the post as unknown instead of guessing.

### The credential check in `doctor`

An outward package declares its credentials (see [Secrets](#secrets)) and
reads them through the SDK, so a run refuses a missing one before anything
leaves. Its `doctor` repeats the same question, so a person sees it before a
piece: a `quick` check that the credential is present, named the way a run
names it, with the fix a person runs.

### Authentication in the skill

Every publish skill carries an **authentication** section: what to create in
the network's account settings, which `facet secret set` or `facet auth`
command stores it, and that a person runs it in their own terminal — an
agent never asks for a secret in the conversation and never passes one on a
command line. `facet doctor <capability>` says whether it is set.

## The document kind

Long written documents — the texforge thesis, articles, reports — are a
kind of their own. A `document` capability writes a multi-page PDF
(`kind = "document"`, `mime = "application/pdf"`), and a finished
document package needs all of it: the schema, `run`, `verify`, `preview`
(person and agent), `doctor` and its skill.

The agent preview is the schema's `document.preview.json`: the runner's
`preview` verb produces one PNG per page, in page order, into the asset's
directory — the deck runner writes them under `preview/` — and writes
`pages` (the list of PNG names, relative to the asset's directory) and
`page_count`:

```json
{"preview": 1, "kind": "document", "summary": "…", "page_count": 12, "pages": ["preview/page-01.png", "…", "preview/page-12.png"]}
```

The runner renders the pages itself: the reference mechanism is the
shared [browser artifact](#browser-artifact) this manifest declares via
`[browser]`, screenshotting each PDF page at roughly 150 dpi. facet
installs no renderer of its own — no system poppler, no PDF library in
facet itself; the pages are the browser's work, produced by the package.

To a person, `facet preview` of a document serves its viewer on
127.0.0.1 like every other kind — the generic viewer until a document
viewer exists — with the PDF at `/asset/<name>` as `application/pdf` and
the pages at `/asset/preview/page-NN.png` (see
[preview.md](preview.md)). To an agent, the page PNGs ride the `--json`
`images` array, at most 10 pages, with `truncated` marking an 11+-page
book.

The package's `verify` verb carries the kind's own contract: it parses
the PDF, opens every page PNG its preview lists, reads the sibling record
file, and compares its fresh `page_count` metric against the recorded
one — a missing or extra page fails the verdict, and `facet check`
reports it. All parsing stays in the package: core dependencies are
`uv` and `packaging` only, and they stay that way.

## Server engine

Some tools cannot be pip-installed: they are cloned at a pinned commit, built
in place, and serve a local API. A package like that keeps its thin client as
the ordinary `python-env` engine with `transport = "cli"` and adds a
`[engine.server]` table:

```toml
[engine]
type = "python-env"                   # the only engine that carries a server
python = "3.12"

[engine.server]
repo = "https://github.com/example/tool"   # https only
rev = "<40 lowercase hex>"                 # the exact commit
requirements = "requirements.txt"          # or "uv.lock", the tool's own file, in the checkout
launch = ["python", "main.py", "--port", "{{port}}"]
health_url = "http://127.0.0.1:{{port}}/health"   # 200 means ready
timeout_s = 120                            # startup wait; optional, defaults to 120
env = { TOOL_DATA_DIR = "{{data}}/tool" }  # optional extra environment, see below
```

Each `env` key must match `^[A-Z_][A-Z0-9_]*$` and must not be `PATH`,
`PORT`, or start with `FACET_`; each value must be a string holding only
the `{{data}}` and `{{port}}` tokens. `{{data}}` resolves to
`<home>/data/<package>/`, created on first use, and `{{port}}` to the
port facet picked. `<home>/data/<package>/` is the package's own data:
no facet command — not `remove`, `clean`, `update`, nor pruning old
versions — ever deletes it.

There is no `type = "server"` engine: the runner stays a thin `cli` client
that talks to the server facet started for it, and `facet registry validate`
rejects `[engine.server]` on any engine or transport but `python-env` + `cli`,
a non-https `repo`, a `rev` that is not 40 lowercase hex characters, a
`requirements` that is missing or leaves the checkout, a `launch` argv without
`{{port}}`, and a `health_url` without a scheme.

A capability whose `verify` verb needs the backend opts in with
`verify_uses_server = true` in its `[capabilities.<name>]` table (a boolean,
default `false`):

```toml
[capabilities.profile]
summary = "…"
kind = "audio"
verify_uses_server = true
```

`facet registry validate` rejects a non-boolean value, and rejects the key
on a package without `[engine.server]`. `facet check` starts the package's
server for verify only when the asset's capability declares
`verify_uses_server = true`; otherwise the runner gets no `FACET_SERVER_URL`,
the same environment as a quick doctor. `facet preview` never starts the
server. `facet describe --json` shows the flag as `verify_uses_server`, so
an agent knows a check will boot the backend.

`facet pull` first builds the client environment exactly as for any other
package, then clones the repo once per home at
`<home>/servers/<package>/<version>/<shortrev>/` — a shallow, branchless fetch
of exactly `rev`, skipped when that directory already holds a verified
checkout. A pip requirements file builds the server venv with
`uv venv --python <engine.python>` and installs the tool's requirements into
it with `uv pip install -r`, untouched by facet. `requirements = "uv.lock"`
instead builds from the upstream project's own lock with
`uv sync --frozen --no-dev --project <checkout> --python <engine.python>`
with `UV_PROJECT_ENVIRONMENT=<checkout>/venv`, which creates the venv itself.
Prefer the lock when the upstream requirements file pulls packages that need a
build step, as ACE-Step's does with flash-attn. A `.complete` marker holding
the rev and that file's sha256 is written last, so an interrupted pull is
redone by the next one.
`installed` means both the client environment and the server checkout are
complete; `facet remove` and `facet clean` free the checkout tree like an
environment.

A server is per run, never a daemon: `facet run` probes `health_url`, and when
nothing answers it starts `launch` with the checkout as cwd, the server venv
first on `PATH`, `PORT` set to the port facet picked, and the manifest's own
`env` entries resolved (`{{data}}` and `{{port}}` substituted), waits for a
200 up to `timeout_s`, runs the client with `FACET_SERVER_URL` set to the
server's base URL (the scheme, host and port of `health_url`, no path), and
always kills the server's whole process group afterwards. A launch that never
turns healthy fails `runner_failed` with its last output lines. The client
reads `FACET_SERVER_URL`; it never starts, stops or holds the tool.

### AMD GPUs

`requirements.txt` names `torch` without a version, so on Linux it installs
the CUDA build, which cannot see a Radeon card. A package that runs on AMD
declares a second, vendor-specific build with `[engine.server.amd]`:

```toml
[requirements]
gpu = true
gpu_vendors = ["nvidia", "amd"]

[engine.server.amd]
lock = "amd.lock"                          # a pip requirements file in the package folder
index_url = "https://download.pytorch.org/whl/rocm6.2"   # the extra index with the ROCm wheels
```

Both keys are required, `index_url` must be https, and the table is valid
only with `gpu = true` and `"amd"` in `gpu_vendors`. `facet registry validate`
rejects any other combination, and rejects a `lock` that is missing, that
leaves the package folder, or whose requirement lines are not all pinned with
`==` and carry a `--hash=sha256:` entry.

When the machine's chosen GPU is AMD and the package declares this table,
`facet pull` builds the server venv from the lock instead of the checkout's
requirements file: `uv pip install --require-hashes --no-deps` with
`--index-strategy unsafe-best-match` and `--extra-index-url <index_url>`.
PyPI stays the default index, the hashes in the lock are the protection, and
the pins for `torch` (`+rocm` builds) resolve from the extra index. On an
NVIDIA or CPU machine nothing changes. The completion marker of an AMD build
also records the vendor, the lock's sha256 and the index, so a machine that
changes vendor, or a lock that changes, rebuilds the server venv.

Produce the lock on a machine with the ROCm index, once, and commit it:

```sh
uv pip compile amd.in --generate-hashes --index-strategy unsafe-best-match \
  --extra-index-url https://download.pytorch.org/whl/rocm6.2 -o amd.lock
```

On an AMD machine a package that does not list `amd` is refused with
`<package> does not support AMD GPUs yet (it supports: ...)`. A package that lists `amd` but has
no `[engine.server.amd]` is refused with `<package> has no [engine.server.amd]
for AMD GPUs yet`.

On WSL2 with an AMD card, the server and the runner also get `HSA_ENABLE_DXG_DETECTION=1`
and `ROCPROFILER_REGISTER_ENABLED=0`, and their library path gains the ROCm and WSL
library directories. The package's own code does not need to set either variable. The
machine's requirements (`librocdxg.so`, `libatomic.so.1`, `/dev/dxg`, `libdxcore.so`)
are checked by `doctor` and `facet pull` before any download; see
[commands](commands.md).

Under WSL2 an AMD card can hang instead of reporting out of memory, so the
server may need to start leaving VRAM unused. A package says so with an
optional `wsl_launch_extra` list on `[engine.server]`:

```toml
[engine.server]
wsl_launch_extra = ["--reserve-vram", "20"]   # optional, defaults to []
```

The entries are appended after `launch` only when the chosen GPU is an AMD
card reported through WSL2; on any other machine the launch argv is
unchanged. The `{{port}}` token is substituted in these entries too.
`facet registry validate` rejects a non-list or non-string entries, and the
list is read at every start, so editing it applies at the next start without
rebuilding. `facet pull --plan` and `doctor` name the extra arguments when
they apply.

## Source engine

Some tools ship Python code that is not pip-installable and serves no API:
it is imported, not launched. A package like that keeps the ordinary
`python-env` engine with `transport = "cli"` and adds an `[engine.source]`
table:

```toml
[engine]
type = "python-env"                   # the only engine that carries a source
python = "3.12"

[engine.source]
repo = "https://github.com/example/tool"   # https only
rev = "<40 lowercase hex>"                 # the exact commit
```

`facet registry validate` rejects `[engine.source]` on any engine or
transport but `python-env` + `cli`, a non-https `repo`, a `rev` that is not
40 lowercase hex characters, and a package that declares both
`[engine.server]` and `[engine.source]`: a package clones either a server
or a source checkout, never both.

`facet pull` clones the repo once per home at
`<home>/servers/<package>/<version>/<shortrev>/` — a shallow, branchless
fetch of exactly `rev`, skipped when that directory already holds a verified
checkout. A `.complete` marker holding the rev is written last, so an
interrupted pull is redone by the next one. `installed` means both the
client environment and the source checkout are complete; `facet remove` and
`facet clean` free the checkout tree like a server checkout.

The runner finds the checkout in `FACET_SOURCE_DIR` and puts it on
`sys.path` itself; facet never imports the tool. The tool's own
third-party dependencies go in the package's `pyproject.toml`, as for any
other `python-env` package.

## Node engine

Some tools are Node CLIs, not Python packages. A package like that declares
`type = "node"` and pins both the runtime and every npm tarball it needs:

```toml
[engine]
type = "node"

[engine.node]
runtime = "22.21.0"                   # exact Node version
runtime_sha256 = "<64 lowercase hex>" # of nodejs.org's linux-x64 tarball

[[engine.node.packages]]
name = "@scope/tool"                  # the npm name
version = "1.2.3"                     # semver
tarball = "https://registry.npmjs.org/@scope/tool/-/tool-1.2.3.tgz"
integrity = "sha512-<base64>"         # the tarball's SRI hash
```

The FIRST `[[engine.node.packages]]` entry is not the entry script: it is
the first package whose extracted tool CLIs the staged script spawns or
requires, and every declared package is exported on `FACET_NODE_PATH` in
declaration order. The entry script itself lives in the package directory,
exactly like a Python runner. `engine.python` is required for
`python-env` and forbidden here. `facet registry validate` rejects a
non-semver runtime or package version, a malformed `runtime_sha256`, an
`integrity` that is not a valid SRI hash, a `tarball` whose host is not
`registry.npmjs.org`, and a node package whose entry file is missing.

`facet pull` downloads `node-v<runtime>-linux-x64.tar.gz` from nodejs.org
and each package tarball from registry.npmjs.org — the same three attempts
and backoff as models — verifies the runtime's sha256 and each tarball's
integrity, and extracts under the facet home: the runtime at
`<home>/runtimes/node/<version>/` (its `bin/node` is the binary facet
runs) and each package at `<home>/node_pkgs/<name>/<version>/` with the
tarball's `package/` contents at the root. Each extraction carries a
`.facet-verified` marker written last; a verified extraction is never
re-downloaded. There is no npm and no npx anywhere: nothing is installed
outside the facet home, no script runs at install time, and once pulled the
package runs with no network at all.

The pull also stages the package directory at
`<home>/envs/<package>/<version>/package/` — the whole directory, so
helper files the entry requires relatively come with it. `<env>/.complete`
holds the **sha256 of the source entry file's bytes**, and
`<env>/.package` holds the fingerprint over every file under the package
directory (`__pycache__/` and `*.pyc` excluded); both are written last,
after the copy, and a later pull restages the whole tree from scratch when
either marker no longer matches, so an edited entry — or an edited helper,
flow, scene or skill file at the same version — is picked up and an
interrupted copy is redone. The staged copy is never merged into.

Every node package writes its template with `{{node}}`, which resolves to
the managed binary, mirroring `{{python}}`:

```toml
[transport]
type = "cli"
entry = "runner.js"       # relative to the package directory, staged with it
invocation_template = "{{node}} {{entry}} {{verb}} --input {{input}} --result {{result}}"
```

The runner environment additionally exports `FACET_NODE` (the managed
`bin/node`) and `FACET_NODE_PATH` (the declared package directories,
`:`-joined) for scripts the entry spawns. `facet doctor` reports a missing
or unverified extraction, or a staged runner that is not current, with the
fix `facet pull <package>`; a verified runtime the host cannot execute is a
`machine_cannot`, not a pull problem.

## Binary engine

Some tools are single static binaries — no Python environment, no server,
no host install. A package like that declares `type = "binary"` and pins
one release archive, which is always a **zip** (extracted with the
standard library's `zipfile`, the browser precedent):

```toml
[engine]
type = "binary"

[engine.binary]
name = "rhubarb"                    # the extraction's directory name
version = "1.14.0"                  # the release version
url = "https://example.com/rhubarb-1.14.0-linux-x64.zip"  # https only
sha256 = "<64 lowercase hex>"       # of the zip archive
bin = "rhubarb"                     # executable inside the zip, possibly nested
version_arg = "--version"           # default; how facet checks the version
```

`engine.python` is forbidden here, exactly as for `node`, and
`[transport].entry` is forbidden too: there is no entry script. Every
binary package writes its `invocation_template` with the `{{binary}}`
token — `facet registry validate` rejects a template without it, a
non-https `url`, a malformed `sha256`, an empty `bin`, and a `name` or
`version` that is not a single directory name. Versions live in package
manifests, never in the core.

`facet pull` downloads the zip — the same three attempts and backoff as
models — verifies its sha256, and extracts it under
`<home>/bin/<name>/<version>/`. The executable bit is set on `bin`, and a
`.facet-verified` marker holding the archive's sha256 is written last; a
verified extraction is never re-downloaded, and a tampered archive fails
`download_failed` with nothing left behind.

`{{binary}}` is owned by the runner, not the template: it resolves to
`<home>/bin/<name>/<version>/<bin>` and the runner prepends it as
`argv[0]`, exactly as `{{node}}` resolves to the managed runtime:

```toml
[transport]
type = "cli"
invocation_template = "{{binary}} {{verb}} --input {{input}} --result {{result}}"
```

Before every run the runner re-probes `<bin> <version_arg>`: a missing
extraction or a version output that does not contain the declared version
fails `machine_cannot`, so a direct run can never execute the wrong
binary. The runner environment prepends the resolved executable's parent
directory to `PATH` — `bin` may sit nested beside sibling libraries — and
exports `FACET_BIN` with the resolved binary's absolute path, mirroring
`FACET_NODE`. `facet doctor` runs the same probe: a missing extraction
fails with the fix `facet pull <package>`; a verified binary that cannot
run, or whose version output misses the declared version, is a
`machine_cannot`, not a pull problem.

## Host-app engine

Blender and FreeCAD cannot be isolated: they are host applications driven
by a script. A package like that declares `type = "host-app"` and names the
application, the minimum version it needs, and where a person's
configuration stores the binary's path:

```toml
[engine]
type = "host-app"

[engine.host_app]
app = "blender"          # blender | freecad, the only values
min_version = "4.0"      # dotted numeric: X.Y or X.Y.Z
config_key = "blender.path"   # default: <app>.path
env = "BLENDER_EXE"      # default: BLENDER_EXE for blender, FREECAD_EXE for freecad
```

`engine.python` is required for `python-env` and forbidden here, exactly as
for `node`: a host-app package has no python environment. `facet registry
validate` rejects any other `app`, a non-numeric `min_version`, a
`config_key` that is not dotted, and an `env` that is not an environment
variable name. A two-component minimum such as `4.0` or `1.1` is accepted
and compares as `4.0.0` / `1.1.0`.

A host application is **never installed**. The binary is located in this
order:

1. the config key's value in `<home>/config.toml`, written by
   `facet config set blender.path /path/to/blender`;
2. the `env` variable, the lab's existing convention;
3. `PATH` (`blender`; for FreeCAD, `freecadcmd` then `freecad`);
4. under WSL only, the standard Windows install folders under `/mnt/c`:
   Blender in `Program Files/Blender Foundation/Blender <version>/blender.exe`,
   FreeCAD in `Program Files/FreeCAD <version>/bin/` (`freecadcmd.exe`, then
   `FreeCAD.exe`). Each folder found is probed and the highest version meeting
   `min_version` wins; unknown versions are never chosen.

`facet pull` downloads nothing and builds no environment: it resolves the
binary, probes `<binary> --version`, and compares the first dotted version
it prints against `min_version`. `is_installed` is true exactly when the
resolution and the version check pass. A missing application fails
`machine_cannot` with every location it tried, and a too-old one names the
found version, the minimum, and where it found the binary:

```text
blender 4.0+ not found (config blender.path, env BLENDER_EXE, PATH all empty); fix: facet config set blender.path /path/to/blender
blender 3.1 found, needs 4.0+ (config blender.path); fix: facet config set blender.path /path/to/blender
```

When the Windows folders hold only too-old copies, the failure names each
folder with its version and keeps the same fix:

```text
blender 4.0+ not found (config blender.path, env BLENDER_EXE, PATH all empty; Windows installs: Blender 3.1 3.1.0, Blender 3.6 3.6.0; need 4.0+); fix: facet config set blender.path /path/to/blender
```

`facet doctor` reports the same failure with the
`facet config set <config_key> /path/to/<app>` fix. It is not pull-fixable:
no pull changes it, so `pull` and `run` refuse through the doctor gate.

The template uses `{{app}}` for the resolved host binary and `{{entry}}` for
the package's script; `{{python}}` does not apply. The runner injects the
application's failure semantics itself and appends the template's remaining
arguments after them:

```toml
[transport]
type = "cli"
entry = "render.py"
invocation_template = "{{app}} {{entry}} --input {{input}} --result {{result}}"
```

- `blender` runs
  `<binary> -b --factory-startup --python-exit-code 1 --python <entry> ...`.
  The exit-code flag precedes the script flag on purpose: Blender handles
  both in command-line order, and a later flag registers too late to turn a
  script that raises into a failing run.
- `freecad` runs `<binary> <bundled freecad_run.py> --pass <entry> ...`,
  where the bundled wrapper (port of the lab's `freecad_run.py`) executes
  the script with `runpy` and exits with its code, because `freecadcmd`
  exits 0 and prints nothing when a script raises.

A failing script therefore fails the run; it is never silent. When the
resolved binary is a Windows `.exe` under WSL, path arguments — the script,
the wrapper, `{{input}}`, `{{result}}` and any remaining argument containing
`/` — cross through `wslpath -w`, as the lab's scripts do.

Runners always receive absolute `out_dir` and `piece_dir` in the request,
whatever the caller passed, so a Windows host resolves them the same way
facet does. For a Windows `.exe` host, facet also forwards its own variables
through `WSLENV`, which is the only environment a WSL-launched `.exe` sees:
path variables (`FACET_MODELS`, `HF_HOME`, and, when set, `FACET_HOME`,
`FACET_BIN` and `PLAYWRIGHT_BROWSERS_PATH`) with the `/p` flag, and
`FACET_SERVER_URL` and `CUDA_VISIBLE_DEVICES` without a flag. Any `WSLENV`
already present is kept, and no variable is listed twice.

## Capabilities and their inputs

Each capability is `[capabilities.<name>]`, its id is
`<package>.<name>` (for example `textured.strip`), and `<name>` matches
`[a-z][a-z0-9-]*`:

```toml
[capabilities.strip]
summary = "One line, shown by facet list and describe."
kind = "text"   # audio | video | image | cad | presentation | text | document | post
```

`kind` is the asset the capability writes; it alone picks the preview
schema and the viewer (`textured` tools make `text`; long written
documents make [`document`](#the-document-kind); a network post makes
[`post`](#an-outward-capability), which is the one outward kind).

The `summary` is English and required: it is the default every surface
shows, 1 to 120 characters. A summary over 120 characters still loads
silently, so a registry a little ahead keeps working; `facet registry
validate` lists it, and strict
validation (`facet registry validate --strict`) rejects it. A capability
may add localized summaries in
`[capabilities.<c>.i18n.<lang>]`, one `summary` per language, with `<lang>`
a lowercase language tag. Each localized summary is 1 to 200 characters,
`facet registry validate` rejects a malformed tag or a wrong length, and
`facet describe <capability> --json` reports them under `data.i18n`:

```toml
[capabilities.strip]
summary = "One line, shown by facet list and describe."
kind = "text"

[capabilities.strip.i18n.es]
summary = "Una línea, que muestran facet list y describe."
```

```json
{"data":{"i18n":{"es":{"summary":"Una línea, que muestran facet list y describe."}}}}
```

A capability may declare four optional discovery keys, all reported by
`facet list --available --json` and `facet describe` only when declared:
`task` (one id from core's closed task list), `recommended` (the machine
tiers it is the pick for: `no-gpu`, `gpu-8`, `gpu-24` — at most one
capability per task may claim a tier), `when` (one sentence, 1 to 160
characters, on choosing it over its task siblings) and `timing` (measured
durations as free text, 1 to 240 characters, with per-language variants
beside the summary):

```toml
[capabilities.strip]
summary = "One line, shown by facet list and describe."
kind = "text"
task = "transcribe"
when = "Use it for a single dry narrator over slides."

[capabilities.strip.recommended]
no-gpu = true
```

Inputs are fields under `[capabilities.<c>.inputs.<field>]`:

```toml
[capabilities.strip.inputs.width]
type = "integer"
default = 80
min = 10
max = 300

[capabilities.strip.inputs.text]
type = "string"
required = true
pattern = "^[^\\n]+$"
```

`type` is required, one of `string`, `integer`, `number`, `boolean`,
`enum` (with `values`), `path` (resolved relative to the piece file, must
exist), `array` and `object`. An `array` is one level deep: `items` is
either a table of named subfields for arrays of objects
(`[capabilities.<c>.inputs.<f>.items.<sub>]`) or a single scalar item
schema (`items = { type = "number", min = 0 }`, one of `string`,
`integer`, `number`, `boolean`, `enum`, `path`) for coordinate-style
lists such as `origin = [10, 20]`. An `object` declares its named
subfields under `fields` the same way (`origin = { lat = ..., lon = ... }`).
Nesting stops there: inside `items` or `fields` only scalar fields and
scalar-item arrays are allowed — no arrays of objects, no objects. An
object-item array may still name a subfield `type`, since its value is a
table, not a string.
Optional keys are `required`, `default`, `description`, `min`, `max`,
`multiple_of` (on `integer` and `number`: the value must be a multiple),
`pattern` (fullmatch), `min_items`, `max_items` (on `array`, with
`max_items` at least `min_items`) and `values`; each option is only
valid on its types. A `pattern` field's `description` is the rule a caller
sees when its value fails the pattern, so state the rule in words there
and never the regular expression. Verify thresholds and the viewer:

```toml
[capabilities.strip.verify]
thresholds = { columns_max = 300 }

[capabilities.strip.preview]
viewer = "text"     # the viewer must exist under viewers/
```

Every capability declares its `[capabilities.<c>.preview]` table —
`validate` rejects a capability without one, for every kind: no kind
ships without an agent preview. Omitting `viewer` keeps `generic`.

A capability may offer one gallery tool — a button the folder gallery
shows on the cards it opens — with an optional
`[capabilities.<c>.preview_tool]` table:

```toml
[capabilities.strip.preview_tool]
label = "Mark up"              # 1 to 24 characters, shown on the button
accepts = ["text", ".txt"]    # asset kinds or file suffixes with a leading dot
```

`label` and `accepts` are both required when the table is present.
`accepts` is a non-empty list where each entry is either an asset kind
(`audio`, `video`, `image`, `cad`, `presentation`, `text`, `document`,
`post`) or a file suffix written with a leading dot (for example
`".png"`). `facet registry validate` rejects a table without `label`
or `accepts`, a bad value, and the table on a package whose runner
does not register the `serve` verb:

```python
@runner.verb("serve")
def serve(req: Request) -> dict:
    asset = req.inputs["asset"]    # absolute path of the asset's main file
    port = int(req.inputs["port"])  # the loopback port facet picked
    token = req.inputs["token"]    # the random token for this session
    ...bind 127.0.0.1:<port>, serve until done...
    return {}
```

The `serve` verb is long-running: facet starts it with the runner
protocol's usual machinery — the package's own environment and its
secrets handoff — with `inputs` holding `asset`, `port` and `token`
and `out_dir` a temporary directory. The runner binds
`127.0.0.1:<port>` and serves until the person is done or its own idle
limit; the result file is written when it exits. The tool is the
package's own server: facet never proxies it, reads what it writes,
or sets CORS headers — the package checks its token and `Origin`
itself.

A capability may declare exactly which manifest models it uses:

```toml
[capabilities.profile]
summary = "Register the speaker's own voice."
kind = "audio"
models = []
```

`models` lists `[[models]]` ids from the same package; anything else is
rejected (`unknown model <id>`), as is a non-list or a non-string entry.
The gate follows the declaration: the piece needs acceptance only for the
listed models, so an empty list needs no acceptance at all. A capability
without `models` keeps the package-wide gate. A capability with a `model`
input never declares `models`: the piece selects its model, so the gate
follows the piece instead. `facet describe` lists the same models the gate
would ask for: the declared ones, or the package's when the capability has
a `model` input or declares nothing.

When one capability offers several flows through an enum input (a
`workflow` input, for example) and only some flows need a licence, the
capability maps each flow value to the models that flow uses:

```toml
[capabilities.comfy.inputs.workflow]
type = "enum"
values = ["z-image-turbo", "flux-pro"]
default = "z-image-turbo"

[capabilities.comfy.flow_models]
z-image-turbo = []
flux-pro = ["flux3-klein-vae"]
```

`flow_input` names the enum input (default `"workflow"`); each key must
be one of its values and each id a `[[models]]` id from the same package,
or `facet registry validate` rejects the manifest. The run gate then
requires acceptance only for the models of the flow the piece chose — or
of the input's default when the piece omits it — and `pull` reports one
locked row per flow, omitting the flows whose models need no acceptance.
A flow value the mapping does not name falls back to the package-wide
gate, so an unknown flow stays fail-closed.

A piece can also bring its own flow file through a `path` input. Name that
input with `own_flow_input`, beside `flow_models` and `flow_input`:

```toml
[capabilities.comfy.inputs.flow]
type = "path"
description = "A flow file of your own."

[capabilities.comfy]
own_flow_input = "flow"
```

`own_flow_input` must name an input of the same capability whose type is
`path`; the capability must also declare `flow_models` and `flow_input`, or
`facet registry validate` rejects the manifest. When the piece itself writes
that input, the run gate reads the file and requires acceptance for each manifest
model whose file name appears anywhere in its JSON. The models the file
loads are the ones gated, not the default flow's. A name with sub-folders,
written with either `/` or `\`, matches by its last segment.
Declarations of the same `path` with the same non-empty `sha256` are one
file: the first free declaration stands for it, or the first declaration when
none is free.
Declarations of one `path` with different or empty `sha256` values are all
kept. A file the piece loads but no `[[models]]` entry declares requires no
acceptance here, and the package's runner still refuses to load a model
that has no pinned entry. A file that cannot be read or is not a JSON object
stops the run with `invalid_input` before anything is gated or spent. An
input the piece leaves out keeps the gate it had before, even when the input
has a default: the default flow's models are gated as they always were.
`pull --plan` still lists the package's models, since a pull downloads every
file of the package. The dry run of a piece with its own flow lists the same
models the run asks for, so the dry run shows the models that flow loads.

## The runner protocol

Registry runners are code that arrives from the network, so facet never
evaluates a piece: the piece is data, the tool runs inside the package's
own uv environment, and the conversation between facet and a runner is a
file protocol. facet writes a **request file**,
`{"protocol": 1, "verb", "capability", "inputs", "out_dir", "piece_dir",
"models", "assets", "renewals_file", "package"}` (a `doctor` request adds
`"depth": "quick" | "full"`; `package` is the manifest `name`, and older
requests without it still work), and the runner writes a **result file**: for `run`, its tool and
one entry per asset; for `verify`, one verdict per asset; for `doctor`, a
`{"name", "ok", "detail", "fix"}`-list of checks; for `auth`, a `secrets`
map of the values it obtained (see [Secrets](#secrets)). A `file` is one bare
name inside the run's temporary directory, never a path and never the
reserved `.facet-` prefix. `renewals_file` is the path of a per-call, empty
UTF-8 file where the runner records a refreshed secret (one `name=value` line
per renewal); facet stores declared renewals and deletes the file and its
directory after every verb, by success, failure or exception. The runner is
invoked through the manifest's `transport.invocation_template` with
`{{python}}` (the environment's own interpreter), `{{entry}}`, `{{verb}}`,
`{{input}}` and `{{result}}`, in its own process group, with `FACET_MODELS`
pointing at the models directory.

The `facet_runner_sdk` module ships with facet and is copied into every
environment; the registry's shared modules, when a package declares
`uses`, are copied the same way as `facet_lib`, so a runner may
`from facet_lib import <name>`. A package runner otherwise writes tool
code and nothing else:

```python
from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict:
    text = req.inputs["text"]
    out = req.out_dir / "strip.txt"
    ...  # write the asset with the real tool
    return {
        "tool": {"name": "textured", "version": "0.1.0"},
        "assets": [
            {
                "file": "strip.txt",
                "name": "strip",
                "kind": "text",
                "mime": "text/plain",
                "properties": {...},
                "params": {...},
                "seed": None,
                "inputs": [],
            }
        ],
    }


runner.main()
```

`req` carries the request: `inputs` (validated, defaults filled, paths
absolute), `out_dir`, `piece_dir`, `assets` (on `verify` and `preview`),
`depth` (on `doctor`), `renewals_file` and `model_path(id)`; the module-level
`secret(name)` reads one declared credential and `renew_secret(name, value)`
records a refreshed one so facet keeps it after the verb ends (see
[Secrets](#secrets)). A verb that rejects the caller's input by raising
`ValueError` prints one `error: <message>` line on stderr without a
traceback and exits `2`, which facet maps to `invalid_input` (exit `2`)
carrying that message (or `runner <verb> rejected the input` when no
`error:` line was printed). `SecretNotSet`, an unknown verb, or any other
exception exits `1`, which facet turns into `runner_failed` (exit `9`) —
with the one exception of a missing `doctor` verb, which the SDK answers
politely so `facet doctor` can name the fix.

## The four verbs plus doctor, plus skill

A package is finished only with all of these:

- its input `schema`, validated before anything runs, so an invalid piece
  never wastes a machine's time;
- `run` — makes the assets and declares their kind and properties;
- `verify` — judges its own assets against the capability's thresholds;
  `facet check` calls it again, so it must be pure and repeatable;
- `preview` — writes `<asset>.preview.json`, matching the kind's schema
  under `schemas/preview/`;
- its **`doctor`** at the `quick` and `full` depths, with a fix for every
  failing check it may report:

  ```python
  @runner.verb("doctor")
  def doctor(req: Request) -> dict:
      checks = []
      try:
          import thetool
      except ImportError as exc:
          checks.append(
              {
                  "name": "imports",
                  "ok": False,
                  "detail": f"the tool does not import: {exc}",
                  "fix": "facet pull textured",
              }
          )
      ...
      return {"checks": checks}
  ```

  `quick` must finish in about 10 s and write nothing (imports, files,
  versions); `full` may take up to 30 s and may write one throwaway
  output into `req.out_dir`, which facet deletes. facet enforces both
  timeouts, `pull` and `run` gate on the quick depth, and
  `facet registry validate` refuses a runner that does not register
  `doctor`.

- its **skill** — `skill/SKILL.md` plus optional
  `skill/references/<ref>.md`. `SKILL.md` opens with a front-matter block
  between two `---` lines holding exactly `name:` (the package name) and
  `description:` (one line, 20 to 200 characters, saying when an agent
  should use the package), and its body has these level-2 headings, in
  this order: `## When to use`, `## Pieces` (one complete piece example
  per capability in a fenced `toml` block), `## Judging the result`,
  `## Pitfalls`. Every capability id of the package appears in the body.
  Skills are never installed; agents read them live with
  [`facet skill <package>`](commands.md#facet-skill).

`facet registry validate` checks the skill's front matter and headings,
every viewer a capability names, unique model ids, and each runner
entry's verb registrations. Exit `0` when the registry is clean and `2`
otherwise; make that check part of the package's CI before the pull
request goes up.

## `facet_runner_sdk` in one breath

Copied into every environment as `facet_runner_sdk` at pull time, so the
runner a registry ships is the runner that runs — one import, four verbs
at most, and the same protocol on every package. The lab keeps the SDK
with facet's core; a package never vendors a copy.
