---
title: Licences
description: How models with terms are accepted once, explicitly, before facet uses them.
order: 6
---

# Licences

Some models come with terms — a non-commercial licence, for example. Such
a model is used only after the person who governs the machine has accepted
its terms once, explicitly, with `facet license accept`. Only that verb
accepts; `pull` and `run` never accept on their own. A pull installs the
environment and every model that needs no acceptance and reports the flows
that stay locked with the command that unlocks them; a run of a locked flow
fails with that command until the owner accepts. No environment variable
accepts licences.

## Accepting

```bash
facet license accept               # at a terminal: pick from the pending ones
facet license accept <model-id>    # name one; facet asks for the id back
facet license accept <model-id> --yes   # an agent the person directs
facet license list                 # every model that requires acceptance
```

`facet license accept <model-id>` runs the flow below. For an unaccepted
model `termsy-weights` under CC-BY-NC-4.0, the listing reads:

    termsy-weights CC-BY-NC-4.0 not accepted

`accept` holds the facet lock exclusively, like `pull`, `rm` and `gc`;
`list` takes no lock. The model id must exist in the registry, otherwise
`invalid_input` (exit 2) lists the ids that require acceptance in
`details.known`. A model with `requires_acceptance = false` answers
`nothing to accept` and exits 0.

Accepting always prints to stderr first what is being accepted: the model
id, its package, its `spdx`, `commercial_use`, `terms_url`, and a line
saying that accepting makes the person who runs facet responsible for
complying with these terms.

The confirmation names the exact text to type, quoted, so the person never
has to guess the id. For `termsy-weights` it reads:

    Type "termsy-weights" to accept, or press Enter to cancel:

In the wizard the same question reads `Type "termsy-weights" to accept
[default: cancel]:` instead.

- The exact model id records the acceptance. Anything else records
  nothing and exits 2 with a message naming what was expected.
- Enter cancels: nothing is recorded, facet prints
  `cancelled; nothing was recorded`, and exits 0.
- Without `--yes`, a named model needs both stdin and stdout to be a
  terminal. Off a terminal it fails with `license_needs_person` (exit 10)
  and the hint `run it in a terminal, or pass --yes`.
- With `--yes`, the acceptance is recorded at once — no question is asked.
  This is the agent path: a person who directs an agent to pass `--yes` is
  the person accepting, and the same responsibility applies. The record
  says so with `method: "flag"`.

Accepting again replaces the earlier record for that model. A licence
change asks again: a record matches only while its `spdx` equals the
manifest's current `spdx`.

## Choosing from the pending ones

`facet license accept` with no model id is the wizard, for a person. It
runs when stdin and stdout are terminals and neither `--json` nor `--yes`
is given; in every other case the verb fails with `invalid_input` (exit 2)
naming the pending ids and the form `facet license accept <model-id>`.
`--yes` never accepts more than the one model named.

The wizard first prints the banner, then lists every model that needs
acceptance and has none recorded, whether or not its package is
installed — a pending model of a package that is not installed is exactly
the case a person can settle up front, before any pull leaves its flows
locked. Each line shows the model id, its package, whether that package is
installed, its SPDX and whether commercial use is allowed:

    omnivoice  omnivoice (not installed)  CC-BY-NC-4.0  commercial use not allowed

Pick one with the arrow keys, or `done` to quit. Picking a model shows
its terms in a panel and then the confirmation above; after an acceptance,
a cancel or a mismatch it returns to the list, which is re-read on every
pass, so an accepted model no longer appears. When nothing is pending the
wizard says `no model needs acceptance` in one line. It exits 0 when
nothing is pending or the person picks `done`, and exits 130 printing
`cancelled` on Ctrl+C, recording nothing that had not already completed.

## Backend-owned models

A model with `backend = true` in the manifest is served by the backend:
facet never fetches it and never hash-checks it. `pull` skips it and says
so on stderr:

```text
model omnivoice-v1 backend-owned, skipped
```

Its terms still apply. `accept` and `list` treat a backend-owned id
exactly like a downloadable one, and `run` requires acceptance for the
pieces that select it (see below) — a missing record fails with
`license_not_accepted` (exit 4) and the `facet license accept <model>`
command, even though there is nothing to download.

## Locked flows

