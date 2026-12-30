<p align="center">
  <img src="https://raw.githubusercontent.com/UniverLab/.github/main/assets/banner-facetmedia.svg" alt="facetMedia"/>
</p>

<p align="center">
  <a href="https://github.com/UniverLab/facetmedia/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/UniverLab/facetmedia/ci.yml?branch=main&style=for-the-badge&label=CI" alt="CI"/></a>
  <a href="https://pypi.org/project/facetmedia/"><img src="https://img.shields.io/pypi/v/facetmedia?include_prereleases&style=for-the-badge&color=E8C547" alt="PyPI"/></a>
  <img src="https://img.shields.io/badge/Status-Beta-E8C547?style=for-the-badge" alt="Status"/>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache--2.0-2E8B57?style=for-the-badge" alt="License"/></a>
</p>

facet installs each creation tool (Kokoro, Whisper, FFmpeg, CadQuery, …)
in its own pinned uv environment, groups the tools by facet, and exposes
them to agents through one verifiable `--json` contract and on-demand
skills: a command that turns a data piece into an asset, a record that
proves what made it, and a check that the asset still passes.

The CLI prints its banner in DOS Rebel from pyfiglet; a terminal too narrow for it gets the
TheDraw font ansiltr4 from [tat3r/tdfiglet](https://github.com/tat3r/tdfiglet)
at commit `0225b8881d06773b92d9db2c7881f03ff0bdece7`, which declares no
licence. `scripts/make_banner.py` regenerates both.

> Internal preview: the interface may change between betas.

## Install

```bash
uv tool install facetmedia
```

Linux and WSL only. Everything facet installs or remembers lives under one
directory, `~/.facet` (override with `FACET_HOME`): environments, models,
shared browser builds, pinned server and source checkouts, the registry snapshots,
per-invocation logs, state, and each package's own data. The user
guide is [docs/index.md](docs/index.md) — install, the facets and their
packages, the first run, and how an agent starts with `facet skill`.

## Commands

| Command | Purpose |
|---------|---------|
| `facet update` | download the registry at a pinned commit |
| `facet pull` | install a facet or a package, choosing what this machine can run |
| `facet list` | list installed and available tools |
| `facet find` | the capability for a task, at most three ranked options, offline |
| `facet describe` | show a capability's inputs, verification and licences |
| `facet skill` | print the skill for facet, one topic, or one package |
| `facet config` | store where a host application lives |
| `facet secret` | store, list, remove and rekey a tool's credentials |
| `facet auth` | guide a tool's sign-in step by step, or sign it out (`login`, `logout`) |
| `facet doctor` | check facet, the tool chain and this machine's readiness |
| `facet check` | re-verify an asset against its record |
| `facet run` | turn a piece file into verified assets with records |
| `facet example` | copy a capability's bundled example into a folder, optionally running and previewing it |
| `facet preview` | show an asset, or a folder of them in one gallery, to a person or to an agent as data |
| `facet review` | list, record, review and resolve a person's correction marks beside an asset |
| `facet license accept` | accept a model's terms before it may be used |
| `facet license list` | list models that need acceptance, with status |
| `facet registry validate` | validate a registry checkout |
| `facet clean` | remove unused environments, server and source checkouts and caches |
| `facet remove` | remove an installed tool |

Every verb with its flags, lock behaviour and exit codes is documented in
[docs/commands.md](docs/commands.md); the `--json` envelope and the asset
record are in [docs/contract.md](docs/contract.md). The packages live in
[UniverLab/facetmedia-registry](https://github.com/UniverLab/facetmedia-registry),
pinned at one commit; adding a package to it is one directory and a pull
request — see [docs/adding-a-package.md](docs/adding-a-package.md).

`facet` and `facetmedia` are the same command; `python -m facetmedia`
works too. Add `--json` before or after the command for machine-readable
output.

## License

Apache-2.0. See [LICENSE](LICENSE).
