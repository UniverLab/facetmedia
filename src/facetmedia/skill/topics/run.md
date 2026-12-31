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
| 6 | `lock_busy` | the lock is held and `--no-wait` was given, or the GPU is unreadable (`nvidia-smi` did not answer within ten seconds and no earlier reading is cached): the GPU is unknown, not missing, `pull` and `run` fail with `try again once nvidia-smi responds` and `find` keeps the GPU capability runnable |
| 7 | `not_installed` | the package is not installed |
| 8 | `download_failed` | a download failed or its sha256 did not match |
| 9 | `runner_failed` | the package runner crashed or broke its protocol |
| 10 | `license_needs_person` | `license accept` without a terminal |
| 11 | `confirmation_required` | a real outward or paid `run` without `--yes` and no terminal to ask; bare `facet auth` with no terminal to choose on |
