"""The registry's value types: packages, models, capabilities and input fields.

Everything here is frozen data.  Reading and validating a registry checkout is
``facetmedia.manifest`` and ``facetmedia.registry``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from dataclasses import field as dc_field
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version

from facetmedia import __version__
from facetmedia.contract import FacetError

PROTOCOL_VERSION: Final[int] = 1
#: GPU vendors a package can list in ``[requirements] gpu_vendors``.
GPU_VENDORS: Final[tuple[str, ...]] = ("nvidia", "amd")
DEFAULT_INVOCATION_TEMPLATE: Final[str] = (
    "{{python}} -I -u {{entry}} {{verb}} --input {{input}} --result {{result}}"
)

CAPABILITY_KINDS: Final[frozenset[str]] = frozenset(
    {"audio", "video", "image", "cad", "presentation", "text", "document", "post"}
)
FACETS: Final[tuple[str, ...]] = (
    "voice",
    "audio",
    "image",
    "video",
    "cad",
    "text",
    "presentation",
    "publish",
)
#: The closed vocabulary of capability tasks: finding by task only works when
#: the vocabulary is small and stable, so this list lives in one place in
#: core. A task id outside it is a load error naming the valid ids.
TASKS: Final[frozenset[str]] = frozenset(
    {
        "narrate",
        "clone-voice",
        "transcribe",
        "subtitles",
        "music",
        "sound-effect",
        "clean-audio",
        "illustration",
        "edit-image",
        "upscale",
        "clip",
        "diagram",
        "chart",
        "drawing",
        "model-3d",
        "slides",
        "pdf",
        "publish",
        "convert",
        "compress",
        "concat",
        "align",
        "animation",
        "banner",
        "bake",
    }
)
#: The machine tiers a capability can be recommended for.
TIERS: Final[frozenset[str]] = frozenset({"no-gpu", "gpu-8", "gpu-24"})
WEIGHT_LIMIT: Final[int] = 100_000_000
FIELD_TYPES: Final[frozenset[str]] = frozenset(
    {"string", "integer", "number", "boolean", "enum", "path", "array", "object"}
)

MISSING: Final[object] = object()


@dataclass(frozen=True, order=True)
class Problem:
    """One validation problem, located by file and dotted key."""

    file: str
    key: str
    problem: str

    def as_dict(self) -> dict[str, str]:
        return {"file": self.file, "key": self.key, "problem": self.problem}


@dataclass(frozen=True)
class Field:
    """One input field of a capability, in the registry's small schema language."""

    name: str
    type: str
    required: bool = False
    default: object = MISSING
    description: str = ""
    min: float | None = None
    max: float | None = None
    multiple_of: int | float | None = None
    pattern: str | None = None
    values: tuple[str, ...] = ()
    min_items: int | None = None
    max_items: int | None = None
    item: Field | None = None
    items: tuple[Field, ...] = ()
    fields: tuple[Field, ...] = ()

    @property
    def has_default(self) -> bool:
        return self.default is not MISSING


def is_multiple(value: int | float, multiple: int | float) -> bool:
    """True when value is an exact multiple, compared in decimal.

    ``float`` remainder lies (``0.3 % 0.1 != 0``), so compare the decimal
    expansions instead; callers only pass type-checked numbers, never bools.
    An infinite or NaN value is no multiple, and taking its remainder raises.
    """

    decimal_value = Decimal(str(value))
    if not decimal_value.is_finite():
        return False
    return decimal_value % Decimal(str(multiple)) == 0


@dataclass(frozen=True)
class Requirements:
    """What a package needs from the machine and the lock."""

    gpu: bool = False
    gpu_vendors: tuple[str, ...] = ("nvidia",)
    experimental_vendors: tuple[str, ...] = ()
    ram_gb: float = 0.0
    vram_gb: float = 0.0
    disk_gb: float = 0.0
    exclusive: bool = True
    platforms: tuple[str, ...] = ("linux",)
    host_libs: tuple[str, ...] = ()
    host_hint: str = ""


@dataclass(frozen=True)
class License:
    """The license of the tool or one notable dependency."""

    subject: str
    spdx: str


@dataclass(frozen=True)
class Model:
    """One model: downloadable (direct URL or Hugging Face) or backend-owned.

    A backend-owned model (``backend=True``) is declared without a
    downloadable source: the backend serves it, so facet never fetches or
    hash-checks it, but its terms still gate the pieces that select it.
    """

    id: str
    spdx: str
    commercial_use: bool
    requires_acceptance: bool
    bytes: int
    terms_url: str = ""
    commercial_cap: str = ""
    url: str = ""
    sha256: str = ""
    path: str = ""
    hf_repo: str = ""
    revision: str = ""
    backend: bool = False
    acceptance_repos: tuple[str, ...] = ()
    #: The provider that hosts a backend-owned model; empty for a local one.
    provider: str = ""

    @property
    def source(self) -> str:
        if self.url:
            return self.url
        return f"hf:{self.hf_repo}@{self.revision}"


