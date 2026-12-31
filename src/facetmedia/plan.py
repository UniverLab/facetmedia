"""``facet pull``'s plan: which packages this machine can run, and why.

A pull names facets (``facet pull image``) or packages, optionally with
``--package``.  Every package of the request is decided one by one from its
manifest and the machine: platform, GPU, VRAM, RAM and host application first,
then the tier of its ``tier_group``.  Nothing is downloaded until the plan is
confirmed, refused for disk, or printed with ``--plan``.  A request that
resolves to one package named on its own (not a facet, and without
``--plan``, ``--tier`` or ``--cpu``) keeps the one-package pull as it was.
"""

from __future__ import annotations

import shutil
import sys
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

import questionary
from rich.markup import escape
from rich.table import Table

from facetmedia import config, env, lock, locked, probes, prune, secrets, theme
from facetmedia.contract import FacetError, emit, ok
from facetmedia.home import Home
from facetmedia.introspect import announce_skipped
from facetmedia.probes_experimental import plan_notices
from facetmedia.progress import Progress, announce_failure, one_line
from facetmedia.pull_summary import PullSummary
from facetmedia.registry import load_active_registry, recorded_snapshot, snapshot_line
from facetmedia.registry_types import FACETS, GPU_VENDORS, Package, Registry

if TYPE_CHECKING:
    import argparse

GB: Final[int] = 1024**3
MIB_PER_GB: Final[float] = 1024.0
FITS: Final[str] = "fits this machine"
ALREADY: Final[str] = "already installed"


@dataclass(frozen=True)
class Machine:
    """What the planner measured once: CPU-only, GPU MiB and total RAM."""

    cpu: bool
    gpu_mib: int | None
    ram_gb: float | None
    gpus: tuple[probes.Gpu, ...] = ()


@dataclass(frozen=True)
class PlanEntry:
    """One package's decision: include or skip, with a one-line reason."""

    package: Package
    install: bool
    reason: str
    noop: bool = False
    model_download_bytes: int = 0
    forced: bool = False
    locked_flows: tuple[dict[str, Any], ...] = ()
    commercial_caps: tuple[dict[str, str], ...] = ()
    launch: str = ""

    @property
    def name(self) -> str:
        return self.package.name

    @property
    def version(self) -> str:
        return self.package.version

    @property
    def disk_gb(self) -> float:
        return self.package.requirements.disk_gb

    @property
    def experimental(self) -> bool:
        return self.package.experimental

    def as_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "name": self.name,
            "version": self.version,
            "disk_gb": self.disk_gb,
            "model_download_bytes": self.model_download_bytes,
            "install": self.install,
            "forced": self.forced,
            "reason": self.reason,
            "locked_flows": [
                {**flow, "models": [dict(model) for model in flow["models"]]}
                for flow in self.locked_flows
            ],
            "commercial_caps": [dict(cap) for cap in self.commercial_caps],
        }
        if self.experimental:
            data["experimental"] = True
        return data


def _skipped_error(registry: Registry, name: str) -> FacetError:
    skipped = next(package for package in registry.skipped if package.name == name)
    return FacetError(
        "machine_cannot",
        f"package {name} needs facet {skipped.requires_facet}",
        hint="run uv tool upgrade facetmedia",
        details={"package": name, "requires_facet": skipped.requires_facet},
    )


def resolve(registry: Registry, names: list[str], packages: list[str]) -> list[Package]:
    """The packages a pull names: facets or packages, ``--package`` explicit."""
    if names and packages:
        raise FacetError(
            "invalid_input",
            "name facets or packages, or use --package, never both",
            hint="drop --package or drop the positional names",
        )
    if not names and not packages:
        facets = ", ".join(FACETS)
        raise FacetError(
            "invalid_input",
            "name a facet or a package to pull: "
            "facet pull <facet> or facet pull --package <name> "
            f"(facets: {facets})",
            details=_known(registry),
        )
    selected: list[Package] = []
    for name in names:
        selected.extend(_from_name(registry, name))
    for name in packages:
        package = registry.package(name)
        if package is None:
            if any(skipped.name == name for skipped in registry.skipped):
                raise _skipped_error(registry, name)
            raise FacetError(
                "invalid_input",
                f"unknown package: {name}",
                hint=_unknown_hint(registry),
                details=_known(registry),
            )
        selected.append(package)
    return _unique(selected)


