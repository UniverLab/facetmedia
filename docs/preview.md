---
title: facet preview
description: How facet shows an asset to an agent as data and to a person through its viewer.
order: 4
---

# `facet preview`

`facet preview` shows one asset facet made: to an agent as data, to a
person through the capability's viewer. It also shows a whole folder —
every asset below it that has a record — as one gallery. Both forms speak
the same `--json` contract as everything else and take no lock.

```console
$ facet preview out/take-voice.wav --json          # the record plus the preview file
$ facet preview out/take-voice.wav                 # serve the viewer, open the browser
$ facet preview out/take-voice.wav --no-open       # serve the viewer, print the URL only
$ facet preview out/take-voice.wav --port 8901 --idle-timeout 60
$ facet preview ~/facet-verify/pieces              # the whole folder, as a gallery
```

One kind needs its own words, not its own route: a `document` asset is
previewed through its capability's viewer like everything else — see
[documents](#documents).

The argument names the asset, its record, or a folder. The record's
provenance names the capability, whose package must still be installed
**only when the preview must be rebuilt**: when `<asset>.preview.json` is
missing or older than the asset, facet calls the runner's `preview` verb,
and with the package gone it fails with `not_installed` and the hint
`facet pull <package>`. A preview file that is not older than its asset is
fresh: facet shows it as it is, installed package or not, because the
finished piece already holds everything the viewer needs.

## Agent form: `facet preview <asset> --json`

Nothing is opened and no server starts. The data is
`{"asset", "record", "preview", "images"}`: the asset's path relative to
the working directory, its record, the parsed preview file, and the
preview's images as absolute paths (an empty list for an asset whose
preview lists no image files):

```json
{"asset": "assets/canopy.txt", "images": [], "preview": {"fields": {"columns": 60, "font": "dos_rebel", "rows": 9}, "kind": "text", "preview": 1, "summary": "DOS Rebel · 60×9"}, "record": {"name": "canopy", "kind": "text", "…": "the full record, as run --json reports it"}}
```

An agent reads the preview instead of the asset: a misheard line in a
narration shows up in its preview, so does a misplaced hole in a CAD part.
The per-kind fields a preview may carry are published by the registry, one
draft-2020-12 schema per asset kind:

