"""``facet find``: the capability to use for a task, from the manifests alone.

A need is matched lexically, in Spanish or English: a fixed table of words per
task (kept here with the task list in core), each capability's task, summary,
``when`` and ids, and the input file's kind when ``--input`` is given. Nothing
calls a model and nothing touches the network.
"""

from __future__ import annotations

import argparse
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from facetmedia import contract, env, probes
from facetmedia.doctor import requirement_errors
from facetmedia.home import Home
from facetmedia.registry import load_active_registry
from facetmedia.registry_types import Capability, Package, Registry

MAX_OPTIONS: Final[int] = 3
#: Points a capability earns when its task is one the need names.
TASK_POINTS: Final[int] = 3
#: Points a capability earns when the input file's kind is its kind.
KIND_POINTS: Final[int] = 2
#: VRAM at or above this is the gpu-24 tier; below it, gpu-8.
TIER_VRAM_MIB: Final[int] = 16 * 1024

#: The words per task, Spanish and English. Each entry is one token: extending
#: the matcher is a data change here, and a task id must be in ``TASKS``.
TASK_WORDS: Final[dict[str, tuple[str, ...]]] = {
    "narrate": ("narrar", "narracion", "narrate", "narrator", "locucion", "voiceover", "tts"),
    "clone-voice": ("clonar", "clonacion", "clone", "cloning", "imitar", "voz", "voice"),
    "transcribe": ("transcribir", "transcripcion", "transcribe", "transcription", "dictado"),
    "subtitles": ("subtitulos", "subtitulo", "subtitles", "subtitle", "captions", "srt", "vtt"),
    "music": ("musica", "music", "cancion", "song", "melodia", "melody", "soundtrack"),
    "sound-effect": ("efecto", "efectos", "sonido", "sound", "effect", "effects", "sfx", "foley"),
    "clean-audio": ("limpiar", "limpieza", "ruido", "noise", "denoise", "clean", "enhance"),
    "illustration": ("ilustracion", "ilustrar", "illustration", "illustrate"),
    "edit-image": ("editar", "edit", "retocar", "retouch", "inpaint", "inpainting", "modificar"),
    "upscale": ("escalar", "ampliar", "upscale", "upscaling", "resolucion", "resolution"),
    "clip": ("clip", "clips", "recorte", "recortar", "corte", "cortar", "trim", "highlight"),
    "diagram": ("diagrama", "diagramas", "diagram", "diagrams", "flowchart", "esquema"),
    "chart": ("grafico", "graficos", "chart", "charts", "grafica", "graph", "plot"),
    "drawing": ("dibujo", "dibujar", "drawing", "draw", "sketch", "boceto"),
    "model-3d": ("modelo", "3d", "model", "mesh", "malla", "stl", "cad"),
    "slides": ("diapositivas", "presentacion", "presentation", "slides", "slide", "deck", "pptx"),
    "pdf": ("pdf", "documento", "document"),
    "publish": ("publicar", "publicacion", "publish", "post", "subir", "upload"),
    "convert": ("convertir", "conversion", "convert", "format", "formato", "transformar"),
    "compress": ("comprimir", "compresion", "compress", "compression", "shrink"),
    "concat": ("concatenar", "concatenate", "concat", "unir", "join", "combinar", "merge"),
    "align": ("alinear", "alineacion", "align", "sincronizar", "sync", "synchronize"),
    "animation": ("animacion", "animar", "animation", "animate", "gif", "sprite"),
    "banner": ("banner", "banners", "cabecera", "header", "pancarta", "anuncio"),
    "bake": ("hornear", "bake", "baking"),
}

