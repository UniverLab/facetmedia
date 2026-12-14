# Open questions (AEL brownfield onboarding)

No waivers were needed: `ael check --strict --depth` is green with zero
failing `forbids`. The items below are doc/code tensions, accidental-edge
candidates, and high-risk guards to confirm.

1. Cycle `src/facetmedia` <-> `doctor` <-> `env` <-> `manifest`: `ael scan`
   reports one import cycle with 8 crossing edges. `registry.py` already
   lazy-imports `update` to dodge part of it. Is the cycle accepted
   layering, or should the next refactor break it?
2. `secret_wizard.py` lazy-imports `cli` (`cli_module._handle_secret_set`):
   the only import reaching into the CLI layer, and the reason the
   `env_runners`/`runner_sdk` CLI forbids exempt it. Should secret-set be a
   plain library call instead of reaching into `cli` internals?
3. `plan.py` lazy-imports `wizard`, and `doctor/draw.py` imports
   `facetmedia.progress`: presentation dependencies point both ways across
   `pipeline`, `cli` and `doctor`. Which direction is intended?
4. `doctor/__init__.py` imports `env` machinery (lines ~403/478/502) while
   `docs/commands.md` says doctor never downloads. Confirm no doctor path
   can trigger a download through those imports.
5. `renewals.py` (secret-lease renewal, driven by `auth` and `runner`)
   sits in `secrets`, splitting the auth-secret lifecycle across
   `publish_auth`, `secrets` and `env_runners`. Who owns renewal semantics?
6. `docs/contract.md` says the vault does not stop a same-user program
   when there is no passphrase. `env_isolation` therefore covers
   process-group separation only. Is same-user exfiltration out of scope?
7. `preview_server.py` binds 127.0.0.1 and refuses escaping paths. Which
   regression test asserts the `..`-escape refusal? If none, this guard
   wants a test before the invariant cites it.
8. `runner.py` kills the runner process group with SIGTERM, then SIGKILL
   10 s later. Tests assert the outcomes (no surviving process, exit 9)
   but seemingly not the escalation delay itself. Is that delay covered?
