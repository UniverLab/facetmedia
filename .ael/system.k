import ael
import ael.impl
import ael.ref

# facetmedia architecture: brownfield onboarding (AEL pilot).
# Conceptual components mirror docs/contract.md and docs/commands.md, not
# directory accidents. Every forbids below names a boundary stated in docs
# or in a module docstring; observed one-way imports alone never justify one.

ael.Component("cli") {
    title = "CLI interaction layer"
    statement = "Parses argv, dispatches every facet verb, and renders human and --json output."
    forbids = [
        ael.Forbid(ref.component("secret_store")) {
            reason = "Credentials live in one encrypted vault (docs/contract.md); every layer reaches secrets through facetmedia.secrets, never the vault file directly."
        }
    ]
}

ael.Component("contract") {
    title = "--json envelope contract"
    statement = "Builds the machine-readable envelope (ok/fail/emit) and maps error codes to exit codes."
    forbids = [
        ael.Forbid(ref.component("secret_store")) {
            reason = "Credentials live in one encrypted vault (docs/contract.md); every layer reaches secrets through facetmedia.secrets, never the vault file directly."
        }
    ]
    preserves = [ref.invariant("json_envelope")]
}

ael.Component("registry") {
    title = "Registry and install state"
    statement = "Loads and validates the registry snapshot and remembers installs, locks, skills, licences and shared lib modules."
    forbids = [
        ael.Forbid(ref.component("secret_store")) {
            reason = "Credentials live in one encrypted vault (docs/contract.md); every layer reaches secrets through facetmedia.secrets, never the vault file directly."
        }
    ]
}

ael.Component("env_runners") {
    title = "Environments and runner transport"
    statement = "Builds package environments and calls package runners through the file protocol in a separate interpreter and process group."
    forbids = [
        ael.Forbid(ref.component("cli")) {
            reason = "Runners are lib-callable through the file protocol and never import the CLI layer (runner.py docstring); only secret_wizard.py lazy-imports cli for the secret-set handoff."
        }
        ael.Forbid(ref.component("secret_store")) {
            reason = "Credentials live in one encrypted vault (docs/contract.md); runner code receives secrets as FACET_SECRET_* env vars and reads them through facetmedia.secrets, never the vault file directly."
        }
    ]
    preserves = [ref.invariant("env_isolation")]
}

ael.Component("runner_sdk") {
    title = "Package-side runner SDK"
    statement = "Stdlib-only SDK copied into every package environment; the only channel a package runner speaks (request file in, result file out)."
    forbids = [
        ael.Forbid(ref.component("cli")) {
            reason = "The SDK is stdlib-only by contract (runner_sdk.py docstring) and speaks only the file protocol; package code never imports the CLI layer."
        }
        ael.Forbid(ref.component("secret_store")) {
            reason = "Package runners read their own secrets through secret() (docs/adding-a-package.md), never the vault file directly."
        }
    ]
    preserves = [ref.invariant("env_isolation")]
}

ael.Component("publish_auth") {
    title = "Publishing and auth flows"
    statement = "Posts outward assets and guides per-package sign-in, storing produced secrets through the secrets module."
    forbids = [
        ael.Forbid(ref.component("secret_store")) {
            reason = "Auth stores produced secrets via facetmedia.secrets (auth.py uses has_auth_verb/set_value/vault_file); it never touches the vault file directly."
        }
    ]
    preserves = [ref.invariant("publish_auth_flow")]
}

ael.Component("doctor") {
    title = "Doctor and probes"
    statement = "Checks facet, the tool chain and machine readiness; never downloads and never repairs."
    forbids = [
        ael.Forbid(ref.component("secret_store")) {
            reason = "Credentials live in one encrypted vault (docs/contract.md); every layer reaches secrets through facetmedia.secrets, never the vault file directly."
        }
    ]
}

ael.Component("secrets") {
    title = "Secret lifecycle"
    statement = "Owns secret storage, masking, renewal leases and the secret wizards; the only component that reads the vault file."
    preserves = [ref.invariant("secret_storage")]
}

