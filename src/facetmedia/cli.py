"""Command-line interface for facet."""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys
from pathlib import Path
from typing import Final

from rich.markup import escape

from facetmedia import (
    auth,
    auth_wizard,
    check,
    check_errors,
    cli_pipe,
    config,
    contract,
    doctor,
    example,
    introspect,
    introspect_find,
    license_accept,
    licenses,
    lock,
    masked_input,
    plan,
    post,
    preview,
    progress,
    prune,
    record,
    registry_notice,
    registry_validate,
    review_cli,
    run,
    secret_wizard,
    secrets,
    theme,
    update,
    updates,
)
from facetmedia import (
    preview_quote as quote,
)
from facetmedia.cli_parser import FacetParser, Handler
from facetmedia.cli_parser import build_parser as _build_parser
from facetmedia.contract import FacetError
from facetmedia.home import Home, log_file, new_run_id, require_linux
from facetmedia.registry import load_active_registry
from facetmedia.registry_types import Package

#: The verification verdict that Señal marks: the rest of a verdict stays calm.
PASSED: Final[str] = "passed"


def _lock_params(args: argparse.Namespace) -> tuple[bool, float]:
    """``(wait, timeout_s)`` for a verb that takes the facet lock."""
    wait = getattr(args, "wait", True)
    timeout_s = getattr(args, "wait_timeout", 3600.0)
    return bool(wait), float(timeout_s)


def _handle_license_list(args: argparse.Namespace) -> int:
    rows = licenses.list_status()
    contract.emit(contract.ok({"models": rows}), args.json)
    if not args.json:
        for row in rows:
            state = "accepted" if row["accepted"] else "not accepted"
            print(f"{row['id']} {row['spdx']} {state}")
    return 0


_LICENSE_HANDLERS: dict[str, Handler] = {
    "accept": license_accept.handle,
    "list": _handle_license_list,
}


def _handle_config_set(args: argparse.Namespace) -> int:
    """Store one host application path; stdout carries only the JSON envelope."""
    data = config.set_value(Home.from_env(), load_active_registry(), args.key, args.value)
    contract.emit(contract.ok(data), True)
    return 0


def _handle_config_get(args: argparse.Namespace) -> int:
    data = config.get_value(Home.from_env(), load_active_registry(), args.key)
    contract.emit(contract.ok(data), True)
    return 0


def _handle_config_list(_args: argparse.Namespace) -> int:
    data = config.list_values(Home.from_env(), load_active_registry())
    contract.emit(contract.ok(data), True)
    return 0


_CONFIG_HANDLERS: dict[str, Handler] = {
    "set": _handle_config_set,
    "get": _handle_config_get,
    "list": _handle_config_list,
}


def _secret_package(name: str) -> Package:
    """One package by name; unknown names list what the registry has."""
    active = load_active_registry()
    package = active.package(name)
    if package is None:
        raise FacetError(
            "invalid_input",
            f"unknown package: {name}",
            details={"known": sorted(active.packages)},
        )
    return package


def _secret_value(args: argparse.Namespace, package: Package | None = None) -> str:
    """The value from the terminal's masked prompt, or from stdin — never argv.

    A value on the command line would land in the shell's history and in the
    process list, so facet never looks for one there.  At a terminal the
    prompt first names where the value comes from, in the auth wizard's style.
    """
    if sys.stdin.isatty() and sys.stdout.isatty():
        _announce_secret_origin(args, package)
    if sys.stdin.isatty():
        value = masked_input.read_masked(f"{args.package} {args.name}: ")
    else:
        value = sys.stdin.readline().rstrip("\n")
    if not value:
        raise FacetError("invalid_input", f"{args.package} {args.name}: the value is empty")
    return value


def _announce_secret_origin(args: argparse.Namespace, package: Package | None) -> None:
    """Print where the named secret comes from; silence keeps unknown names unchanged."""
    resolved = package if package is not None else load_active_registry().package(args.package)
    if resolved is None:
        return
    secret = next((entry for entry in resolved.secrets if entry.name == args.name), None)
    if secret is None:
        return
    auth_wizard.announce_secret_hints(secret)