def _known(registry: Registry) -> dict[str, object]:
    """Every facet and every package in the registry snapshot."""
    return {"facets": list(FACETS), "packages": sorted(registry.packages)}


def _unknown_hint(registry: Registry) -> str:
    """The valid names, one line each, for the text error of a typo."""
    facets = ", ".join(sorted(FACETS))
    packages = ", ".join(sorted(registry.packages))
    return f"facets: {facets}\npackages: {packages}"


def _from_name(registry: Registry, name: str) -> list[Package]:
    """A facet's packages when ``name`` is a facet (even if a package shares it)."""
    if name in FACETS:
        return [package for package in registry.packages.values() if package.facet == name]
    package = registry.package(name)
    if package is None:
        if any(skipped.name == name for skipped in registry.skipped):
            raise _skipped_error(registry, name)
        raise FacetError(
            "invalid_input",
            f"unknown facet or package: {name}",
            hint=_unknown_hint(registry),
            details=_known(registry),
        )
    return [package]


def _unique(packages: list[Package]) -> list[Package]:
    seen: set[str] = set()
    found: list[Package] = []
    for package in packages:
        if package.name in seen:
            continue
        seen.add(package.name)
        found.append(package)
    return found


def needs_gpu(packages: list[Package]) -> bool:
    """True when some package needs a GPU, so the GPU probe must run."""
    return any(p.requirements.gpu for p in packages)


def build_plan(packages: list[Package], home: Home, cpu: bool, tier: str | None) -> list[PlanEntry]:
    """Decide every package, then settle each ``tier_group`` to one member."""
    probe = needs_gpu(packages)
    machine = Machine(
        cpu=cpu,
        gpu_mib=probes.gpu_total_mib() if probe else None,
        ram_gb=probes.mem_total_gb(),
        gpus=tuple(probes.gpus()) if probe else (),
    )
    entries = [decide(package, home, machine) for package in packages]
    return apply_tiers(entries, tier or "")


def decide(package: Package, home: Home, machine: Machine) -> PlanEntry:
    """One package against the machine: skip reason first, then installed state."""
    flows = locked.locked_flows(package)
    noun = "flow" if len(flows) == 1 else "flows"
    reason = FITS if not flows else f"{FITS}, {len(flows)} {noun} locked"
    entry = PlanEntry(
        package,
        install=True,
        reason=reason,
        model_download_bytes=_missing_model_bytes(package, home),
        locked_flows=tuple(flows),
        commercial_caps=tuple(
            locked.commercial_caps(package.models, locked.accepted_map(package.models))
        ),
        launch=env.server_amd.launch_note(package),
    )
    reason = requirement_reason(package, machine, home)
    if reason:
        return replace(entry, install=False, reason=reason)
    if env.is_installed(package, home) and not env.package_stale(package, home):
        return replace(entry, reason=ALREADY, noop=True)
    return entry


def _missing_model_bytes(package: Package, home: Home) -> int:
    """The declared ``bytes`` of the models not yet present; never fetched to size.

    A backend-owned model is always present, so its declared bytes never
    count; a model whose licence is not accepted stays locked, so neither do
    its — the pull reports it instead of downloading it.
    """
    skipped = locked.unaccepted_ids(package.models)
    return sum(
        model.bytes
        for model in package.models
        if model.id not in skipped and not env.model_present(model, home, False)
    )