ael.Component("secret_store") {
    title = "Encrypted vault file"
    statement = "Owner-only encrypted vault (vault.enc) holding every stored secret value."
    preserves = [ref.invariant("secret_storage")]
}

ael.Component("pipeline") {
    title = "Run and pull pipeline"
    statement = "Turns pieces into verified assets with records (plan, place, run, check, preview, prune) and resolves host-app config and home state."
    forbids = [
        ael.Forbid(ref.component("secret_store")) {
            reason = "Credentials live in one encrypted vault (docs/contract.md); the pipeline reads secrets through facetmedia.secrets (run.py, renewals paths), never the vault file directly."
        }
    ]
}

ael.Invariant("json_envelope") {
    category = "consistency"
    title = "Stable --json envelope and exit codes"
    statement = "Every facet command prints one JSON document with ok/data (or error code, message, hint, details) plus contract and facet keys, and every error code maps to its documented exit code."
    description = "Guarded by tests/test_contract.py: test_ok_shape and test_failure_shape_with_hint_and_details assert the envelope keys; test_exit_codes_table_is_exhaustive and test_every_code_maps_to_its_exit_code assert the EXIT_CODES mapping."
    scope = [ref.component("contract")]
}

ael.Invariant("secret_storage") {
    category = "security"
    title = "Secrets stay sealed"
    statement = "Stored secret values live only in the owner-only encrypted vault and never appear in any output: not in data, error messages, hints, records, previews or logs; only name, description and set-state travel."
    description = "Guarded by tests/test_secrets.py: test_the_vault_is_owner_only_and_outside_every_environment asserts location and mode, test_env_for_exports_only_the_owners_declared_set_secrets asserts per-package env scoping, test_mask_replaces_every_occurrence asserts masking; and tests/test_secret_gate.py: test_run_still_refuses_missing_required_secret asserts the missing-secret refusal."
    scope = [ref.component("secrets"), ref.component("secret_store")]
}

ael.Invariant("publish_auth_flow") {
    category = "safety"
    title = "Publish and auth keep their kinds"
    statement = "Only outward post capabilities publish, and auth guides each package through its own declared auth verb, storing produced secrets without ever writing secret values to output."
    description = "Guarded by tests/test_publish.py: test_an_outward_post_capability_is_accepted and test_an_outward_capability_of_another_kind_is_refused assert kind gating; and tests/test_auth_wizard.py: test_login_with_a_package_runs_the_per_package_flow and test_eof_leaves_with_nothing_changed assert the per-package login flow."
    scope = [ref.component("publish_auth")]
}

ael.Invariant("env_isolation") {
    category = "security"
    title = "Runners stay isolated"
    statement = "Package runners execute in their own interpreter and process group via the file protocol; killing or timing out facet kills the group, and runner exit codes map to runner_failed or invalid_input without leaking runner internals."
    description = "Guarded by tests/test_run.py: test_killing_facet_mid_run_leaves_no_runner_process and test_runner_timeout_kills_the_group_and_exits_9 assert process-group cleanup; and tests/test_runner_expected_errors.py: test_value_error_bad_crs_exits_2_without_traceback and test_unset_secret_names_the_fix_command assert exit-code mapping."
    scope = [ref.component("env_runners"), ref.component("runner_sdk")]
}

impl.Bind(ref.component("cli")) {
    owns = [
        impl.glob("src/facetmedia/cli.py")
        impl.glob("src/facetmedia/cli_parser.py")
        impl.glob("src/facetmedia/review*.py")
        impl.glob("src/facetmedia/entry.py")
        impl.glob("src/facetmedia/theme.py")
        impl.glob("src/facetmedia/banner.py")
        impl.glob("src/facetmedia/wizard.py")
        impl.glob("scripts/make_banner.py")
    ]
}