def _handle_secret_set(args: argparse.Namespace) -> int:
    """Exclusive: prompt for one credential and store it under the facet home."""
    if args.package is None and args.name is None:
        return secret_wizard.run(args)
    if args.package is None or args.name is None:
        missing = "<package>" if args.package is None else "<name>"
        raise FacetError("invalid_input", f"the following arguments are required: {missing}")
    package = _secret_package(args.package)
    with lock.hold("exclusive", "facet secret set", *_lock_params(args)):
        data = secrets.set_value(Home.from_env(), package, args.name, _secret_value(args, package))
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        print(f"{data['package']} {data['name']} set")
    return 0


def _handle_secret_rm(args: argparse.Namespace) -> int:
    """Exclusive: remove one credential; a credential that is not stored is a no-op."""
    package = _secret_package(args.package)
    with lock.hold("exclusive", "facet secret rm", *_lock_params(args)):
        data = secrets.remove(Home.from_env(), package, args.name)
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        state = "removed" if data["removed"] is True else "was not set"
        print(f"{data['package']} {data['name']} {state}")
    return 0


def _handle_secret_list(args: argparse.Namespace) -> int:
    """A light verb: names, descriptions and set/unset — never a value."""
    package = _secret_package(args.package) if args.package else None
    home = Home.from_env()
    if package is not None:
        packages = [package]
    else:
        packages = [entry for entry in load_active_registry().packages.values() if entry.secrets]
    rows = secrets.rows(home, packages)
    states = _secret_states(home, packages)
    data: dict[str, object] = {"secrets": rows, "states": states}
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        _announce_secret_list(rows, states)
    return 0


def _secret_states(home: Home, packages: list[Package]) -> list[dict[str, object]]:
    """Each package's state and the secrets it still needs: ``{package, state, missing}``."""
    found: list[dict[str, object]] = []
    for package in packages:
        state, missing = auth.package_status(home, package)
        found.append(
            {
                "package": package.name,
                "state": state,
                "missing": _declared_names(package, set(missing)),
            }
        )
    return found


def _declared_names(package: Package, wanted: set[str]) -> list[str]:
    """The manifest's own declared names among ``wanted``, in manifest order.

    The text shown to the person comes from the declarations, never from the
    values the store read.
    """
    return [str(declared.name) for declared in package.secrets if declared.name in wanted]


def _announce_states(states: list[dict[str, object]]) -> None:
    """One line per package that is not fully set, naming what is still missing."""
    for entry in states:
        missing = entry["missing"]
        if entry["state"] == "set" or not isinstance(missing, list):
            continue
        tail = f": missing {', '.join(str(name) for name in missing)}" if missing else ""
        print(f"{entry['package']}: {entry['state']}{tail}")


def _announce_secret_list(rows: list[dict[str, object]], states: list[dict[str, object]]) -> None:
    if not rows:
        print("no secrets declared; a package declares its secrets in its manifest")
        return
    _announce_states(states)
    for row in rows:
        state = "set" if row.get("set") is True else "not set"
        required = " required" if row.get("required") is True else ""
        print(f"{row['package']} {row['name']}{required} {state}: {row['description']}")
        if isinstance(row.get("obtain"), str) and row["obtain"]:
            print(f"  obtain: {row['obtain']}")
        if isinstance(row.get("link"), str) and row["link"]:
            print(f"  link: {row['link']}")
        if isinstance(row.get("produced_by"), str) and row["produced_by"]:
            print(f"  produced by: {row['produced_by']}")


def _passphrase_value() -> str:
    """Read the vault passphrase from a hidden prompt or stdin (empty clears)."""
    if sys.stdin.isatty():
        return getpass.getpass("secrets passphrase (empty to remove): ")
    return sys.stdin.readline().rstrip("\n")