def requirement_reason(package: Package, machine: Machine, home: Home) -> str:
    """The first rule that skips ``package``, or an empty string when it fits."""
    requirements = package.requirements
    if sys.platform not in requirements.platforms:
        return f"does not support this platform ({sys.platform})"
    if machine.cpu and requirements.gpu:
        return "needs a GPU and --cpu was given"
    gpu_mib = machine.gpu_mib
    if requirements.gpu:
        refusal, gpu_mib = _gpu_fit(package, machine)
        if refusal:
            return refusal
    have_vram = (gpu_mib or 0) / MIB_PER_GB
    if not probes.vram_fits(gpu_mib, requirements.vram_gb):
        return f"needs {requirements.vram_gb:g} GB VRAM, this machine has {have_vram:.2f} GB"
    if machine.ram_gb is not None and requirements.ram_gb > machine.ram_gb:
        return f"needs {requirements.ram_gb:g} GB RAM, this machine has {machine.ram_gb:.2f} GB"
    return _host_app_problem(package, home)


def _no_gpu_refusal() -> str:
    """Why a GPU package has no card: nvidia-smi may not have answered yet, or there is none."""
    probes.gpus()  # a normal probe call; cheap while the cool-down runs
    if probes.nvidia_unanswered():
        return probes.nvidia_no_answer_msg()
    return "needs an NVIDIA GPU"


def _gpu_fit(package: Package, machine: Machine) -> tuple[str, int | None]:
    """``(refusal, total MiB of the GPU this package uses)`` for a GPU package.

    With the cards known, the package uses the largest card among the vendors
    it supports; with none of them present, the refusal names the vendor rule.
    Without the card list the legacy NVIDIA reading decides alone.
    """
    if not machine.gpus:
        if machine.gpu_mib is None:
            return _no_gpu_refusal(), None
        return "", machine.gpu_mib
    vendors = package.requirements.gpu_vendors
    card = probes.pick(machine.gpus, vendors)
    if card is not None:
        return env.server_amd.missing_build(package, card.vendor) or "", card.total_mib
    if probes.NVIDIA in vendors and probes.nvidia_unknown():
        return probes.nvidia_no_answer_msg(), None
    machine_card = probes.pick(machine.gpus, GPU_VENDORS)
    refusal = probes.vendor_refusal(
        package.name, vendors, None if machine_card is None else machine_card.vendor
    )
    return refusal or "", None


def _host_app_problem(package: Package, home: Home) -> str:
    """The exact ``facet config set`` fix when the declared app is unusable."""
    app = package.host_app
    if app is None:
        return ""
    problem = config.host_app_problem(app, home)
    return "" if problem is None else problem.fix


def apply_tiers(entries: list[PlanEntry], tier: str) -> list[PlanEntry]:
    """Exactly one member of each ``tier_group`` is included; the rest get a reason."""
    groups: dict[str, list[PlanEntry]] = {}
    for entry in entries:
        group = entry.package.tier_group
        if group:
            groups.setdefault(group, []).append(entry)
    by_name = {entry.name: entry for entry in entries}
    for members in groups.values():
        _settle_group(members, tier, by_name)
    return [by_name[entry.name] for entry in entries]


def _settle_group(members: list[PlanEntry], tier: str, by_name: dict[str, PlanEntry]) -> None:
    winner, forced, unmatched = _pick(members, tier)
    for member in members:
        if member.name == winner.name:
            by_name[member.name] = _winner_entry(member, tier, forced, unmatched)
        else:
            by_name[member.name] = replace(
                member, install=False, noop=False, reason=f"tier: chose {winner.name}"
            )


def _pick(members: list[PlanEntry], tier: str) -> tuple[PlanEntry, bool, bool]:
    """The group's member, whether ``--tier`` forced it, whether that tier is absent."""
    if tier:
        matching = [member for member in members if member.package.tier == tier]
        if matching:
            return matching[0], True, False
        return _automatic(members), False, True
    return _automatic(members), False, False


def _automatic(members: list[PlanEntry]) -> PlanEntry:
    """Highest-VRAM fitting member, else the lowest-VRAM member still skipped."""
    fitting = [member for member in members if member.install]
    if fitting:
        return max(fitting, key=lambda member: member.package.requirements.vram_gb)
    return min(members, key=lambda member: member.package.requirements.vram_gb)


def _winner_entry(entry: PlanEntry, tier: str, forced: bool, unmatched: bool) -> PlanEntry:
    if forced and not entry.install:
        return replace(
            entry,
            install=True,
            noop=False,
            forced=True,
            reason=f"warning: --tier {tier} forced it: {entry.reason}",
        )
    if not unmatched:
        return entry
    if entry.install:
        return replace(entry, reason=f"no {tier} tier; chose {entry.name}")
    return replace(entry, reason=f"{entry.reason}; no {tier} tier; chose {entry.name}")