- [`audio.schema.json`](https://github.com/UniverLab/facetmedia-registry/blob/main/schemas/preview/audio.schema.json)
- [`cad.schema.json`](https://github.com/UniverLab/facetmedia-registry/blob/main/schemas/preview/cad.schema.json)
- [`generic.schema.json`](https://github.com/UniverLab/facetmedia-registry/blob/main/schemas/preview/generic.schema.json)
  (the fallback for kinds without their own, including `text`)

A package whose preview does not match its kind's schema is a registry
review blocker — see the [schemas README](https://github.com/UniverLab/facetmedia-registry/blob/main/schemas/preview/README.md).

### Document pages

A `document` preview writes the PDF's page images, one PNG per page in
page order, as its `pages` list plus a `page_count`. The names are paths
relative to the asset's directory, so the deck runner's pages are
`preview/page-01.png`, `preview/page-02.png`, and so on. The agent form
rides them on the same `images` array, at most
10 pages; past 10, the `preview` object carries `truncated: true` and the
rest of the pages never reach the agent — it still sees them through
`preview.pages`, so judging the text layout of a 300-page thesis means
asking the package for what pages matter, not facet for the whole book:

```json
{"asset": "assets/thesis.pdf", "record": {"name": "thesis", "kind": "document", "…": "the full record"},
 "preview": {"kind": "document", "preview": 1, "page_count": 11, "pages": ["preview/page-01.png", "…", "preview/page-11.png"], "summary": "a footnoted draft", "truncated": true},
 "images": ["/abs/out/preview/page-01.png", "…", "/abs/out/preview/page-10.png"]}
```

## Person form: `facet preview <asset>`

The viewer is the capability's `preview.viewer` (default `generic`) from
the registry snapshot in use, at `viewers/<viewer>/`; the shared kit lives
at `viewers/_kit/`. Facet serves them on 127.0.0.1 — a free port, or
`--port` — read-only except for the guarded review write below: `/viewer/...`
from the viewer's directory, `/kit/...` from the kit, `/asset/<name>` for
the asset, its record, its preview file and its images, plus
`GET /review.json` and `POST /review/add` (see [Review marks](#review-marks)).
`<name>` is a path relative to
the asset's directory, so a deck's `preview/page-01.png` is fetched at
`/asset/preview/page-01.png`; nothing else under that directory is served,
there is no directory listing, and any other path is 404, as is any path
with `..`. A failure while serving answers 500 with a short plain-text body
and is logged to the run log; nothing is printed to the terminal.

Every file response carries `Accept-Ranges: bytes`, and one `Range`
answers 206 with exactly those bytes — `bytes=<first>-<last>` (an end
past the file is clamped to it), `bytes=<first>-` to the end of the
file, or `bytes=-<count>` for the file's last `<count>` bytes — so
audio and video seek, on a phone browser too. `HEAD` answers the same
headers with no body; a range starting at or past the file's size
answers 416 with `Content-Range: bytes */<size>`; a malformed range, a
unit other than `bytes`, or several ranges in one header is answered
with the whole file as usual. The gallery's `/asset/<name>` answers
ranges the same way.

The viewer opens at `http://127.0.0.1:<port>/viewer/index.html?asset=<name>`,
which is always the first line facet prints to stdout; it then opens that
URL with `wslview`, `explorer.exe`, `xdg-open` or `open`, whichever fits
the platform. With `--no-open`, or when no opener works, the printed URL
is all you get:

```console
$ facet preview assets/canopy.txt --no-open
http://127.0.0.1:39651/viewer/index.html?asset=canopy.txt
```

The server runs in the foreground and stops on Ctrl+C or after
`--idle-timeout` seconds without requests (default 600). A viewer missing
from the registry falls back to `generic`; when that is missing too, facet
prints the preview JSON and exits 0. The core carries no HTML of its own —
the viewers live in the registry's
[`viewers/`](https://github.com/UniverLab/facetmedia-registry/blob/main/viewers/README.md),
one directory per kind with a `_kit/` shared between them.

### Review marks

A viewer can read the asset's correction marks and leave one. `GET
/review.json?asset=<name>` answers the same data as
`facet review <asset> --json`, and `POST /review/add` takes
`{"asset", "text", "at"}` — `at` is the review module's locator — and
answers the stored mark. A stored mark always carries `"author": "person"`,
whatever the posted body says.

Writing is guarded. The server mints one session token per run and hands it
to the viewer inside a document the viewer already loads: the preview
document carries it for one asset, `/gallery.json` carries it (as
`tool_token`) for a gallery — never in a URL. A mark is stored only when
the request presents the token as `X-Facet-Token`, compared in constant
time; an `Origin` header, when present, must be this server's own origin;
and `Host` must name this server (`127.0.0.1:<port>`), so a request that
reaches the server through a forwarded port from another origin is refused.
Anything else is `403` and writes nothing. A body past 8 KiB is `413`; a
locator or text the review module refuses is `400` with its message. Only
the review file beside an asset the server serves is ever written: an asset
outside the served roots, or one without a record, is `404`, and every
other `POST` is `404` too — the server still refuses every other write.

### Documents

A `document` asset is served like every other kind: through the same
single-asset server, with its capability's viewer — `generic` until a
document viewer of its own exists. Facet prints and opens the server's
`http://127.0.0.1:<port>/viewer/index.html?asset=<name>` URL; never a
`file://` URL, which a WSL browser cannot open. The PDF itself is served
beside it at `/asset/<name>` as `application/pdf`, so the browser renders
it inline, and its page images are served at `/asset/preview/page-NN.png`
for a package that writes them under `preview/`:

```console
$ facet preview out/thesis.pdf --no-open
http://127.0.0.1:39651/viewer/index.html?asset=thesis.pdf
$ curl -s -o /dev/null -D - http://127.0.0.1:39651/asset/thesis.pdf | grep -i content-type
content-type: application/pdf
```

## Folder form: `facet preview <folder>`

`facet preview <folder>`, or `facet preview` in the folder you are in,
collects every asset below the folder, recursively, that has a sibling
`.facet.json` record, and sorts them by their path relative to the folder.
Collecting also reads the active registry snapshot, to name each package's
facet — an empty home fetches that snapshot once, as the first run always
does. No runner starts until a card is opened: each asset's `.preview.json`
is classified, and nothing else runs. The served gallery shows the same
cards newest-first instead of path order; see [the gallery](#the-gallery).

- `fresh` — the preview file is not older than the asset;
- `stale` — the preview file is older than the asset;
- `missing` — there is no preview file.

`--kind image|audio|video|document|text|cad|post` keeps one kind. A folder that
holds no assets — after the filter — is `invalid_input`, exit 2, and the
message names the folder.

### Agent form: `facet preview <folder> --json`

Nothing is opened, no server starts and no runner runs. The data is
`{"folder", "assets"}`: the folder's name and one entry per asset, in path
order:

```json
{"folder": "pieces",
 "assets": [
   {"asset": "caja/caja-product.png", "bytes": 48213, "capability": "conjure.image",
    "created": "2026-11-12T10:04:11Z", "duration_s": null, "facet": "image",
    "kind": "image",
    "preview": {"preview": 1, "kind": "image", "summary": "a boxed product"},
    "preview_state": "fresh", "verified": true},
   {"asset": "voices/intro.wav", "bytes": 911020, "capability": "speak.voice",
    "created": "2026-11-12T10:09:52Z", "duration_s": 4.25, "facet": null,
    "kind": "audio",
    "preview": null, "preview_state": "stale", "verified": false}
 ]}
```

`kind`, `capability`, `created`, `bytes` and `duration_s` come from the
record (`duration_s` is null when the record states none); `facet` is the
facet id of the record's package in the active registry snapshot, null when
the snapshot names no such package or cannot be read at all — it is that
id, not the facet version the envelope's own `facet` key carries; `verified`
is true only when the record's check passed; `preview` is the parsed preview
file for a fresh asset and null otherwise. `network`, `post_state` and `url`
come from the record's properties, so a `post` receipt shows the network, the
state the network holds and its public URL on one line; every other kind
reports them as null.

### The gallery

A person gets one server on 127.0.0.1, serving exactly these routes. It
writes nothing but the preview a card builds on `/open/<n>` and the review
marks on `POST /review/add`:

| route | what it serves |
| --- | --- |
| `/gallery/…` | the registry snapshot's `viewers/gallery/`; the page printed is `/gallery/index.html` |
| `/kit/…` | the shared kit, as for one asset |
| `/gallery.json` | `{"folder", "assets", "signature"}`: one card per asset, newest first |
| `/gallery.sig` | the current `signature` as `text/plain; charset=utf-8`, recomputed from the folder on every request |
| `/thumb/<n>` | the asset itself for an image, otherwise the first image of its fresh preview, otherwise 404 |
| `/open/<n>` | makes the card the current asset and answers 302 to `/viewer/index.html?asset=<name>`, a `document` included, building the preview first when it is `stale` or `missing` and its package is installed; a failed build answers 500 with a plain-text body naming the asset and the runner's error, and leaves the card; otherwise 404 |
| `POST /tool/<n>/<package>` | starts the named package's `serve` verb for the card's asset and answers `{"url"}` (see below); anything else 404 |
| `/viewer/…` | the current asset's viewer, as for one asset |
| `/asset/<name>` | the current asset's own files, as for one asset |
| `GET /review.json?asset=<name>` | a card's marks, as `facet review <card>` lists them; 404 off the folder or without a record |
| `POST /review/add` | store one correction mark for a card, guarded by the gallery's `tool_token` as above; 404 off the folder |

A failure while serving — any route, any cause — answers 500 with a short
plain-text body and is logged to the run log; nothing is printed to the
terminal.

### Gallery tools

`/gallery.json` carries, beside the cards, a `tool_token`: the gallery's
own token for starting tools. Each card's `tools` lists every installed
package whose `preview_tool.accepts` matches the card — its kind or its
file suffix — as `{"package", "label"}`; a card with no match has an
empty list.

`POST /tool/<n>/<package>` starts that package's `serve` verb for the
card's asset on a free port, with `inputs` holding `asset` (the absolute
path of the asset's main file), `port` and a random `token` for the
session. Only the gallery's own page may call it: the request must carry
`X-Facet-Token` with the `tool_token`, its `Origin`, when present, must
be this server's origin, and its `Host` must be `127.0.0.1:<port>` —
anything else gets 403. A valid request polls the tool's
`GET http://127.0.0.1:<port>/health` for up to 15 seconds and answers
`{"url": "http://127.0.0.1:<port>/?token=<token>"}`; a tool that never
turns healthy answers 502 with the last lines the tool printed. A
second request for the same card and package returns the running tool's
URL instead of starting another one.

The tool is the package's own server: facet does not proxy it, does
not read what it writes and does not set CORS headers; the package
checks its token and `Origin` itself. The tools the gallery started
are stopped — their process groups killed — when the gallery server
stops.

A card carries the `--json` fields without `preview` — `facet` among them,
with the same meaning — plus `n` (the index the routes use), `name` and
`package` (from the record), `thumb` and `open` (a route, or null),
`tools` (the installed gallery tools opening this card, as
`{"package", "label"}` entries — an empty list when none matches),
`updated_at` and `fingerprint`. `updated_at` is the record file's
modification time, UTC ISO-8601 ending in `Z`; `fingerprint` is a SHA-256 hex
string over the card's record bytes and asset bytes, each length-framed, so
it changes whenever either side changes. `signature` is one string derived
from the ordered list of every card's `fingerprint`, so it changes exactly
when a card appears, disappears or changes. Cards run newest first by
`updated_at`, the asset path breaking ties, and each card's route index
follows that order. A fresh card always has an `open` route; a stale or
missing card has one when its package is installed — opening it builds the
preview first, through the same runner call `facet preview <asset path>`
makes, and the card turns fresh. A card whose package is not installed has
`open: null`.

### Keeping the page current

Both card routes are recollected from the folder on every request: a new,
changed or removed record shows up without reopening the gallery. The page
contract is: while its tab is visible, poll `/gallery.sig` every two
seconds; when the signature differs, refetch `/gallery.json` and update the
cards in place, preserving scroll and selection. The page marks what is new
by `fingerprint`: it keeps the set of fingerprints it has already shown in
`localStorage`, keyed by folder path, and counts cards whose fingerprint is
not in the set as new — in the title and the header — until they have been
shown. `/gallery.sig` builds no viewer, thumbnail or preview, so the
two-second poll stays cheap.

Builds run one at a time: a card opened while another is still building
waits for that build, then starts its own. The route answers when the
build is done — nothing is left running in the background.

One asset is current at a time: opening a second card replaces it, so a
tab left on the earlier asset stops loading its files, and both `/viewer/`
and `/asset/` answer 404 before any `/open/<n>`.

```console
$ facet preview ~/facet-verify/pieces --no-open
http://127.0.0.1:39651/gallery/index.html
```

Off a terminal — `facet preview <folder> | less`, or a script — the cards
are printed as JSON and no server starts. When the snapshot has no
`viewers/gallery/index.html` (an older snapshot) the list is printed as a
plain table instead — off a terminal too — and facet exits 0.

`--no-open`, `--port` and `--idle-timeout` mean what they mean for one
asset: the same server, the same opener, the same idle stop.