def _handle_secret_passphrase(args: argparse.Namespace) -> int:
    """Exclusive: set, change or remove the vault passphrase."""
    with lock.hold("exclusive", "facet secret passphrase", *_lock_params(args)):
        data = secrets.change_passphrase(Home.from_env(), _passphrase_value())
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        state = "set" if data.get("protected") else "removed"
        print(f"secrets passphrase {state}")
    return 0


_SECRET_HANDLERS: dict[str, Handler] = {
    "set": _handle_secret_set,
    "list": _handle_secret_list,
    "rm": _handle_secret_rm,
    "passphrase": _handle_secret_passphrase,
}


def _handle_auth(args: argparse.Namespace) -> int:
    """Exclusive: sign a package in, or remove its stored sign-in secrets."""
    first = args.package
    if first == auth.LOGOUT_VERB:
        return _handle_auth_logout(args)
    if first == auth.LOGIN_VERB:
        return _handle_auth_login(args, args.extra)
    if args.extra is not None:
        raise FacetError(
            "invalid_input",
            f"{first} takes no second argument; use login or logout",
            hint="facet auth login <package>",
            details={"arguments": [first, args.extra]},
        )
    return _handle_auth_login(args, first)


def _handle_auth_login(args: argparse.Namespace, target: str | None) -> int:
    """Exclusive: guide one package at a time until the person picks done."""
    if target is not None and (args.json or not auth._terminal()):
        return _handle_auth_verb(args, target)
    wait, timeout_s = _lock_params(args)
    if target is not None:
        return _handle_named_login(args, target, wait, timeout_s)
    while True:
        picked = auth.pick(args)
        if picked is None:
            return 0
        auth_wizard.run_packages(
            [picked],
            run_id=args.run_id,
            wait=wait,
            timeout_s=timeout_s,
            allow_open=not args.json,
        )


def _handle_named_login(args: argparse.Namespace, target: str, wait: bool, timeout_s: float) -> int:
    """Guide the named package; a fully signed-in one renews its sign-in."""
    package = auth.resolve_wizard(target)
    home = Home.from_env()
    if auth._is_outdated(package, home):
        print(f"{package.name} is outdated; run facet pull {package.name}, then try again")
        return 0
    refusal = auth.renewal_refusal(package, home)
    if refusal is not None:
        print(refusal)
        return 0
    auth_wizard.run_packages(
        [package.name],
        run_id=args.run_id,
        wait=wait,
        timeout_s=timeout_s,
        allow_open=not args.json,
    )
    return 0


def _handle_auth_verb(args: argparse.Namespace, target: str) -> int:
    """Run a package's ``auth`` verb once and store what it returns.

    The ``--json`` and off-terminal path: exactly the old ``facet auth``
    behaviour, with no prompts and no doctor check.
    """
    package = auth.resolve_wizard(target)
    home = Home.from_env()
    if auth._is_outdated(package, home):
        data = {"package": package.name, "outdated": True}
        contract.emit(contract.ok(data), args.json)
        if not args.json:
            print(f"{package.name} is outdated; run facet pull {package.name}, then try again")
        return 0
    with lock.hold("exclusive", "facet auth", *_lock_params(args)):
        data = auth.handle(target, args.run_id, allow_open=not args.json)
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        stored = data["secrets"]
        names = ", ".join(stored) if isinstance(stored, list) else ""
        print(f"{data['package']}: stored {names}")
    return 0


def _handle_auth_logout(args: argparse.Namespace) -> int:
    """Remove a package's stored sign-in secrets, on this machine only."""
    data = auth.logout(args, args.extra)
    if data is None:
        return 0
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        removed = data["removed"]
        names = ", ".join(removed) if isinstance(removed, list) else ""
        if not names:
            print(f"{data['package']}: {auth.NOTHING_STORED}")
            return 0
        print(f"{data['package']}: removed {names}")
        print("removed on this machine only; nothing was revoked on the server")
        print(f"sign back in with `facet auth login {data['package']}`")
    return 0