def disk_refusal(entries: list[PlanEntry], home: Home) -> FacetError | None:
    """``machine_cannot`` when the installs need more disk than is free."""
    to_install = [entry for entry in entries if entry.install and not entry.noop]
    needed = sum(entry.disk_gb for entry in to_install)
    free = shutil.disk_usage(home.root).free / GB
    if needed <= free:
        return None
    return FacetError(
        "machine_cannot",
        f"not enough disk at {home.root}: need {needed:.2f} GB, {free:.2f} GB free",
        hint="facet clean",
        details={
            "reason": "disk",
            "needed_gb": round(needed, 3),
            "free_gb": round(free, 3),
            "packages": [{"name": entry.name, "disk_gb": entry.disk_gb} for entry in to_install],
        },
    )


def handle_pull(args: argparse.Namespace) -> int:
    """``facet pull``: one package as today, or a planned facet."""
    registry = load_active_registry()
    home = Home.from_env()
    if not bool(getattr(args, "json", False)):
        announce_skipped(registry.skipped)
    names = list(getattr(args, "names", ()) or ())
    packages = list(getattr(args, "package", ()) or ())
    if not names and not packages:
        from facetmedia import wizard  # noqa: PLC0415

        if wizard.offered(args):
            chosen = wizard.choose(registry, home, args)
            if chosen is None:
                return 0
            names = chosen
            selected = resolve(registry, names, packages)
            reporter = _reporter(args)
            wait = bool(getattr(args, "wait", True))
            timeout_s = float(getattr(args, "wait_timeout", 3600.0))
            with lock.hold("exclusive", "facet pull", wait, timeout_s):
                prune.drain_env_leftovers(home)
                return _planned_pull(args, home, selected, reporter, confirmed=True)
    selected = resolve(registry, names, packages)
    legacy = legacy_package(args, selected, names)
    reporter = _reporter(args)
    wait = bool(getattr(args, "wait", True))
    timeout_s = float(getattr(args, "wait_timeout", 3600.0))
    with lock.hold("exclusive", "facet pull", wait, timeout_s):
        prune.drain_env_leftovers(home)
        if legacy is not None:
            return _legacy_pull(args, home, legacy, reporter)
        return _planned_pull(args, home, selected, reporter)


def _reporter(args: argparse.Namespace) -> Progress | None:
    """The progress line the CLI configured, or ``None`` for a direct call."""
    reporter = getattr(args, "progress", None)
    return reporter if isinstance(reporter, Progress) else None


def legacy_package(
    args: argparse.Namespace, selected: list[Package], names: list[str]
) -> Package | None:
    """The single-package pull that keeps today's behaviour and data keys.

    One package chosen by name, positionally or with ``--package``, installs
    as it always has: no plan, no question, no new data keys beyond the
    ``registry`` snapshot every pull now reports. A facet name
    keeps the plan even when the facet holds one package, and ``--plan``,
    ``--tier`` or ``--cpu`` ask the plan for an answer. ``--yes`` changes
    nothing for a single package, so it stays on this path.
    """
    if len(selected) != 1:
        return None
    if any(name in FACETS for name in names):
        return None
    if any(bool(getattr(args, flag, False)) for flag in ("plan", "tier", "cpu")):
        return None
    return selected[0]


