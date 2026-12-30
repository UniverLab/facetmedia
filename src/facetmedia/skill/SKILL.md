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
facet find "<task>"                    # the capability for a task, at most three ranked options
facet list --available                 # packages and capabilities, by facet, with weights
facet describe <capability> --json     # inputs, example piece, licences, download size
facet doctor <capability>              # can this machine run it
facet license accept <model> --yes     # when the doctor asks for it
facet run <capability> <piece> --json  # make the asset; the record judges it
facet preview <asset> --json           # read a failed asset before fixing it
facet check <asset>                    # re-judge one asset after a fix
```

## Find

When the right capability is not already known, run `facet find "<task>"`
first. It answers offline with at most three ranked options for the task, in
English or Spanish.

## Publish rules

A capability of kind `post` is **outward**: it sends the piece to the lab's
brand account instead of writing a file. Nothing goes out without the person.

- **Dry run first.** `facet run <capability> <piece> --dry-run` sends
  nothing; a paid capability quotes its price instead. Show the person the
  preview or quote first.
- **`--yes` only with the person's OK.** Without it, a real run at a
  terminal asks; with `--json` or no terminal it fails with
  `confirmation_required` (exit 11). Never imply it from another flag.

## Licences

`facet license accept <model> --yes` accepts one model. A model with
`requires_acceptance` needs it before use; `facet describe <capability>
--json` shows each model's `requires_acceptance` with its `commercial_use`
and `commercial_cap`. Without a terminal, `license accept` fails with
`license_needs_person` (exit 10): accept in the person's own terminal.

## Topics

`facet skill <topic>` prints one section in full: discover, run, publish,
fix, corrections, share, how-to, judgment.