@dataclass(frozen=True)
class Secret:
    """One credential a package declares in ``[[secrets]]``.

    Only the name, a one-line description and whether a run needs it ever
    reach a surface: a stored value never leaves the store, the runner's
    environment and the masked output.  ``obtain`` tells a person where to
    get the value; ``link`` is the exact page to open for it;
    ``produced_by`` names what produces it (``"auth"`` for
    the package's ``auth`` verb, never typed in).
    """

    name: str
    description: str
    required: bool = False
    obtain: str | None = None
    link: str | None = None
    produced_by: str | None = None


@dataclass(frozen=True)
class Browser:
    """The shared browser build a package declares in ``[browser]``."""

    channel: str
    revision: str
    version: str
    sha256: str


@dataclass(frozen=True)
class FFmpeg:
    """The shared FFmpeg build a package declares in ``[ffmpeg]``."""

    version: str
    url: str
    sha256: str


@dataclass(frozen=True)
class AmdBuild:
    """The AMD build of a server: its hashed lock and the extra index that serves ROCm."""

    lock: str
    index_url: str


@dataclass(frozen=True)
class Server:
    """The repo-based tool a package declares in ``[engine.server]``."""

    repo: str
    rev: str
    requirements: str
    launch: tuple[str, ...]
    health_url: str
    timeout_s: int = 120
    env: tuple[tuple[str, str], ...] = ()
    amd: AmdBuild | None = None
    wsl_launch_extra: tuple[str, ...] = ()


@dataclass(frozen=True)
class Source:
    """The repo-based source checkout a package declares in ``[engine.source]``."""

    repo: str
    rev: str


@dataclass(frozen=True)
class NodePackage:
    """One pinned npm tarball a ``node`` engine package declares."""

    name: str
    version: str
    tarball: str
    integrity: str


@dataclass(frozen=True)
class Node:
    """The facet-managed Node runtime and packages of ``[engine.node]``."""

    runtime: str
    runtime_sha256: str
    packages: tuple[NodePackage, ...]


@dataclass(frozen=True)
class HostApp:
    """The host application a ``host-app`` package drives, from ``[engine.host_app]``."""

    app: str
    min_version: str
    config_key: str
    env: str


@dataclass(frozen=True)
class Binary:
    """The managed executable a ``binary`` package declares in ``[engine.binary]``."""

    name: str
    version: str
    url: str
    sha256: str
    bin: str
    version_arg: str = "--version"


@dataclass(frozen=True)
class PreviewTool:
    """A gallery tool one capability offers on matching cards."""

    label: str
    accepts: tuple[str, ...]


@dataclass(frozen=True)
class Capability:
    """One thing a package can make: ``<package>.<name>``."""

    id: str
    package: str
    summary: str
    kind: str
    task: str | None = None
    recommended: Mapping[str, bool] = dc_field(default_factory=dict)
    when: str = ""
    timing: str = ""
    timing_i18n: Mapping[str, str] = dc_field(default_factory=dict)
    inputs: tuple[Field, ...] = ()
    thresholds: Mapping[str, float] = dc_field(default_factory=dict)
    viewer: str = "generic"
    models: tuple[str, ...] | None = None
    flow_input: str | None = None
    flow_models: Mapping[str, tuple[str, ...]] = dc_field(default_factory=dict)
    own_flow_input: str | None = None
    verify_uses_server: bool = False
    outward: bool = False
    paid: bool = False
    i18n: Mapping[str, str] = dc_field(default_factory=dict)
    preview_tool: PreviewTool | None = None

    def input(self, name: str) -> Field | None:
        for field in self.inputs:
            if field.name == name:
                return field
        return None


@dataclass(frozen=True, order=True)
class SkippedPackage:
    """A registry package this facet cannot load yet."""

    name: str
    requires_facet: str


def admits_facet(requires_facet: str) -> bool:
    """Whether a PEP 440 facet requirement admits this installed version."""
    try:
        return SpecifierSet(requires_facet).contains(Version(__version__), prereleases=True)
    except InvalidSpecifier:
        return False