def _handle_update(args: argparse.Namespace) -> int:
    _configure_output(args)
    ref = args.ref or update.default_ref()
    ref_source = _ref_source(args)
    try:
        with lock.hold("exclusive", "facet update", *_lock_params(args)):
            home = Home.from_env()
            prune.drain_env_leftovers(home)
            data = update.update_registry(home, ref, ref_source=ref_source)
            registry_notice.attach_update(data, home)
    except FacetError:
        progress.announce_failure(getattr(args, "run_id", ""))
        raise
    contract.emit(contract.ok(data), args.json)
    if "catalog_blocked" in data:
        print(_blocked_line(data["catalog_blocked"]), file=sys.stderr)
    if not args.json:
        print(f"registry {data['commit']} (ref {data['ref']})")
        for package in _packages(data):
            suffix = " changed" if package["changed"] else ""
            print(f"  {package['name']} {package['version']}{suffix}")
    return 0


def _blocked_line(blocked: object) -> str:
    """The one stderr line for a catalog this facet is too old to use."""
    min_facet = blocked.get("min_facet") if isinstance(blocked, dict) else None
    return (
        f"catalog needs facet {min_facet} or newer; run `{update.UPGRADE_COMMAND}` to update facet"
    )


def _ref_source(args: argparse.Namespace) -> str:
    """Where the ref came from, so a failure can name it instead of guessing."""
    if args.ref is not None:
        return "explicit"
    if os.environ.get("FACET_REGISTRY_REF"):
        return "default:env"
    return "default:builtin"


def _packages(data: dict[str, object]) -> list[dict[str, object]]:
    packages = data.get("packages")
    if not isinstance(packages, list):
        return []
    return [package for package in packages if isinstance(package, dict)]


def _handle_pull(args: argparse.Namespace) -> int:
    _configure_output(args)
    return plan.handle_pull(args)


def _configure_output(args: argparse.Namespace) -> None:
    """Make the detailed working log verbose-only and build the pull reporter."""
    loud = bool(getattr(args, "verbose", False))
    progress.set_verbose(loud)
    args.progress = progress.Progress.for_cli(
        as_json=bool(args.json),
        verbose=loud,
        stream=sys.stderr,
    )


def _handle_run(args: argparse.Namespace) -> int:
    """The envelope carries every record; the exit code reports verification."""
    _configure_output(args)
    data, exit_code = run.execute(args, args.run_id)
    error = run.verification_error(data)
    envelope = contract.failure_with_data(data, error) if error is not None else contract.ok(data)
    contract.emit(envelope, args.json)
    if not args.json:
        _announce_run(data)
    return exit_code


def _announce_run(data: dict[str, object]) -> None:
    if data.get("dry_run") is True:
        preview = data.get("preview")
        if isinstance(preview, dict):
            post.announce(preview)
        quoted = data.get("quote")
        if isinstance(quoted, dict):
            quote.announce(quoted)
        return
    assets = data.get("assets")
    processing = False
    for entry in assets if isinstance(assets, list) else []:
        if not isinstance(entry, dict):
            continue
        verification = entry.get("verification")
        status = (
            verification.get("status", "unknown") if isinstance(verification, dict) else "unknown"
        )
        what = f"{entry.get('path')} {entry.get('name')}"
        label = status
        if status == "failed":
            reason = check_errors.failure_reason(entry)
            if reason != "verification failed":
                label = f"failed ({reason})"
        _result_line(what, label)
        props = entry.get("properties")
        if isinstance(props, dict) and props.get("state") == "processing":
            processing = True
    if data.get("sent") is False:
        if isinstance(data.get("quote"), dict):
            print("nothing spent")
        else:
            print("nothing sent")
        return
    print(f"out {data.get('out_dir')}")
    if data.get("sent") is True and not processing:
        published = post.published_summary(data)
        if published is not None:
            print(published)
    if processing:
        print("the upload is still being processed; run facet check on the receipt later")