def _legacy_pull(
    args: argparse.Namespace, home: Home, package: Package, reporter: Progress | None = None
) -> int:
    """One named package: its block collapses into one line, as every pull's does."""
    snap = _snapshot_for(args)
    summary = PullSummary(reporter)
    summary.plan([PlanEntry(package=package, install=True, reason=FITS)])
    began = time.monotonic()
    summary.begin(package.name, package.version)
    try:
        report = env.pull(
            package,
            home,
            verify_models=args.verify_models,
            run_id=getattr(args, "run_id", ""),
            progress=reporter,
        )
    except FacetError as error:
        summary.failed(package.name, package.version, time.monotonic() - began, one_line(error))
        announce_failure(getattr(args, "run_id", ""))
        raise
    elapsed = time.monotonic() - began
    if package.experimental:
        report["experimental"] = True
    emit(ok(_with_registry(report, snap)), args.json)
    if args.json:
        return 0
    if report["already_installed"] is True:
        summary.noop(package.name, package.version)
    else:
        summary.collapse(package.name, package.version, _bytes(report), elapsed)
    if not summary.enabled:
        _announce_pull(report, bool(package.models))
    _announce_flows(report)
    _announce_signin(package, home)
    return 0


def _announce_signin(package: Package, home: Home) -> None:
    """Print the sign-in hint when at least one required secret is not stored."""
    if secrets.missing_required(home, package):
        print(f"sign in with facet auth login {package.name}")


def _announce_pull(report: dict[str, object], has_models: bool) -> None:
    """The result line for a pull that draws no summary (``--verbose``, a direct call)."""
    name = f"{report['package']} {report['version']}"
    if report["already_installed"] is True:
        print(f"{name} already installed at {report['env']}")
    elif not has_models:
        print(f"{name} installed at {report['env']} (no model downloads in {report['seconds']} s)")
    else:
        print(
            f"{name} installed at {report['env']} "
            f"({report['downloaded_bytes']} bytes downloaded in {report['seconds']} s)"
        )
    if report.get("experimental") is True:
        print(f"{name} is experimental: no stability guarantee; verbs and output may change")


def _announce_flows(report: dict[str, object]) -> None:
    """The locked flows of one pull report, each with its unlock command."""
    flows = report.get("locked_flows")
    if not isinstance(flows, list):
        return
    for line in locked.human_lines(flows):
        print(line)


def _planned_pull(
    args: argparse.Namespace,
    home: Home,
    selected: list[Package],
    reporter: Progress | None = None,
    confirmed: bool = False,
) -> int:
    snap = _snapshot_for(args)
    entries = build_plan(
        selected,
        home,
        cpu=bool(getattr(args, "cpu", False)),
        tier=getattr(args, "tier", None),
    )
    plan_data = [entry.as_dict() for entry in entries]
    if bool(getattr(args, "plan", False)):
        notices = plan_notices(selected)
        if not args.json:
            _print_plan(entries)
            for notice in notices:
                print(notice, file=sys.stderr)
        data: dict[str, object] = {"plan": plan_data}
        if notices:
            data["warnings"] = notices
        emit(ok(_with_registry(data, snap)), args.json)
        return 0
    if not any(entry.install for entry in entries):
        raise _nothing_fits(args, entries, plan_data)
    refusal = disk_refusal(entries, home)
    if refusal is not None:
        raise refusal
    if not confirmed and not _confirmed(args, entries, plan_data):
        return 0
    return _install_all(args, home, entries, reporter, snap)


def _snapshot_for(args: argparse.Namespace) -> dict[str, str] | None:
    """The snapshot the plan reads; its one line is printed unless ``--json``."""
    snap = recorded_snapshot()
    if snap is not None and not args.json:
        print(snapshot_line(snap, datetime.now(UTC).date()))
    return snap


def _with_registry(data: dict[str, object], snap: dict[str, str] | None) -> dict[str, object]:
    """The result data with the ``registry`` snapshot key, when one is recorded."""
    return {**data, "registry": snap} if snap is not None else data


def _confirmed(
    args: argparse.Namespace, entries: list[PlanEntry], plan_data: list[dict[str, object]]
) -> bool:
    """Ask at a TTY; refuse with ``confirmation_required`` off a TTY or with --json."""
    to_install = [entry for entry in entries if entry.install and not entry.noop]
    if len(to_install) <= 1 or bool(getattr(args, "yes", False)):
        return True
    if args.json or not sys.stdin.isatty():
        raise FacetError(
            "confirmation_required",
            f"{len(to_install)} packages would be installed",
            hint="add --yes",
            details={"plan": plan_data},
        )
    _print_plan(entries)
    if theme.styled():
        agreed = questionary.confirm(
            confirm_prompt(len(to_install)),
            default=False,
        ).unsafe_ask()
    else:
        try:
            answer = input(f"install {len(to_install)} packages? [y/N] ")
        except EOFError:
            answer = ""
        agreed = answer.strip().lower() == "y"
    if not agreed:
        print("nothing installed")
        return False
    return True