@dataclass(frozen=True)
class Package:
    """One package directory: its manifest, lock and capabilities."""

    name: str
    version: str
    requires_facet: str
    protocol: int
    provider: str
    tool_name: str
    description: str
    facet: str
    engine_type: str
    python: str
    transport_type: str
    entry: str
    invocation_template: str
    requirements: Requirements
    directory: Path
    licenses: tuple[License, ...] = ()
    models: tuple[Model, ...] = ()
    secrets: tuple[Secret, ...] = ()
    capabilities: tuple[Capability, ...] = ()
    uses: tuple[str, ...] = ()
    browser: Browser | None = None
    ffmpeg: FFmpeg | None = None
    server: Server | None = None
    source: Source | None = None
    node: Node | None = None
    host_app: HostApp | None = None
    binary: Binary | None = None
    tier_group: str = ""
    tier: str = ""
    experimental: bool = False

    @property
    def dir(self) -> Path:
        return self.directory

    @property
    def lock_path(self) -> Path:
        return self.directory / "uv.lock"

    @property
    def lock_sha256(self) -> str:
        try:
            data = self.lock_path.read_bytes()
        except OSError:
            return ""
        return hashlib.sha256(data).hexdigest()

    @property
    def compatible(self) -> bool:
        return self.protocol == PROTOCOL_VERSION and admits_facet(self.requires_facet)

    def require_compatible(self) -> None:
        if self.compatible:
            return
        raise FacetError(
            "machine_cannot",
            f"package {self.name} cannot run with facet {__version__}",
            hint="facet update, or upgrade facet",
            details={
                "package": self.name,
                "requires_facet": self.requires_facet,
                "protocol": self.protocol,
            },
        )


def capability_models(package: Package, capability: Capability) -> list[Model]:
    """The manifest models a capability lists and gates on without a piece.

    A capability with a ``model`` input keeps the package-wide listing, since
    a piece may select any of those models; a capability declaring ``models``
    lists exactly those, so an empty declaration lists nothing; otherwise the
    package-wide listing applies.
    """

    if capability.input("model") is not None:
        return list(package.models)
    if capability.models is None:
        return list(package.models)
    wanted = set(capability.models)
    return [model for model in package.models if model.id in wanted]


def flow_models_for(package: Package, capability: Capability, value: object) -> list[Model]:
    """The manifest models one flow value of a capability uses.

    A capability without a ``flow_models`` mapping keeps today's gate:
    the package-wide listing, or its declared ``models``.  A value the
    mapping does not name falls back to that same package-wide listing,
    so an unknown flow stays fail-closed instead of requiring nothing.
    """
    if not capability.flow_models or capability.flow_input is None:
        return capability_models(package, capability)
    wanted = capability.flow_models.get(value) if isinstance(value, str) else None
    if wanted is None:
        return capability_models(package, capability)
    by_id = {model.id: model for model in package.models}
    return [by_id[mid] for mid in wanted if mid in by_id]


def _last_segment(text: str) -> str | None:
    """The last non-empty segment of ``text`` split on ``/`` or ``\\``, if any."""
    parts = [part for part in text.replace("\\", "/").split("/") if part]
    return parts[-1] if parts else None


def own_flow_models(package: Package, capability: Capability, path: str) -> list[Model]:
    """The manifest models the flow file at ``path`` loads, in manifest order.

    A name with sub-folders, written with either separator, matches by its
    last segment, as the manifest's ``path`` does.  An unreadable file, one
    that is not JSON, or one whose document is not an object is refused
    before anything is gated: the gate never guesses from the default flow.
    """
    document = _read_document(path, capability)
    names = {seg for text in _strings(document) if (seg := _last_segment(text)) is not None}
    loaded = [
        model for model in package.models if model.path and _last_segment(model.path) in names
    ]
    kept = _one_declaration_per_file(loaded)
    return [model for model in loaded if model.id in kept]


def _read_document(path: str, capability: Capability) -> dict[str, Any]:
    """The flow file's JSON object, or a refusal naming the file."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        document = None
    if not isinstance(document, dict):
        raise FacetError(
            "invalid_input",
            f"own flow {path} is not a readable flow file (a JSON object with a graph)",
            details={"capability": capability.id},
        )
    return document


def _strings(value: object) -> Iterator[str]:
    """Every string anywhere inside a JSON value, recursing through objects and arrays."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _one_declaration_per_file(models: Iterable[Model]) -> set[str]:
    """The ids the gate keeps: one declaration per byte-identical file, else all.

    Declarations sharing a ``path`` and a non-empty ``sha256`` that all agree
    are one file; the first free one (else the first) stands for it. Any
    other group keeps every declaration, so a gated one is still asked for.
    """
    groups: dict[str, list[Model]] = {}
    for model in models:
        groups.setdefault(model.path, []).append(model)
    kept: set[str] = set()
    for group in groups.values():
        digests = {model.sha256 for model in group}
        if len(group) > 1 and len(digests) == 1 and next(iter(digests)):
            kept.add(_stand_in(group).id)
        else:
            kept.update(model.id for model in group)
    return kept