def _result_line(what: object, status: object) -> None:
    """One verified asset: only the word ``passed`` is marked, never ``failed``."""
    if status == PASSED and theme.styled():
        theme.console().print(f"{escape(str(what))} [ok]{PASSED}[/]", soft_wrap=True)
        return
    print(f"{what} {status}")


def _handle_check(args: argparse.Namespace) -> int:
    """Content only: one asset, the lock per its manifest, re-verification."""
    home = Home.from_env()
    capability = _check_capability(args.asset)
    _capability, package = check.resolve(capability)
    mode: lock.LockMode = "exclusive" if package.requirements.exclusive else "shared"
    wait, wait_timeout = _lock_params(args)
    with lock.hold(mode, "facet check", wait, wait_timeout):
        data, code, error = check.reverify_outcome(args.asset, home, args.run_id)
    envelope = contract.failure_with_data(data, error) if error is not None else contract.ok(data)
    contract.emit(envelope, args.json)
    if not args.json:
        _announce_reverify(data)
    return code


def _check_capability(asset: str) -> str:
    """The record's capability; a capability id is a doctor target, not an asset."""
    path = Path(asset)
    bare = path
    if path.name.endswith(record.RECORD_SUFFIX):
        bare = Path(str(path)[: -len(record.RECORD_SUFFIX)])
    if path.is_file() or bare.is_file():
        return check.record_capability(asset)
    if doctor.is_known_target(asset, Home.from_env()):
        raise FacetError(
            "invalid_input",
            f"{asset} is a capability id; facet check re-verifies an asset",
            hint=f"facet doctor {asset}",
            details={"target": asset},
        )
    raise FacetError("invalid_input", f"{asset}: no such asset file")


def _announce_reverify(data: dict[str, object]) -> None:
    state = PASSED if data.get("passed") is True else "failed"
    _result_line(data.get("asset"), state)
    warnings = data.get("warnings")
    if isinstance(warnings, list):
        for warning in warnings:
            print(f"warning: {warning}")


def _handle_doctor(args: argparse.Namespace) -> int:
    """The tool's doctor: the facet section plus each package's doctor."""
    if args.quick and args.full:
        raise FacetError("invalid_input", "--quick and --full cannot be combined")
    depth = "full" if args.full else "quick"
    show = (not args.json) and progress._isatty(sys.stderr)
    data, code = doctor.execute(args.target, depth, args.run_id, *_lock_params(args), progress=show)
    registry_notice.attach_doctor(data, Home.from_env())
    ok = data.get("healthy") is True
    envelope = contract.ok(data)
    envelope["ok"] = ok
    contract.emit(envelope, args.json)
    if not args.json:
        _announce_doctor(data, depth)
    return 0 if ok else code


def _announce_doctor(data: dict[str, object], depth: str) -> None:
    state = "healthy" if data.get("healthy") is True else "unhealthy"
    capability = data.get("capability")
    prefix = f"{capability}: " if isinstance(capability, str) else ""
    suffix = ""
    if data.get("needs_pull") is True:
        suffix = ", needs pull"
    print(f"{prefix}{state}{suffix}")
    print(f"depth: {depth}")
    if depth == "quick":
        print("--full also starts each package's server and runs it once")
    facet = data.get("facet")
    if isinstance(facet, dict) and facet:
        print("facet:")
        _announce_checks(facet)
    warnings = data.get("warnings")
    for item in warnings if isinstance(warnings, list) else []:
        if isinstance(item, dict):
            print(f"warning: {item.get('name')}: {item.get('detail')} ({item.get('fix')})")
    packages = data.get("packages")
    for name, section in packages.items() if isinstance(packages, dict) else []:
        if not isinstance(section, dict):
            continue
        mark = "installed" if section.get("installed") is True else "not installed"
        if section.get("experimental") is True:
            mark += ", experimental"
        print(f"{name} ({mark}):")
        for text in section.get("warnings") or []:
            print(f"warning: {text}", file=sys.stderr)
        readiness = section.get("readiness")
        if isinstance(readiness, dict):
            _announce_checks(readiness)
        doctor_checks = section.get("doctor")
        if isinstance(doctor_checks, list):
            _announce_checks({str(entry.get("name", "doctor")): entry for entry in doctor_checks})