impl.Bind(ref.component("contract")) {
    owns = [
        impl.glob("src/facetmedia/contract.py")
        impl.glob("src/facetmedia/__init__.py")
        impl.glob("src/facetmedia/__main__.py")
    ]
    code = [impl.symbol("ok", file = "src/facetmedia/contract.py")]
}

impl.Bind(ref.component("registry")) {
    owns = [
        impl.glob("src/facetmedia/registry*.py")
        impl.glob("src/facetmedia/installed.py")
        impl.glob("src/facetmedia/lock.py")
        impl.glob("src/facetmedia/manifest/**")
        impl.glob("src/facetmedia/update.py")
        impl.glob("src/facetmedia/updates.py")
        impl.glob("src/facetmedia/skill.py")
        impl.glob("src/facetmedia/shared.py")
        impl.glob("src/facetmedia/licenses.py")
        impl.glob("src/facetmedia/license_accept.py")
    ]
}

impl.Bind(ref.component("env_runners")) {
    owns = [
        impl.glob("src/facetmedia/env/**")
        impl.glob("src/facetmedia/runner.py")
        impl.glob("src/facetmedia/runner_open.py")
        impl.glob("src/facetmedia/runner_result.py")
        impl.glob("src/facetmedia/runner_tool.py")
        impl.glob("src/facetmedia/host_freecad_run.py")
    ]
}

impl.Bind(ref.component("runner_sdk")) {
    owns = [impl.glob("src/facetmedia/runner_sdk.py")]
    code = [impl.symbol("secret", file = "src/facetmedia/runner_sdk.py")]
}

impl.Bind(ref.component("publish_auth")) {
    owns = [
        impl.glob("src/facetmedia/post.py")
        impl.glob("src/facetmedia/auth.py")
        impl.glob("src/facetmedia/auth_wizard.py")
    ]
}

impl.Bind(ref.component("doctor")) {
    owns = [
        impl.glob("src/facetmedia/doctor/**")
        impl.glob("src/facetmedia/probes.py")
    ]
}

impl.Bind(ref.component("secrets")) {
    owns = [
        impl.glob("src/facetmedia/secrets.py")
        impl.glob("src/facetmedia/secret_wizard.py")
        impl.glob("src/facetmedia/masked_input.py")
        impl.glob("src/facetmedia/renewals.py")
    ]
    code = [impl.symbol("set_value", file = "src/facetmedia/secrets.py")]
}

impl.Bind(ref.component("secret_store")) {
    owns = [impl.glob("src/facetmedia/vault.py")]
    code = [impl.symbol("try_load", file = "src/facetmedia/vault.py")]
}

impl.Bind(ref.component("pipeline")) {
    owns = [
        impl.glob("src/facetmedia/run.py")
        impl.glob("src/facetmedia/check.py")
        impl.glob("src/facetmedia/record.py")
        impl.glob("src/facetmedia/plan.py")
        impl.glob("src/facetmedia/placement.py")
        impl.glob("src/facetmedia/prune.py")
        impl.glob("src/facetmedia/pull_summary.py")
        impl.glob("src/facetmedia/preview*.py")
        impl.glob("src/facetmedia/example.py")
        impl.glob("src/facetmedia/introspect.py")
        impl.glob("src/facetmedia/schema.py")
        impl.glob("src/facetmedia/config.py")
        impl.glob("src/facetmedia/home.py")
        impl.glob("src/facetmedia/progress.py")
    ]
}

impl.Bind(ref.invariant("json_envelope")) {
    verified_by = [impl.file("tests/test_contract.py")]
}

impl.Bind(ref.invariant("secret_storage")) {
    verified_by = [
        impl.file("tests/test_secrets.py")
        impl.file("tests/test_secret_gate.py")
    ]
}

impl.Bind(ref.invariant("publish_auth_flow")) {
    verified_by = [
        impl.file("tests/test_publish.py")
        impl.file("tests/test_auth_wizard.py")
    ]
}

impl.Bind(ref.invariant("env_isolation")) {
    verified_by = [
        impl.file("tests/test_run.py")
        impl.file("tests/test_runner_expected_errors.py")
    ]
}