def _stand_in(group: list[Model]) -> Model:
    """The first free declaration of a file, else the first declaration."""
    return next((model for model in group if not model.requires_acceptance), group[0])


def _own_flow_supplied(
    capability: Capability, inputs: Mapping[str, Any], supplied: Collection[str] | None
) -> bool:
    """Whether the piece itself supplied the capability's own-flow input.

    Validation fills defaults into ``inputs``, so a defaulted own-flow input
    is only supplied when the piece wrote it: ``supplied`` names the keys of
    the piece's own inputs. ``None`` takes every key of ``inputs`` as given.
    """
    name = capability.own_flow_input
    if name is None or inputs.get(name) is None:
        return False
    return name in (inputs.keys() if supplied is None else supplied)


def required_models(
    package: Package,
    capability: Capability,
    inputs: Mapping[str, Any],
    supplied: Collection[str] | None = None,
) -> list[Model]:
    """The gated models this piece requires acceptance for.

    A capability with a ``model`` input gates the model the piece selects by
    exact id equality; a capability with a ``flow_models`` mapping gates
    only the models of the flow the piece chose (or of the input's default
    when the piece omits it), falling back to the package-wide listing for
    a value the mapping does not name; a capability with ``own_flow_input``
    gates the models its supplied flow file loads (see ``own_flow_models``);
    a capability declaring ``models`` gates exactly those, so an empty
    declaration requires nothing; otherwise the package-wide gate applies.
    A ``model`` value naming no manifest model requires nothing.
    ``supplied`` names the keys the piece wrote itself (see
    ``_own_flow_supplied``).
    """
    if capability.input("model") is not None:
        value = inputs.get("model")
        model = next((item for item in package.models if item.id == value), None)
        return [model] if model is not None else []
    own = capability.own_flow_input
    if own is not None and _own_flow_supplied(capability, inputs, supplied):
        return own_flow_models(package, capability, str(inputs[own]))
    if capability.flow_models and capability.flow_input is not None:
        field = capability.input(capability.flow_input)
        default = field.default if field is not None else None
        return flow_models_for(package, capability, inputs.get(capability.flow_input, default))
    return capability_models(package, capability)


def is_backend(model: Model) -> bool:
    """Whether ``model`` is backend-owned: declared without a source, never fetched."""
    return model.backend


def weight(package: Package) -> str:
    """The package's weight: ``light``, ``cpu-heavy`` or ``gpu``.

    Derived from the manifest, never declared: a GPU package is ``gpu``;
    otherwise a package that needs the lock alone (``exclusive``) or ships
    more than :data:`WEIGHT_LIMIT` model bytes is ``cpu-heavy``.
    """
    if package.requirements.gpu:
        return "gpu"
    if package.requirements.exclusive:
        return "cpu-heavy"
    if sum(model.bytes for model in package.models) > WEIGHT_LIMIT:
        return "cpu-heavy"
    return "light"


@dataclass(frozen=True)
class FacetLabel:
    """One facet's English label and its localized labels, from ``index.toml``."""

    label: str
    i18n: Mapping[str, str] = dc_field(default_factory=dict)


@dataclass(frozen=True)
class Registry:
    """A validated registry checkout, indexed by package name."""

    root: Path
    version: int
    packages: Mapping[str, Package]
    facets: Mapping[str, FacetLabel] = dc_field(default_factory=dict)
    skipped: tuple[SkippedPackage, ...] = ()
    index_experimental: Mapping[str, bool] = dc_field(default_factory=dict)
    warnings: tuple[Problem, ...] = ()
    #: The facet version this catalog needs; empty when the index does not say.
    min_facet: str = ""

    def is_experimental(self, name: str) -> bool:
        """Whether ``name`` is experimental: the index entry wins over the manifest."""
        if name in self.index_experimental:
            return self.index_experimental[name]
        package = self.packages.get(name)
        return package.experimental if package is not None else False

    def package(self, name: str) -> Package | None:
        return self.packages.get(name)

    def capabilities(self) -> tuple[Capability, ...]:
        found = [cap for package in self.packages.values() for cap in package.capabilities]
        return tuple(sorted(found, key=lambda cap: cap.id))

    def capability(self, cap_id: str) -> Capability:
        for cap in self.capabilities():
            if cap.id == cap_id:
                return cap
        package = self.package(cap_id)
        if package is not None and package.capabilities:
            ids = sorted(cap.id for cap in package.capabilities)
            raise FacetError(
                "invalid_input",
                f"{cap_id} is a package; name one of its capabilities: {', '.join(ids)}",
                details={"capabilities": ids},
            )
        known = [cap.id for cap in self.capabilities()]
        raise FacetError(
            "invalid_input",
            f"unknown capability: {cap_id}",
            details={"known": known},
        )