def confirm_prompt(count: int) -> str:
    """The multi-package confirmation question, defaulting to no."""
    return f"install {count} packages? [default: no]"


def _print_plan(entries: list[PlanEntry]) -> None:
    if theme.styled():
        theme.console().print(_plan_table(entries))
        for entry in entries:
            if entry.launch:
                theme.console().print(entry.launch)
        _print_locked(entries)
        return
    for entry in entries:
        state = _state_text(entry)
        experimental = "  experimental" if entry.experimental else ""
        print(
            f"{entry.name} {entry.version}  disk {entry.disk_gb:.1f} GB  "
            f"models {_models_text(entry.model_download_bytes)}  "
            f"{state}: {entry.reason}{experimental}"
        )
    for entry in entries:
        if entry.launch:
            print(entry.launch)
    _print_locked(entries)


def _print_locked(entries: list[PlanEntry]) -> None:
    """One line per capped model, then one per locked flow of an installing entry."""
    for entry in entries:
        for line in locked.cap_lines(entry.commercial_caps):
            print(line)
    for entry in entries:
        if not entry.install:
            continue
        for line in locked.human_lines(entry.locked_flows):
            print(line)


def _plan_table(entries: list[PlanEntry]) -> Table:
    """The plan as a rich table: package, version, disk, models, decision."""
    table = Table(title="Plan")
    table.add_column("package")
    table.add_column("version")
    table.add_column("disk")
    table.add_column("models")
    table.add_column("decision")
    for entry in entries:
        name = f"[accent]{escape(entry.name)}[/]"
        if entry.experimental:
            name += " [muted](experimental)[/]"
        table.add_row(
            name,
            f"[muted]{escape(entry.version)}[/]",
            f"[muted]{entry.disk_gb:.1f} GB[/]",
            f"[muted]{_models_text(entry.model_download_bytes)}[/]",
            _decision_text(entry),
        )
    return table


def _decision_text(entry: PlanEntry) -> str:
    """The row's decision, its reason muted; a forced tier carries a ``! ``."""
    reason = f"[muted]{escape(entry.reason)}[/]"
    if entry.forced:
        return f"[warn]! install (forced)[/]: {reason}"
    return f"{'install' if entry.install else 'skip'}: {reason}"


def _state_text(entry: PlanEntry) -> str:
    """The row's state, with forced tiers spelled out so nobody misses them."""
    if entry.forced:
        return "install (forced)"
    return "install" if entry.install else "skip"


def _models_text(missing_bytes: int) -> str:
    """``0 GB`` for nothing missing, else the download size in GB."""
    return "0 GB" if missing_bytes == 0 else f"{missing_bytes / GB:.1f} GB"


def _nothing_fits(
    args: argparse.Namespace, entries: list[PlanEntry], plan_data: list[dict[str, object]]
) -> FacetError:
    """``machine_cannot`` when the plan installs nothing, each reason printed."""
    skipped = _skipped(entries)
    if not args.json:
        _print_skipped(skipped)
    no_answer = probes.nvidia_no_answer_msg()
    if skipped and all(item["reason"] == no_answer for item in skipped):
        return FacetError(
            "lock_busy",
            no_answer,
            hint="try again once nvidia-smi responds",
            details={"plan": plan_data, "skipped": skipped},
        )
    return FacetError(
        "machine_cannot",
        "no package of this request fits this machine",
        hint="each skipped package names its reason; facet pull <facet> --plan shows them",
        details={"plan": plan_data, "skipped": skipped},
    )