#: File suffixes that count as an input kind, the capability kinds of the manifests.
EXT_KIND: Final[dict[str, str]] = {
    **dict.fromkeys((".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"), "audio"),
    **dict.fromkeys((".mp4", ".mkv", ".mov", ".webm", ".avi"), "video"),
    **dict.fromkeys((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"), "image"),
    **dict.fromkeys((".step", ".stp", ".stl", ".dxf"), "cad"),
    **dict.fromkeys((".pptx", ".odp", ".key"), "presentation"),
    **dict.fromkeys((".txt", ".md", ".csv", ".json"), "text"),
    **dict.fromkeys((".pdf", ".docx", ".odt"), "document"),
}

#: Words that carry no meaning for a need; they never count as evidence.
STOP_WORDS: Final[frozenset[str]] = frozenset(
    {"a", "an", "the", "de", "la", "el", "un", "una", "to", "for", "of", "en", "con", "and"}
    | {"y", "o", "or", "para", "que", "my", "mi", "un", "por", "from", "with", "in", "on"}
)

_WORD_TASKS: Final[dict[str, frozenset[str]]] = {}
for _task, _words in TASK_WORDS.items():
    for _word in _words:
        _WORD_TASKS[_word] = _WORD_TASKS.get(_word, frozenset()) | {_task}


def _fold(text: str) -> str:
    """Lowercase and strip accents, so ``transcripción`` and ``transcripcion`` agree."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _tokens(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9]+", _fold(text)))


def _need_words(need: str) -> frozenset[str]:
    return _tokens(need) - STOP_WORDS


def tier_now() -> str:
    """This machine's tier from the GPU probes: no GPU, under 16 GB, or 16 GB or more."""
    found = probes.gpus()
    if not found:
        return "no-gpu"
    return "gpu-8" if max(gpu.total_mib for gpu in found) < TIER_VRAM_MIB else "gpu-24"


def kind_of_input(path: str | None) -> str | None:
    """The kind an input file's extension names, or ``None`` when it names none."""
    if not path:
        return None
    return EXT_KIND.get(Path(path).suffix.lower())


@dataclass(frozen=True)
class _Match:
    """One capability the need reached, with the evidence that reached it."""

    capability: Capability
    package: Package
    task_hit: bool
    text_hits: int
    kind_hit: bool

    @property
    def strength(self) -> int:
        return (TASK_POINTS if self.task_hit else 0) + self.text_hits

    @property
    def score(self) -> int:
        return self.strength + (KIND_POINTS if self.kind_hit else 0)


def _matched_tasks(words: frozenset[str]) -> frozenset[str]:
    found: set[str] = set()
    for word in words:
        found |= _WORD_TASKS.get(word, frozenset())
    return frozenset(found)


def _text_of(capability: Capability) -> str:
    """What a capability says about itself: summary, when, ids and localized summaries."""
    parts = [capability.summary, capability.when, capability.id, capability.package]
    return " ".join(parts + list(capability.i18n.values()))


def _match(
    capability: Capability,
    package: Package,
    words: frozenset[str],
    tasks: frozenset[str],
    input_kind: str | None,
) -> _Match | None:
    task_hit = capability.task is not None and capability.task in tasks
    text_hits = len(words & _tokens(_text_of(capability)))
    match = _Match(capability, package, task_hit, text_hits, input_kind == capability.kind)
    return match if match.strength > 0 else None


def _matches(registry: Registry, need: str, input_kind: str | None) -> list[_Match]:
    words = _need_words(need)
    tasks = _matched_tasks(words)
    found: list[_Match] = []
    for package in registry.packages.values():
        for capability in package.capabilities:
            match = _match(capability, package, words, tasks, input_kind)
            if match is not None:
                found.append(match)
    return found


def _download_bytes(package: Package, home: Home, installed: bool) -> int:
    if installed:
        return 0
    return sum(model.bytes for model in package.models if not env.model_present(model, home))


def _reasons_by_package(
    packages: Iterable[Package], home: Home, run_id: str
) -> dict[str, tuple[str, str]]:
    """Per package, ``(blocking_reason, gpu_note)`` from the pull/run gate.

    Licence acceptance is left out like the pull and run gates leave it out:
    an unaccepted licence never refuses a pull, it stays locked until the run.
    An unknown GPU (``details["gpu"] == "unknown"``) never marks a capability unrunnable.
    """
    reasons: dict[str, tuple[str, str]] = {}
    for package in packages:
        errors, _warnings = requirement_errors(package, home, run_id)
        relevant = [error for error in errors if error.code != "license_not_accepted"]
        blocking = [error for error in relevant if error.details.get("gpu") != "unknown"]
        unknown = [error for error in relevant if error.details.get("gpu") == "unknown"]
        reasons[package.name] = (
            blocking[0].message if blocking else "",
            unknown[0].message if unknown else "",
        )
    return reasons


@dataclass(frozen=True)
class _Entry:
    """A match with the facts the ranking reads."""

    match: _Match
    reason: str
    installed: bool
    recommended: bool
    gpu_note: str = ""

    @property
    def sort_key(self) -> tuple[bool, bool, bool, int, str]:
        return (
            self.reason != "",
            not self.recommended,
            not self.installed,
            -self.match.score,
            self.match.capability.id,
        )


def _entries(matches: list[_Match], tier: str, home: Home, run_id: str) -> list[_Entry]:
    packages = list({match.package.name: match.package for match in matches}.values())
    reasons = _reasons_by_package(packages, home, run_id)
    entries: list[_Entry] = []
    for match in matches:
        reason, gpu_note = reasons[match.package.name]
        entries.append(
            _Entry(
                match=match,
                reason=reason,
                installed=env.is_installed(match.package, home),
                recommended=match.capability.recommended.get(tier, False),
                gpu_note=gpu_note,
            )
        )
    return entries


def _why(entry: _Entry, tier: str) -> str:
    parts: list[str] = []
    capability = entry.match.capability
    if entry.match.task_hit and capability.task is not None:
        parts.append(f"matched task {capability.task}")
    elif entry.match.text_hits:
        parts.append("matched its summary or ids")
    if entry.recommended:
        parts.append(f"recommended for {tier}")
    if entry.installed:
        parts.append("installed")
    return "; ".join(parts)


def _option_row(entry: _Entry, tier: str, home: Home) -> dict[str, Any]:
    capability = entry.match.capability
    package = entry.match.package
    command = (
        f"facet run {capability.id} <piece.toml>"
        if entry.installed
        else f"facet pull {package.name}"
    )
    return {
        "capability": capability.id,
        "package": package.name,
        "for": capability.summary,
        "why": _why(entry, tier),
        "runnable": entry.reason == "",
        "reason": entry.reason or entry.gpu_note,
        "installed": entry.installed,
        "size_bytes": _download_bytes(package, home, entry.installed),
        "license": ", ".join(sorted({lic.spdx for lic in package.licenses})),
        "cost": "paid" if capability.paid else "free",
        "next": command,
    }


def find_data(
    registry: Registry,
    need: str,
    input_path: str | None,
    tier: str,
    home: Home,
    run_id: str,
) -> dict[str, Any]:
    """The ``facet find`` payload: at most :data:`MAX_OPTIONS` ranked options."""
    input_kind = kind_of_input(input_path)
    matches = _matches(registry, need, input_kind)
    entries = sorted(_entries(matches, tier, home, run_id), key=lambda e: e.sort_key)
    options = [_option_row(entry, tier, home) for entry in entries[:MAX_OPTIONS]]
    return {
        "query": need,
        "tier": tier,
        "input_kind": input_kind,
        "options": options,
    }


def _announce(data: dict[str, Any]) -> None:
    options = data["options"]
    if not isinstance(options, list) or not options:
        print(f'no capability matches "{data["query"]}" well enough')
        print("facet list --available shows every capability")
        return
    for number, row in enumerate(options, start=1):
        print(f"{number}. {row['capability']}: {row['for']}")
        print(f"   why: {row['why']}")
        print(f"   runs here: {_runs_line(row)}")
        print(
            f"   download: {row['size_bytes']} bytes; "
            f"licence: {row['license'] or 'none declared'}; cost: {row['cost']}"
        )
        print(f"   next: {row['next']}")


def _runs_line(row: dict[str, Any]) -> str:
    if row["runnable"] is True:
        return f"yes ({row['reason']})" if row["reason"] else "yes"
    return f"no, {row['reason']}"


def handle(args: argparse.Namespace) -> int:
    """A light verb: the registry snapshot and this machine, never the network."""
    registry = load_active_registry()
    data = find_data(
        registry,
        args.need,
        args.input,
        tier_now(),
        Home.peek_env(),
        args.run_id,
    )
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        _announce(data)
    return 0


def add_flags(parser: argparse.ArgumentParser) -> None:
    """The ``facet find`` arguments: the need and an optional input file."""
    parser.add_argument(
        "need",
        metavar="<need>",
        help='what you want to do, in Spanish or English, such as "transcribe audio"',
    )
    parser.add_argument(
        "--input",
        metavar="<file>",
        default=None,
        help="a file you will give the tool; its kind and extension count as evidence",
    )