def _announce_checks(checks: dict[str, object]) -> None:
    """One ``✓/✗ name: detail`` line per check, with its fix when it failed."""
    for name, entry in checks.items():
        if not isinstance(entry, dict):
            continue
        mark = "✓" if entry.get("ok") is True else "✗"
        print(f"  {mark} {name}: {entry.get('detail')}")
        fix = entry.get("fix")
        if mark == "✗" and isinstance(fix, str) and fix:
            print(f"    → fix: {fix}")


def _handle_preview(args: argparse.Namespace) -> int:
    """A light verb: no lock; ``--json`` prints data, otherwise serve it."""
    data, code = preview.execute(args, args.run_id)
    contract.emit(contract.ok(data), args.json)
    return code


def _handle_rm(args: argparse.Namespace) -> int:
    """Exclusive: delete a package's environments, and with ``--models`` its models."""
    with lock.hold("exclusive", "facet remove", *_lock_params(args)):
        active = load_active_registry() if args.models else None
        home = Home.from_env()
        prune.drain_env_leftovers(home)
        data = prune.rm_package(
            home,
            args.package,
            with_models=bool(args.models),
            registry=active,
        )
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        _announce_rm(data)
    return 0


def _handle_gc(args: argparse.Namespace) -> int:
    """Exclusive: remove what nothing uses any more, or list it with ``--dry-run``."""
    with lock.hold("exclusive", "facet clean", *_lock_params(args)):
        data = prune.gc_sweep(
            Home.from_env(),
            load_active_registry(),
            dry_run=bool(args.dry_run),
        )
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        _announce_gc(data)
    return 0


def _announce_rm(data: dict[str, object]) -> None:
    removed = data.get("removed")
    paths = [path for path in removed if isinstance(path, str)] if isinstance(removed, list) else []
    kept = data.get("kept")
    kept_paths = [path for path in kept if isinstance(path, str)] if isinstance(kept, list) else []
    if not paths and not kept_paths:
        print("nothing to remove")
        return
    for path in paths:
        print(path)
    print(f"freed {data.get('freed_bytes')} bytes")
    for path in kept_paths:
        print(f"kept {path} (the package's own data; delete it by hand to discard it)")


def _announce_gc(data: dict[str, object]) -> None:
    items = data.get("items")
    for entry in items if isinstance(items, list) else []:
        if isinstance(entry, dict):
            print(f"{entry.get('path')} {entry.get('bytes')} bytes {entry.get('reason')}")
    verb = "would free" if data.get("dry_run") is True else "freed"
    print(f"{verb} {data.get('freed_bytes')} bytes")


def _handle_list(args: argparse.Namespace) -> int:
    """A light verb: the registry snapshot and the home, no lock.

    The update check this invocation may have run is the only network it
    touches, and its answer never changes this output.
    """
    active = load_active_registry()
    data = introspect.list_data(args.available, args.facet, active=active)
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        introspect.announce_list(data, args.available, args.facet)
        introspect.announce_skipped(active.skipped)
    return 0


def _handle_describe(args: argparse.Namespace) -> int:
    data = introspect.describe_data(args.capability)
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        _announce_describe(data)
    return 0


def _announce_describe(data: dict[str, object]) -> None:
    print(f"summary: {data['summary']}")
    package = data.get("package")
    if isinstance(package, dict):
        print(
            f"package: {package.get('name')} {package.get('version')} "
            f"({package.get('tool_name')}, {package.get('provider')})"
        )
    print(f"inputs: {_describe_inputs(data)}")
    tool = data.get("preview_tool")
    if isinstance(tool, dict):
        print(f"tool: {tool.get('label')} ({_tool_accepts(tool)})")
    print(f"installed: {'yes' if data.get('installed') is True else 'no'}")
    if data.get("experimental") is True:
        print("experimental: no stability guarantee; verbs and output may change between versions")