`facet pull` never refuses on acceptance and never downloads an unaccepted
model. It installs the environment and every model that needs no
acceptance, and reports each flow that stays locked: the capability, the
unaccepted model locking it, its licence and terms URL, and the exact
command that unlocks it (`facet license accept <model>`). A model whose
record is `locked` carries that command in its pull record too. A package
whose every flow needs an unaccepted model still installs its environment
and reports every flow as locked rather than failing. `facet pull --plan`
shows the same locked flows and unlock commands before anything is
installed, and its reason reads `fits this machine, N flow(s) locked`
(singular for one) instead of `fits this machine` alone. Every locked
model also names its commercial cap (the manifest's `commercial_cap`, for
example a revenue limit), accepted or not, so a cap is never silent; a
capability with a per-flow mapping reports one row per locked flow naming
its flow, and omits the flows whose models need no acceptance.

Running a locked flow still refuses with `license_not_accepted` (exit 4)
and its accept command. Once the owner accepts, the flow's model is fetched
on demand — with the same sha256 checks as the pull — and the flow runs.
`--yes` and every other flag never accept a licence; only `facet license
accept` does. An already accepted licence behaves as before.

## Which models a run requires

`facet run` gates per piece, after the piece inputs are read. When the
capability declares a `model` input, the piece's value names the manifest
model id the run requires — exact id equality, nothing fuzzier — and only
that model needs acceptance. A piece selecting an ungated model runs with
no acceptance recorded. A capability with a `model` input never declares
`models`: the two never mix.

A capability without a `model` input may declare `models = [...]` in its
package manifest, naming the `[[models]]` ids it uses. The gate then
asks acceptance only for those models; an empty list means the capability
uses no manifest model and needs no acceptance at all. Without a
`models` declaration, a capability keeps the package-wide gate: every
gated model of the package needs acceptance. `facet describe` lists the
same models the gate would ask for.

A capability whose flows use different models maps each value of an enum
input to the models that flow uses, under
`[capabilities.<name>.flow_models]` (values are lists of `[[models]]`
ids from the same package; `flow_input` names the enum input and defaults
to `workflow`). The run gate then asks acceptance only for the models of
the flow the piece chose — or of the input's default value when the piece
omits it — so a free flow runs beside an unaccepted capped model while a
locked flow still refuses with `license_not_accepted` (exit 4), the model,
its terms URL and the `facet license accept <model>` command. Without a
mapping the gate keeps requiring all of the capability's models. `pull`
reports one locked row per flow instead of one per capability.

A capability that declares `own_flow_input` lets the piece bring its own
flow file. When the piece supplies that input, the run gate asks acceptance
only for the manifest models the file really loads, found by their file
names inside the file, not the models of the default flow. A piece that
leaves the input out keeps the default flow's gate. The full rules are in
[adding a package](adding-a-package.md); `facet run --dry-run` lists the
same models the run asks for.

## What the record keeps

```json
{"version": 1, "accepted": [{"model": "termsy-weights", "spdx": "CC-BY-NC-4.0", "terms_url": "https://…", "commercial_use": false, "by": "you", "at": "2026-10-23T01:02:03Z", "method": "interactive"}]}
```

The record lives at `~/.facet/state/licenses.json` (`FACET_HOME` when
set). It keeps three things about who accepted and when:

- `by` — the system login name; no e-mail or other identity is stored;
- `at` — the UTC instant of the acceptance;
- `method` — `"interactive"` (typed in the terminal) or `"flag"`
  (`--yes` passed by command line).

An accepted record may also carry a `backend` map of backend repo ids to
catalogue receipts, each with `fingerprint` and `at`; records without it
keep working.

Acceptance happens through `license accept` alone, and until then the
run gate and `doctor` name the exact accept command while `pull` reports
the locked flows that command would unlock.

## Listing

`facet license list` prints one line per registry model that requires
acceptance, each with a status. For an unaccepted model, a listing line
reads:

```text
termsy-weights CC-BY-NC-4.0 not accepted
```

Lists every registry model that requires acceptance, with a status per
model: required or not needed. `facet license list --json` reports the
same as data: `{"models": [...]}`. A registry whose models all need no
acceptance prints nothing — no news is the clean news.

The acceptance state of one capability's models is also visible up front:
`facet describe <capability>` reports per model its `spdx`,
`commercial_use`, `commercial_cap`, `requires_acceptance` and whether it is
already `accepted` (see [commands.md](commands.md#facet-describe)).