def _install_all(
    args: argparse.Namespace,
    home: Home,
    entries: list[PlanEntry],
    reporter: Progress | None = None,
    snap: dict[str, str] | None = None,
) -> int:
    summary = PullSummary(reporter)
    summary.plan(entries)
    started = time.monotonic()
    installed: list[dict[str, object]] = []
    downloaded = 0
    skipped = _skipped(entries)
    for entry in entries:
        if not entry.install:
            continue
        if entry.noop:
            summary.noop(entry.name, entry.version)
            installed.append(_installed_row(entry))
            if not args.json:
                _announce_signin(entry.package, home)
            continue
        try:
            downloaded += _pull_entry(args, home, entry, summary, reporter)
        except FacetError as error:
            announce_failure(getattr(args, "run_id", ""))
            if not args.json:
                _announce_summary(
                    installed,
                    skipped,
                    downloaded,
                    summary,
                    len(entries),
                    time.monotonic() - started,
                )
            raise _with_partial(error, entries, installed, skipped, downloaded) from error
        installed.append(_installed_row(entry))
    data = {
        "plan": [entry.as_dict() for entry in entries],
        "installed": installed,
        "skipped": skipped,
        "downloaded_bytes": downloaded,
    }
    emit(ok(_with_registry(data, snap)), args.json)
    if not args.json:
        _announce_summary(
            installed, skipped, downloaded, summary, len(entries), time.monotonic() - started
        )
        _print_locked(entries)
    return 0


def _pull_entry(
    args: argparse.Namespace,
    home: Home,
    entry: PlanEntry,
    summary: PullSummary,
    reporter: Progress | None,
) -> int:
    """Pull one entry under its own line; a failure prints the line and re-raises."""
    began = time.monotonic()
    summary.begin(entry.name, entry.version)
    try:
        report = env.pull(
            entry.package,
            home,
            verify_models=args.verify_models,
            run_id=getattr(args, "run_id", ""),
            progress=reporter,
        )
    except FacetError as error:
        summary.failed(entry.name, entry.version, time.monotonic() - began, one_line(error))
        raise
    summary.collapse(entry.name, entry.version, _bytes(report), time.monotonic() - began)
    if not args.json:
        _announce_signin(entry.package, home)
    return _bytes(report)


def _installed_row(entry: PlanEntry) -> dict[str, object]:
    """One installed row: the name and version, plus ``experimental`` when set."""
    row: dict[str, object] = {"name": entry.name, "version": entry.version}
    if entry.experimental:
        row["experimental"] = True
    return row


def _skipped(entries: list[PlanEntry]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for entry in entries:
        if entry.install:
            continue
        row: dict[str, object] = {"name": entry.name, "reason": entry.reason}
        if entry.experimental:
            row["experimental"] = True
        rows.append(row)
    return rows


def _bytes(report: dict[str, object]) -> int:
    downloaded = report.get("downloaded_bytes")
    return downloaded if isinstance(downloaded, int) else 0


def _with_partial(
    error: FacetError,
    entries: list[PlanEntry],
    installed: list[dict[str, object]],
    skipped: list[dict[str, object]],
    downloaded: int,
) -> FacetError:
    details = dict(error.details)
    details.setdefault("plan", [entry.as_dict() for entry in entries])
    details.setdefault("installed", installed)
    details.setdefault("skipped", skipped)
    details.setdefault("downloaded_bytes", downloaded)
    return FacetError(error.code, error.message, hint=error.hint, details=details)


def _announce_summary(
    installed: list[dict[str, object]],
    skipped: list[dict[str, object]],
    downloaded: int,
    summary: PullSummary | None = None,
    count: int = 0,
    seconds: float = 0.0,
) -> None:
    """The total line, then the skipped reasons; the old blocks when nothing draws."""
    if summary is not None and summary.enabled:
        summary.total(count, downloaded, seconds)
        _print_skipped(skipped)
        return
    for item in installed:
        line = f"installed {item['name']} {item['version']}"
        if item.get("experimental") is True:
            line += "  experimental"
        print(line)
    _print_skipped(skipped)
    print(f"{downloaded} bytes downloaded")


def _print_skipped(skipped: list[dict[str, object]]) -> None:
    for item in skipped:
        line = f"skipped {item['name']}: {item['reason']}"
        if item.get("experimental") is True:
            line += "  experimental"
        print(line)