def _tool_accepts(tool: dict[str, object]) -> str:
    """The tool's accepted kinds and suffixes as one comma-separated line."""
    accepts = tool.get("accepts")
    if not isinstance(accepts, list):
        return ""
    return ", ".join(str(item) for item in accepts)


def _describe_inputs(data: dict[str, object]) -> str:
    """One ``name (type, required|default X)`` fragment per input field."""
    inputs = data.get("inputs")
    properties = inputs.get("properties") if isinstance(inputs, dict) else None
    required = inputs.get("required") if isinstance(inputs, dict) else None
    parts: list[str] = []
    for name, field_schema in properties.items() if isinstance(properties, dict) else []:
        if not isinstance(field_schema, dict):
            continue
        kind = field_schema.get("type", "?")
        if isinstance(required, list) and name in required:
            parts.append(f"{name} ({kind}, required)")
        elif "default" in field_schema:
            parts.append(f"{name} ({kind}, default {field_schema['default']})")
        else:
            parts.append(f"{name} ({kind})")
    return ", ".join(parts)


def _handle_skill(args: argparse.Namespace) -> int:
    """A light verb: print a skill plus what is true on this machine."""
    data = introspect.skill_data(
        args.target, args.reference, with_doctor=not args.no_doctor, run_id=args.run_id
    )
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        sys.stdout.write(str(data["body"]))
    return 0


_HANDLERS: dict[str, Handler] = {
    "auth": _handle_auth,
    "check": _handle_check,
    "review": review_cli.handle_review,
    "describe": _handle_describe,
    "doctor": _handle_doctor,
    "clean": _handle_gc,
    "example": example.handle,
    "find": introspect_find.handle,
    "list": _handle_list,
    "preview": _handle_preview,
    "pull": _handle_pull,
    "remove": _handle_rm,
    "run": _handle_run,
    "skill": _handle_skill,
    "update": _handle_update,
}


_EXAMPLES: dict[tuple[str, ...], tuple[str, ...]] = {
    ("update",): ("facet update", "facet update --ref v0.1.0", "facet update --json"),
    ("pull",): ("facet pull image", "facet pull --package comfy", "facet pull --plan voice"),
    ("list",): ("facet list", "facet list --available", "facet list --facet image"),
    ("find",): ('facet find "transcribe audio"', 'facet find "subtitulos" --input talk.mp3 --json'),
    ("describe",): ("facet describe ffmpeg.normalize", "facet describe kokoro.speak --json"),
    ("example",): ("facet example deck.slides", "facet example deck.slides my-talk --run"),
    ("run",): (
        "facet run deck.slides talk.toml --out out",
        "facet run ffmpeg.normalize normalize.toml",
        "facet run kokoro.speak talk.toml --json",
    ),
    ("check",): ("facet check out/asset.png", "facet check out/asset.png --json"),
    ("review",): (
        "facet review out/voice.wav",
        "facet review add out/voice.wav --text off-key --at 12.4",
        "facet review resolve out/voice.wav m1 --in out/voice-fixed.wav",
    ),
    ("preview",): (
        "facet preview out/asset.png",
        "facet preview out",
        "facet preview out --no-open",
    ),
    ("doctor",): ("facet doctor", "facet doctor ffmpeg.normalize", "facet doctor --full"),
    ("remove",): ("facet remove comfy", "facet remove comfy --models"),
    ("clean",): ("facet clean", "facet clean --dry-run"),
    ("skill",): ("facet skill", "facet skill comfy"),
    ("license",): ("facet license list", "facet license accept omnivoice"),
    ("config",): (
        "facet config list",
        "facet config set blender.path /usr/bin/blender",
        "facet config get blender.path",
    ),
    ("secret",): (
        "facet secret list",
        "facet secret set bluesky app-password",
        "facet secret rm bluesky app-password",
        "facet secret passphrase",
    ),
    ("auth",): (
        "facet auth youtube",
        "facet auth login youtube",
        "facet auth logout youtube",
        "facet auth logout --json",
    ),
    ("registry",): (
        "facet registry validate ../registry",
        "facet registry validate ../registry --json",
    ),
    ("license", "accept"): (
        "facet license accept omnivoice",
        "facet license accept omnivoice --yes",
    ),
    ("license", "list"): ("facet license list", "facet license list --json"),
    ("config", "set"): (
        "facet config set blender.path /usr/bin/blender",
        "facet config set blender.path ~/.local/bin/blender",
    ),
    ("config", "get"): ("facet config get blender.path", "facet config get blender.path --json"),
    ("config", "list"): ("facet config list", "facet config list --json"),
    ("secret", "set"): (
        "facet secret set bluesky app-password",
        "facet secret set youtube oauth-token",
    ),
    ("secret", "list"): (
        "facet secret list",
        "facet secret list bluesky",
        "facet secret list --json",
    ),
    ("secret", "rm"): (
        "facet secret rm bluesky app-password",
        "facet secret rm youtube oauth-token",
    ),
    ("secret", "passphrase"): (
        "facet secret passphrase",
        "facet secret passphrase --json",
    ),
    ("registry", "validate"): (
        "facet registry validate ../registry",
        "facet registry validate ../registry --json",
    ),
}


