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
"Texto"}}}}`). A registry a little ahead still loads: an overlong summary
or an unknown key in a package entry, capability, input or `i18n` table is
one `warning: <file>: <keys>: <problem>` line on stderr per command (and a
`warnings` list with `--json`); `facet registry validate --strict` reports
them as errors.