def build_parser() -> FacetParser:
    """The parser for this module's handlers and its examples table."""
    return _build_parser(
        handlers=_HANDLERS,
        license_handlers=_LICENSE_HANDLERS,
        config_handlers=_CONFIG_HANDLERS,
        secret_handlers=_SECRET_HANDLERS,
        registry_validate=registry_validate.handle,
        examples=_EXAMPLES,
    )


def main(argv: list[str] | None = None) -> int:
    cli_pipe.restore_sigpipe()
    run_id = new_run_id()
    as_json = "--json" in (argv if argv is not None else sys.argv)
    was_verbose = progress.verbose()
    try:
        require_linux()
        Home.from_env()
        return _run_logged(argv, run_id)
    except FacetError as exc:
        contract.emit(contract.failure(exc), as_json)
        return exc.exit_code
    except SystemExit:
        raise
    except KeyboardInterrupt:
        print("cancelled")
        return 130
    except OSError as exc:
        return cli_pipe.outer(exc, as_json)
    finally:
        progress.set_verbose(was_verbose)


def _run_logged(argv: list[str] | None, run_id: str) -> int:
    as_json = "--json" in (argv if argv is not None else sys.argv)
    path = log_file(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("facetmedia")
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setLevel(logging.DEBUG)
    previous_level = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    try:
        try:
            args = build_parser().parse_args(argv)
            args.run_id = run_id
            as_json = bool(getattr(args, "json", as_json))
            handler_fn: Handler = args.handler
            notices: list[dict[str, object]] = []
            contract.set_notices(())
            contract.clear_warnings()
            if getattr(args, "command", "") in updates.CHECK_VERBS:
                notices = updates.begin(Home.from_env())
                contract.set_notices(notices)
            code = handler_fn(args)
        except FacetError as exc:
            contract.emit(contract.failure(exc), as_json)
            return exc.exit_code
        except SystemExit:
            raise
        except Exception as exc:
            if cli_pipe.is_broken_pipe(exc):
                return cli_pipe.BROKEN_PIPE_EXIT
            logger.exception("unhandled exception")
            return cli_pipe.internal_error(as_json, path)
        else:
            cli_pipe.print_notice_quietly(notices, as_json, logger)
            return code
    finally:
        for line in contract.pending_warnings():
            print(f"warning: {line}", file=sys.stderr)
        logger.removeHandler(handler)
        handler.close()
        logger.setLevel(previous_level)
