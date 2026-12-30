from pathlib import Path

import pytest

from facetmedia.manifest import RegistryLoader
from facetmedia.registry import load_registry, validate_registry

BASE = """name = "pkg"
version = "0.1.0"
requires_facet = ">=0.1.0b1,<0.2"
protocol = 1
provider = "test"
tool_name = "Test"
description = "a test package"
facet = "text"

[engine]
type = "python-env"
python = "3.12"

[transport]
type = "cli"
entry = "runner.py"

[requirements]
gpu = false
ram_gb = 1
disk_gb = 1
"""

MODEL = """
[[models]]
id = "m1"
spdx = "MIT"
bytes = 10
url = "https://example.com/m1.bin"
sha256 = "{sha}"
path = "m1.bin"
""".replace("{sha}", "a" * 64)


def _with_top(line: str) -> str:
    """The base manifest with one top-level key, placed before its first table."""
    return BASE.replace("[engine]", f"{line}\n\n[engine]")


CAPABILITY = """
[capabilities.speech]
summary = "speaks"
kind = "audio"
"""

FIELD_V = """
[capabilities.speech.inputs.v]
"""

MULTIPLE_OF_ZERO = FIELD_V + 'type = "integer"\nmultiple_of = 0\n'
MULTIPLE_OF_FRACTION = FIELD_V + 'type = "integer"\nmultiple_of = 2.5\n'
MULTIPLE_OF_TEXT = FIELD_V + 'type = "string"\nmultiple_of = 2\n'
MULTIPLE_OF_BAD_DEFAULT = FIELD_V + 'type = "integer"\nmultiple_of = 64\ndefault = 100\n'
MULTIPLE_OF_INFINITE_DEFAULT = FIELD_V + 'type = "number"\nmultiple_of = 0.5\ndefault = inf\n'
MULTIPLE_OF_ITEM_ZERO = (
    FIELD_V
    + 'type = "array"\n'
    + """
[capabilities.speech.inputs.v.items.x]
type = "integer"
multiple_of = 0
"""
)

CASES = [
    pytest.param(
        BASE.replace('type = "python-env"', 'type = "docker"'),
        "engine.type",
        "value",
        id="engine-type",
    ),
    pytest.param(
        BASE.replace('python = "3.12"', 'python = "three"'), "engine.python", "value", id="python"
    ),
    pytest.param(
        BASE.replace('type = "cli"', 'type = "http"'),
        "transport.type",
        "value",
        id="transport-type",
    ),
    pytest.param(
        BASE.replace('facet = "text"', 'facet = "song"'),
        "facet",
        "value: one of voice, audio, image, video, cad, text, presentation, publish",
        id="facet-unknown",
    ),
    pytest.param(
        BASE.replace('facet = "text"\n', ""),
        "facet",
        "required",
        id="facet-missing",
    ),
    pytest.param(
        BASE.replace('requires_facet = ">=0.1.0b1,<0.2"', 'requires_facet = ""'),
        "requires_facet",
        "value",
        id="requires-facet-empty",
    ),
    pytest.param(
        BASE.replace('provider = "test"', 'provider = ""'),
        "provider",
        "value",
        id="provider-empty",
    ),
    pytest.param(
        BASE + MODEL.replace("a" * 64, ""), "models[0].sha256", "value", id="model-sha256-empty"
    ),
    pytest.param(
        BASE.replace("ram_gb = 1", 'ram_gb = "1"'), "requirements.ram_gb", "type", id="ram-type"
    ),
    pytest.param(
        BASE.replace("ram_gb = 1", 'ram_gb = 1\nvram_gb = "4"'),
        "requirements.vram_gb",
        "type",
        id="vram-type",
    ),
    pytest.param(
        BASE.replace("ram_gb = 1", "ram_gb = 1\nvram_gb = 8"),
        "requirements.vram_gb",
        "value",
        id="vram-without-gpu",
    ),
    pytest.param(_with_top('licenses = "MIT"'), "licenses", "type", id="licenses-type"),
    pytest.param(_with_top('licenses = ["MIT"]'), "licenses[0].subject", "type", id="license-item"),
    pytest.param(
        BASE + '\n[[licenses]]\nsubject = "pkg"\n',
        "licenses[0].spdx",
        "required",
        id="license-spdx",
    ),
    pytest.param(_with_top('models = "x"'), "models", "type", id="models-type"),
    pytest.param(_with_top('models = ["x"]'), "models[0].id", "type", id="model-item"),
    pytest.param(BASE + MODEL.replace('"m1"', '"M 1"'), "models[0].id", "value", id="model-id"),
    pytest.param(BASE + MODEL + MODEL, "models[1].id", "duplicate", id="model-duplicate"),
    pytest.param(
        BASE + MODEL.replace("bytes = 10", "bytes = 0"), "models[0].bytes", "value", id="bytes"
    ),
    pytest.param(
        BASE + MODEL.replace("https://", "http://"), "models[0].url", "value", id="model-url"
    ),
    pytest.param(
        BASE + MODEL.replace("a" * 64, "xyz"), "models[0].sha256", "value", id="model-sha256"
    ),
    pytest.param(
        BASE + MODEL.replace('"m1.bin"', '"/etc/m1.bin"'),
        "models[0].path",
        "value",
        id="model-path",
    ),
    pytest.param(
        BASE + MODEL.replace('url = "https://example.com/m1.bin"\n', ""),
        "models[0].url",
        "required",
        id="model-no-source",
    ),
    pytest.param(
        BASE
        + MODEL.replace(
            'url = "https://example.com/m1.bin"', 'hf_repo = "x/y"\nrevision = "short"'
        ),
        "models[0].revision",
        "value",
        id="model-revision",
    ),
    pytest.param(
        BASE + CAPABILITY.replace('kind = "audio"', 'kind = "song"'),
        "capabilities.speech.kind",
        "value",
        id="capability-kind",
    ),
    pytest.param(
        BASE + CAPABILITY.replace("[capabilities.speech]", "[capabilities.Speech]"),
        "capabilities.Speech",
        "value",
        id="capability-name",
    ),
    pytest.param(_with_top('capabilities = "x"'), "capabilities", "type", id="capabilities-type"),
    pytest.param(
        BASE + CAPABILITY + "extra = 1\n",
        "capabilities.speech.extra",
        "unknown",
        id="capability-unknown",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "float"\n',
        "capabilities.speech.inputs.v.type",
        "value",
        id="field-type",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "enum"\n',
        "capabilities.speech.inputs.v.values",
        "required",
        id="enum-values",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "array"\n',
        "capabilities.speech.inputs.v.items",
        "required",
        id="array-items",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\ndefault = "x"\n'
        + '\n[capabilities.speech.inputs.v.items.x]\ntype = "string"\n',
        "capabilities.speech.inputs.v.default",
        "type",
        id="array-default-type",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "integer"\ndefault = "x"\n',
        "capabilities.speech.inputs.v.default",
        "type",
        id="default-type",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "enum"\nvalues = ["a"]\ndefault = "b"\n',
        "capabilities.speech.inputs.v.default",
        "value",
        id="default-enum",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "string"\npattern = "("\n',
        "capabilities.speech.inputs.v.pattern",
        "value",
        id="pattern",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "integer"\npattern = "\\\\d+"\n',
        "capabilities.speech.inputs.v.pattern",
        "value",
        id="pattern-non-text",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "string"\nmin = 1\n',
        "capabilities.speech.inputs.v.min",
        "value",
        id="min-non-numeric",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "string"\nvalues = ["a"]\n',
        "capabilities.speech.inputs.v.values",
        "value",
        id="values-non-enum",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "string"\nmin_items = 1\n',
        "capabilities.speech.inputs.v.min_items",
        "value",
        id="min-items-non-array",
    ),
    pytest.param(
        BASE.replace('entry = "runner.py"', 'entry = "../runner.py"'),
        "transport.entry",
        "value",
        id="entry-traversal",
    ),
    pytest.param(
        BASE.replace('entry = "runner.py"', 'entry = ""'),
        "transport.entry",
        "value",
        id="entry-empty",
    ),
    pytest.param(
        BASE.replace(
            'entry = "runner.py"',
            'entry = "runner.py"\ninvocation_template = ""',
        ),
        "transport.invocation_template",
        "value",
        id="template-empty",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.verify]\nthresholds = "x"\n',
        "capabilities.speech.verify.thresholds",
        "type",
        id="thresholds-type",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.preview]\nviewer = "Bad Name"\n',
        "capabilities.speech.preview.viewer",
        "value",
        id="viewer-name",
    ),
    pytest.param(
        BASE + CAPABILITY + "\n[capabilities.speech.preview]\nfoo = 1\n",
        "capabilities.speech.preview.foo",
        "unknown",
        id="preview-unknown",
    ),
    pytest.param(
        BASE + CAPABILITY + 'verify_uses_server = "yes"\n',
        "capabilities.speech.verify_uses_server",
        "type",
        id="verify-uses-server-type",
    ),
    pytest.param(
        BASE + CAPABILITY + "verify_uses_server = true\n",
        "capabilities.speech.verify_uses_server",
        "requires engine.server",
        id="verify-uses-server-without-server",
    ),
    pytest.param(
        BASE + CAPABILITY + MULTIPLE_OF_ZERO,
        "capabilities.speech.inputs.v.multiple_of",
        "value",
        id="multiple-of-non-positive",
    ),
    pytest.param(
        BASE + CAPABILITY + MULTIPLE_OF_FRACTION,
        "capabilities.speech.inputs.v.multiple_of",
        "type",
        id="multiple-of-int-float",
    ),
    pytest.param(
        BASE + CAPABILITY + MULTIPLE_OF_TEXT,
        "capabilities.speech.inputs.v.multiple_of",
        "value",
        id="multiple-of-non-numeric",
    ),
    pytest.param(
        BASE + CAPABILITY + MULTIPLE_OF_BAD_DEFAULT,
        "capabilities.speech.inputs.v.default",
        "value",
        id="default-not-multiple",
    ),
    pytest.param(
        BASE + CAPABILITY + MULTIPLE_OF_INFINITE_DEFAULT,
        "capabilities.speech.inputs.v.default",
        "value",
        id="default-infinite-not-multiple",
    ),
    pytest.param(
        BASE + CAPABILITY + MULTIPLE_OF_ITEM_ZERO,
        "capabilities.speech.inputs.v.items.x.multiple_of",
        "value",
        id="multiple-of-item-non-positive",
    ),
]


def _problems(manifest: str, root: Path) -> set[tuple[str, str, str]]:
    (root / "index.toml").write_text('version = 1\n[[packages]]\nname = "pkg"\n', encoding="utf-8")
    pkg_dir = root / "packages" / "pkg"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.toml").write_text(manifest, encoding="utf-8")
    for name in ("pyproject.toml", "uv.lock", "runner.py"):
        (pkg_dir / name).write_text("", encoding="utf-8")
    return {
        (problem["file"], problem["key"], problem["problem"]) for problem in validate_registry(root)
    }


@pytest.mark.parametrize(("manifest", "key", "problem"), CASES)
def test_manifest_problem_is_reported_with_file_and_key(
    manifest: str, key: str, problem: str, tmp_path: Path
) -> None:
    assert ("packages/pkg/package.toml", key, problem) in _problems(manifest, tmp_path)


VRAM_GB = 8.5


def test_vram_gb_parses(tmp_path: Path) -> None:
    loader = RegistryLoader(tmp_path)
    requirements = loader.requirements(
        {"requirements": {"gpu": True, "vram_gb": VRAM_GB}}, "package.toml"
    )
    assert requirements.vram_gb == VRAM_GB
    assert loader.problems == []


def test_vram_gb_defaults_to_zero(tmp_path: Path) -> None:
    loader = RegistryLoader(tmp_path)
    requirements = loader.requirements({"requirements": {"gpu": False}}, "package.toml")
    assert requirements.vram_gb == 0.0
    assert loader.problems == []


MODEL_CAPABILITY = CAPABILITY + 'models = ["m1"]\n'
MODEL_INPUT = '\n[capabilities.speech.inputs.model]\ntype = "enum"\nvalues = ["m1"]\n'
CAPABILITY_PREVIEW = '\n[capabilities.speech.preview]\nviewer = "generic"\n'

TOOL_TABLE = '\n[capabilities.speech.preview_tool]\nlabel = "Mark"\naccepts = ["audio", ".wav"]\n'

TOOL_CASES = [
    pytest.param(
        BASE + CAPABILITY + CAPABILITY_PREVIEW + "\n[capabilities.speech.preview_tool]\n"
        'accepts = ["audio"]\n',
        "capabilities.speech.preview_tool.label",
        "value",
        id="tool-missing-label",
    ),
    pytest.param(
        BASE + CAPABILITY + CAPABILITY_PREVIEW + "\n[capabilities.speech.preview_tool]\n"
        'label = "Mark"\n',
        "capabilities.speech.preview_tool.accepts",
        "value",
        id="tool-missing-accepts",
    ),
    pytest.param(
        BASE + CAPABILITY + CAPABILITY_PREVIEW + "\n[capabilities.speech.preview_tool]\n"
        'label = ""\naccepts = ["audio"]\n',
        "capabilities.speech.preview_tool.label",
        "value",
        id="tool-empty-label",
    ),
    pytest.param(
        BASE + CAPABILITY + CAPABILITY_PREVIEW + "\n[capabilities.speech.preview_tool]\n"
        f'label = "{"x" * 25}"\naccepts = ["audio"]\n',
        "capabilities.speech.preview_tool.label",
        "value",
        id="tool-long-label",
    ),
    pytest.param(
        BASE + CAPABILITY + CAPABILITY_PREVIEW + "\n[capabilities.speech.preview_tool]\n"
        'label = "Mark"\naccepts = []\n',
        "capabilities.speech.preview_tool.accepts",
        "value",
        id="tool-empty-accepts",
    ),
    pytest.param(
        BASE + CAPABILITY + CAPABILITY_PREVIEW + "\n[capabilities.speech.preview_tool]\n"
        'label = "Mark"\naccepts = ["banana"]\n',
        "capabilities.speech.preview_tool.accepts",
        "value",
        id="tool-unknown-accepts",
    ),
    pytest.param(
        BASE + CAPABILITY + CAPABILITY_PREVIEW + "\n[capabilities.speech.preview_tool]\n"
        'label = "Mark"\naccepts = "audio"\n',
        "capabilities.speech.preview_tool.accepts",
        "value",
        id="tool-accepts-not-a-list",
    ),
    pytest.param(
        BASE + CAPABILITY + CAPABILITY_PREVIEW + TOOL_TABLE + "extra = 1\n",
        "capabilities.speech.preview_tool.extra",
        "unknown",
        id="tool-unknown-key",
    ),
]


@pytest.mark.parametrize(("manifest", "key", "problem"), TOOL_CASES)
def test_capability_tool_problems(manifest: str, key: str, problem: str, tmp_path: Path) -> None:
    assert ("packages/pkg/package.toml", key, problem) in _problems(manifest, tmp_path)


def test_capability_tool_parses(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(BASE + CAPABILITY + CAPABILITY_PREVIEW + TOOL_TABLE, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.preview_tool is not None
    assert capability.preview_tool.label == "Mark"
    assert capability.preview_tool.accepts == ("audio", ".wav")


def test_capability_tool_undeclared_is_none(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(BASE + CAPABILITY + CAPABILITY_PREVIEW, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.preview_tool is None


WIDTH_MULTIPLE = 64
ITEM_MULTIPLE = 32

MODEL_CASES = [
    pytest.param(
        BASE + MODEL + CAPABILITY + 'models = ["nope"]\n',
        "capabilities.speech.models",
        "unknown model nope",
        id="models-unknown",
    ),
    pytest.param(
        BASE + MODEL + CAPABILITY + 'models = "m1"\n',
        "capabilities.speech.models",
        "value",
        id="models-non-list",
    ),
    pytest.param(
        BASE + MODEL + CAPABILITY + 'models = ["m1", 1]\n',
        "capabilities.speech.models",
        "value",
        id="models-non-string",
    ),
    pytest.param(
        BASE + MODEL + MODEL_CAPABILITY + MODEL_INPUT,
        "capabilities.speech.models",
        "a capability with a model input selects its model per piece",
        id="models-with-model-input",
    ),
    pytest.param(
        BASE + MODEL + CAPABILITY + "models = []\n" + MODEL_INPUT,
        "capabilities.speech.models",
        "a capability with a model input selects its model per piece",
        id="models-empty-with-model-input",
    ),
]


@pytest.mark.parametrize(("manifest", "key", "problem"), MODEL_CASES)
def test_capability_models_problems(manifest: str, key: str, problem: str, tmp_path: Path) -> None:
    assert ("packages/pkg/package.toml", key, problem) in _problems(manifest, tmp_path)


def _write_package(manifest: str, root: Path, name: str = "pkg") -> None:
    pkg_dir = root / "packages" / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.toml").write_text(manifest, encoding="utf-8")
    for filename in ("pyproject.toml", "uv.lock", "runner.py"):
        (pkg_dir / filename).write_text("", encoding="utf-8")


def test_multiple_of_parses_on_field_and_array_item(tmp_path: Path) -> None:
    (tmp_path / "index.toml").write_text(
        'version = 1\n[[packages]]\nname = "pkg"\n', encoding="utf-8"
    )
    manifest = (
        BASE
        + CAPABILITY
        + CAPABILITY_PREVIEW
        + FIELD_V
        + 'type = "integer"\nmultiple_of = 64\n'
        + """
[capabilities.speech.inputs.sizes]
type = "array"
[capabilities.speech.inputs.sizes.items.x]
type = "integer"
multiple_of = 32
"""
    )
    _write_package(manifest, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    by_name = {field.name: field for field in capability.inputs}
    assert by_name["v"].multiple_of == WIDTH_MULTIPLE
    (item,) = by_name["sizes"].items
    assert item.multiple_of == ITEM_MULTIPLE


def test_capability_models_list_parses(tmp_path: Path) -> None:
    (tmp_path / "index.toml").write_text(
        'version = 1\n[[packages]]\nname = "pkg"\n', encoding="utf-8"
    )
    _write_package(BASE + MODEL + MODEL_CAPABILITY + CAPABILITY_PREVIEW, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.models == ("m1",)


def test_capability_models_empty_list_means_no_model(tmp_path: Path) -> None:
    (tmp_path / "index.toml").write_text(
        'version = 1\n[[packages]]\nname = "pkg"\n', encoding="utf-8"
    )
    _write_package(BASE + MODEL + CAPABILITY + "models = []\n" + CAPABILITY_PREVIEW, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.models == ()


def test_capability_models_undeclared_is_none(tmp_path: Path) -> None:
    (tmp_path / "index.toml").write_text(
        'version = 1\n[[packages]]\nname = "pkg"\n', encoding="utf-8"
    )
    _write_package(BASE + MODEL + CAPABILITY + CAPABILITY_PREVIEW, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.models is None


def test_capability_models_rejects_another_packages_model(tmp_path: Path) -> None:
    (tmp_path / "index.toml").write_text(
        'version = 1\n[[packages]]\nname = "pkg"\n[[packages]]\nname = "other"\n',
        encoding="utf-8",
    )
    _write_package(BASE + MODEL + CAPABILITY + 'models = ["m1"]\n', tmp_path, name="other")
    _write_package(BASE + CAPABILITY + 'models = ["m1"]\n', tmp_path, name="pkg")
    assert ("packages/pkg/package.toml", "capabilities.speech.models", "unknown model m1") in {
        (problem["file"], problem["key"], problem["problem"])
        for problem in validate_registry(tmp_path)
    }


SERVER_TABLE = """
[engine.server]
repo = "https://example.com/tool"
rev = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
requirements = "requirements.txt"
launch = ["python", "main.py", "--port", "{{port}}"]
health_url = "http://127.0.0.1:{{port}}/health"
"""


def _write_index(root: Path, *names: str) -> None:
    lines = ["version = 1"]
    for name in names:
        lines.append("[[packages]]")
        lines.append(f'name = "{name}"')
    (root / "index.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_verify_uses_server_explicit_false_with_server_loads(tmp_path: Path) -> None:
    manifest = (
        BASE + SERVER_TABLE + CAPABILITY + "verify_uses_server = false\n" + CAPABILITY_PREVIEW
    )
    _write_index(tmp_path, "pkg")
    _write_package(manifest, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.verify_uses_server is False


def test_verify_uses_server_undeclared_defaults_to_false(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(BASE + CAPABILITY + CAPABILITY_PREVIEW, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.verify_uses_server is False


def test_verify_uses_server_true_with_server_loads(tmp_path: Path) -> None:
    manifest = BASE + SERVER_TABLE + CAPABILITY + "verify_uses_server = true\n" + CAPABILITY_PREVIEW
    _write_index(tmp_path, "pkg")
    _write_package(manifest, tmp_path)
    registry = load_registry(tmp_path)
    assert registry.package("pkg") is not None
    (capability,) = registry.package("pkg").capabilities
    assert capability.verify_uses_server is True


LONG_SUMMARY = "x" * 201

I18N_CASES = [
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.i18n.spanish]\nsummary = "habla"\n',
        "capabilities.speech.i18n.spanish",
        "value: a lowercase language tag",
        id="i18n-bad-tag",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.i18n.es]\ntext = "habla"\n',
        "capabilities.speech.i18n.es.text",
        "unknown",
        id="i18n-unknown-key",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.i18n.es]\nsummary = ""\n',
        "capabilities.speech.i18n.es.summary",
        "value: 1 to 200 characters",
        id="i18n-summary-empty",
    ),
    pytest.param(
        BASE + CAPABILITY + f'\n[capabilities.speech.i18n.es]\nsummary = "{LONG_SUMMARY}"\n',
        "capabilities.speech.i18n.es.summary",
        "value: 1 to 200 characters",
        id="i18n-summary-long",
    ),
    pytest.param(
        BASE + CAPABILITY + "\n[capabilities.speech.i18n.es]\nsummary = 1\n",
        "capabilities.speech.i18n.es.summary",
        "type",
        id="i18n-summary-type",
    ),
    pytest.param(
        BASE + CAPABILITY + 'i18n = "x"\n',
        "capabilities.speech.i18n",
        "type",
        id="i18n-non-table",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.i18n]\nes = "habla"\n',
        "capabilities.speech.i18n.es",
        "type",
        id="i18n-language-non-table",
    ),
]


@pytest.mark.parametrize(("manifest", "key", "problem"), I18N_CASES)
def test_capability_i18n_problems(manifest: str, key: str, problem: str, tmp_path: Path) -> None:
    assert ("packages/pkg/package.toml", key, problem) in _problems(manifest, tmp_path)


FACET_INDEX_CASES = [
    pytest.param(
        '[facets.song]\nlabel = "Song"\n',
        "facets.song",
        "unknown to facet 0.1.0b10",
        id="facet-name",
    ),
    pytest.param("[facets.text]\n", "facets.text.label", "required", id="facet-label-missing"),
    pytest.param(
        f'[facets.text]\nlabel = "{"x" * 41}"\n',
        "facets.text.label",
        "value: 1 to 40 characters",
        id="facet-label-long",
    ),
    pytest.param(
        '[facets.text]\nlabel = ""\n',
        "facets.text.label",
        "value: 1 to 40 characters",
        id="facet-label-empty",
    ),
    pytest.param(
        '[facets.text.i18n.spanish]\nlabel = "Texto"\n',
        "facets.text.i18n.spanish",
        "value: a lowercase language tag",
        id="facet-i18n-bad-tag",
    ),
    pytest.param(
        f'[facets.text.i18n.es]\nlabel = "{"x" * 41}"\n',
        "facets.text.i18n.es.label",
        "value: 1 to 40 characters",
        id="facet-i18n-label-long",
    ),
    pytest.param(
        '[facets.text]\nlabel = "Text"\n\n[facets.text.i18n.es]\ntext = "Texto"\n',
        "facets.text.i18n.es.text",
        "unknown",
        id="facet-i18n-unknown-key",
    ),
    pytest.param(
        '[facets.text]\nlabel = "Text"\nextra = 1\n',
        "facets.text.extra",
        "unknown",
        id="facet-unknown-key",
    ),
    pytest.param('facets = "x"\n', "facets", "type", id="facets-type"),
    pytest.param("facets.text = 1\n", "facets.text", "type", id="facet-declaration-non-table"),
]


@pytest.mark.parametrize(("declaration", "key", "problem"), FACET_INDEX_CASES)
def test_index_facet_problems(declaration: str, key: str, problem: str, tmp_path: Path) -> None:
    (tmp_path / "index.toml").write_text(
        f'version = 1\n{declaration}\n[[packages]]\nname = "pkg"\n', encoding="utf-8"
    )
    _write_package(BASE + CAPABILITY + CAPABILITY_PREVIEW, tmp_path)
    assert ("index.toml", key, problem) in {
        (entry["file"], entry["key"], entry["problem"]) for entry in validate_registry(tmp_path)
    }


ACCEPTANCE_CASES = [
    pytest.param(
        BASE + MODEL + 'acceptance_repos = "r1"\n',
        "models[0].acceptance_repos",
        "type",
        id="acceptance-repos-non-list",
    ),
    pytest.param(
        BASE + MODEL + 'acceptance_repos = [""]\n',
        "models[0].acceptance_repos",
        "value",
        id="acceptance-repos-empty",
    ),
    pytest.param(
        BASE + MODEL + 'acceptance_repos = ["r1", 1]\n',
        "models[0].acceptance_repos",
        "value",
        id="acceptance-repos-non-string",
    ),
]


@pytest.mark.parametrize(("manifest", "key", "problem"), ACCEPTANCE_CASES)
def test_model_acceptance_repos_problems(
    manifest: str, key: str, problem: str, tmp_path: Path
) -> None:
    assert ("packages/pkg/package.toml", key, problem) in _problems(manifest, tmp_path)


def test_model_acceptance_repos_absent_defaults_to_empty(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(BASE + MODEL + CAPABILITY + CAPABILITY_PREVIEW, tmp_path)
    (model,) = load_registry(tmp_path).package("pkg").models
    assert model.acceptance_repos == ()


def test_model_acceptance_repos_parses(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    manifest = BASE + MODEL + 'acceptance_repos = ["r1", "r2"]\n' + CAPABILITY + CAPABILITY_PREVIEW
    _write_package(manifest, tmp_path)
    (model,) = load_registry(tmp_path).package("pkg").models
    assert model.acceptance_repos == ("r1", "r2")


BACKEND_REPOS = """
[[models]]
id = "b1"
spdx = "MIT"
backend = true
acceptance_repos = ["r9"]
"""


def test_backend_model_acceptance_repos_parses(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(BASE + BACKEND_REPOS + CAPABILITY + CAPABILITY_PREVIEW, tmp_path)
    (model,) = load_registry(tmp_path).package("pkg").models
    assert model.backend is True
    assert model.acceptance_repos == ("r9",)


def test_model_acceptance_repos_duplicate_across_files(tmp_path: Path) -> None:
    _write_index(tmp_path, "one", "two")
    base_one = BASE.replace('name = "pkg"', 'name = "one"')
    base_two = BASE.replace('name = "pkg"', 'name = "two"')
    manifest_one = (
        base_one + MODEL + 'acceptance_repos = ["r1"]\n' + CAPABILITY + CAPABILITY_PREVIEW
    )
    _write_package(manifest_one, tmp_path, name="one")
    other = MODEL.replace("m1", "m2")
    manifest = base_two + other + 'acceptance_repos = ["r1"]\n' + CAPABILITY + CAPABILITY_PREVIEW
    _write_package(manifest, tmp_path, name="two")
    loader = RegistryLoader(tmp_path)
    registry = loader.load()
    assert ("packages/two/package.toml", "models[0].acceptance_repos", "duplicate") in {
        (problem.file, problem.key, problem.problem) for problem in loader.problems
    }
    assert registry is not None
    assert "two" not in registry.packages
    (first,) = registry.package("one").models
    assert first.acceptance_repos == ("r1",)


SCHEMA_CASES = [
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\nmin_items = -1\n'
        + 'items = { type = "integer" }\n',
        "capabilities.speech.inputs.v.min_items",
        "value",
        id="min-items-negative",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\nmax_items = -1\n'
        + 'items = { type = "integer" }\n',
        "capabilities.speech.inputs.v.max_items",
        "value",
        id="max-items-negative",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\nmin_items = 3\nmax_items = 2\n'
        + 'items = { type = "integer" }\n',
        "capabilities.speech.inputs.v.max_items",
        "value",
        id="max-items-below-min-items",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "string"\nmax_items = 2\n',
        "capabilities.speech.inputs.v.max_items",
        "value",
        id="max-items-non-array",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "string"\nitems = { type = "string" }\n',
        "capabilities.speech.inputs.v.items",
        "value",
        id="items-non-array",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\nitems = { type = "array" }\n',
        "capabilities.speech.inputs.v.items.type",
        "value",
        id="scalar-items-type-array",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\nitems = { type = "object" }\n',
        "capabilities.speech.inputs.v.items.type",
        "value",
        id="scalar-items-type-object",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\nmin_items = 2\n'
        + 'default = [1]\nitems = { type = "integer" }\n',
        "capabilities.speech.inputs.v.default",
        "value",
        id="scalar-array-default-too-few",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\nmax_items = 2\n'
        + 'default = [1, 2, 3]\nitems = { type = "integer" }\n',
        "capabilities.speech.inputs.v.default",
        "value",
        id="scalar-array-default-too-many",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\ndefault = ["x"]\n'
        + 'items = { type = "integer" }\n',
        "capabilities.speech.inputs.v.default",
        "type",
        id="scalar-array-default-element-type",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\ndefault = [-1]\n'
        + 'items = { type = "number", min = 0 }\n',
        "capabilities.speech.inputs.v.default",
        "value",
        id="scalar-array-default-element-min",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\ndefault = [15]\n'
        + 'items = { type = "integer", max = 10, multiple_of = 5 }\n',
        "capabilities.speech.inputs.v.default",
        "value",
        id="scalar-array-default-element-max",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\ndefault = [3]\n'
        + 'items = { type = "integer", multiple_of = 2 }\n',
        "capabilities.speech.inputs.v.default",
        "value",
        id="scalar-array-default-element-multiple-of",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\ndefault = ["bad"]\n'
        + 'items = { type = "enum", values = ["good"] }\n',
        "capabilities.speech.inputs.v.default",
        "value",
        id="scalar-array-default-element-enum",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "array"\ndefault = ["abc"]\n'
        + 'items = { type = "string", pattern = "^[A-Z]+$" }\n',
        "capabilities.speech.inputs.v.default",
        "value",
        id="scalar-array-default-element-pattern",
    ),
    pytest.param(
        BASE + CAPABILITY + '\n[capabilities.speech.inputs.v]\ntype = "object"\n',
        "capabilities.speech.inputs.v.fields",
        "required",
        id="object-missing-fields",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "object"\n'
        + "[capabilities.speech.inputs.v.fields]\n",
        "capabilities.speech.inputs.v.fields",
        "required",
        id="object-empty-fields",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "string"\n'
        + '[capabilities.speech.inputs.v.fields.x]\ntype = "string"\n',
        "capabilities.speech.inputs.v.fields",
        "value",
        id="fields-non-object",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.v]\ntype = "object"\ndefault = "bad"\n'
        + '[capabilities.speech.inputs.v.fields.x]\ntype = "string"\n',
        "capabilities.speech.inputs.v.default",
        "type",
        id="object-default-type",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.outer]\ntype = "array"\n'
        + '[capabilities.speech.inputs.outer.items.inner]\ntype = "array"\n'
        + '[capabilities.speech.inputs.outer.items.inner.items.x]\ntype = "string"\n',
        "capabilities.speech.inputs.outer.items.inner.type",
        "value",
        id="nested-object-array-in-array-rejected",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.outer]\ntype = "array"\n'
        + '[capabilities.speech.inputs.outer.items.inner]\ntype = "object"\n'
        + '[capabilities.speech.inputs.outer.items.inner.fields.x]\ntype = "string"\n',
        "capabilities.speech.inputs.outer.items.inner.type",
        "value",
        id="nested-object-in-array-rejected",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.outer]\ntype = "object"\n'
        + '[capabilities.speech.inputs.outer.fields.inner]\ntype = "array"\n'
        + '[capabilities.speech.inputs.outer.fields.inner.items.x]\ntype = "string"\n',
        "capabilities.speech.inputs.outer.fields.inner.type",
        "value",
        id="nested-object-array-in-object-rejected",
    ),
    pytest.param(
        BASE
        + CAPABILITY
        + '\n[capabilities.speech.inputs.outer]\ntype = "object"\n'
        + '[capabilities.speech.inputs.outer.fields.inner]\ntype = "object"\n'
        + '[capabilities.speech.inputs.outer.fields.inner.fields.x]\ntype = "string"\n',
        "capabilities.speech.inputs.outer.fields.inner.type",
        "value",
        id="nested-object-in-object-rejected",
    ),
]


@pytest.mark.parametrize(("manifest", "key", "problem"), SCHEMA_CASES)
def test_schema_extension_problems(manifest: str, key: str, problem: str, tmp_path: Path) -> None:
    assert ("packages/pkg/package.toml", key, problem) in _problems(manifest, tmp_path)


COORD_LEN = 2
WINDOW_LEN = 4


def test_scalar_item_arrays_and_object_fields_parse(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    manifest = (
        BASE
        + CAPABILITY
        + CAPABILITY_PREVIEW
        + """
[capabilities.speech.inputs.origin]
type = "array"
min_items = 2
max_items = 2
default = [10, 20]
items = { type = "number", min = 0 }

[capabilities.speech.inputs.layers]
type = "array"
items = { type = "string", pattern = "^[A-Z-]+$" }

[capabilities.speech.inputs.modes]
type = "array"
items = { type = "enum", values = ["fast", "slow"] }

[capabilities.speech.inputs.files]
type = "array"
items = { type = "path" }

[capabilities.speech.inputs.entities]
type = "array"
[capabilities.speech.inputs.entities.items.type]
type = "string"
required = true
[capabilities.speech.inputs.entities.items.layers]
type = "array"
items = { type = "string" }

[capabilities.speech.inputs.bounds]
type = "object"
required = true
[capabilities.speech.inputs.bounds.fields.window]
type = "array"
min_items = 4
max_items = 4
items = { type = "number" }
"""
    )
    _write_package(manifest, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    by_name = {field.name: field for field in capability.inputs}
    assert by_name["origin"].min_items == COORD_LEN
    assert by_name["origin"].max_items == COORD_LEN
    assert by_name["origin"].item is not None
    assert by_name["origin"].item.type == "number"
    assert by_name["origin"].item.min == 0.0
    assert by_name["layers"].item is not None
    assert by_name["layers"].item.pattern == "^[A-Z-]+$"
    assert by_name["modes"].item is not None
    assert by_name["modes"].item.values == ("fast", "slow")
    assert by_name["files"].item is not None
    assert by_name["files"].item.type == "path"
    entities = {sub.name: sub for sub in by_name["entities"].items}
    assert entities["type"].type == "string"
    assert entities["layers"].item is not None
    assert entities["layers"].item.type == "string"
    bounds = {sub.name: sub for sub in by_name["bounds"].fields}
    assert bounds["window"].max_items == WINDOW_LEN
    assert bounds["window"].item is not None
    assert bounds["window"].item.type == "number"


def _write_index_with_experimental(root: Path, name: str, line: str) -> None:
    (root / "index.toml").write_text(
        f'version = 1\n[[packages]]\nname = "{name}"\n{line}\n', encoding="utf-8"
    )


def test_experimental_true_parses(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(_with_top("experimental = true"), tmp_path)
    registry = load_registry(tmp_path)
    package = registry.package("pkg")
    assert package is not None
    assert package.experimental is True
    assert registry.is_experimental("pkg") is True


def test_experimental_false_parses(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(_with_top("experimental = false"), tmp_path)
    registry = load_registry(tmp_path)
    package = registry.package("pkg")
    assert package is not None
    assert package.experimental is False
    assert registry.is_experimental("pkg") is False


def test_experimental_absent_defaults_to_false(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(BASE, tmp_path)
    registry = load_registry(tmp_path)
    package = registry.package("pkg")
    assert package is not None
    assert package.experimental is False
    assert registry.index_experimental == {}
    assert registry.is_experimental("pkg") is False


def test_experimental_wrong_type_is_a_manifest_error(tmp_path: Path) -> None:
    assert ("packages/pkg/package.toml", "experimental", "type") in _problems(
        _with_top('experimental = "yes"'), tmp_path
    )


def test_experimental_index_flag_without_manifest_flag_wins(tmp_path: Path) -> None:
    _write_index_with_experimental(tmp_path, "pkg", "experimental = true")
    _write_package(BASE, tmp_path)
    registry = load_registry(tmp_path)
    package = registry.package("pkg")
    assert package is not None
    assert package.experimental is False
    assert registry.is_experimental("pkg") is True


def test_experimental_index_and_manifest_agreeing_loads(tmp_path: Path) -> None:
    _write_index_with_experimental(tmp_path, "pkg", "experimental = true")
    _write_package(_with_top("experimental = true"), tmp_path)
    assert load_registry(tmp_path).is_experimental("pkg") is True


def test_experimental_index_mismatch_is_rejected(tmp_path: Path) -> None:
    _write_index_with_experimental(tmp_path, "pkg", "experimental = true")
    _write_package(_with_top("experimental = false"), tmp_path)
    problems = {
        (problem["file"], problem["key"], problem["problem"])
        for problem in validate_registry(tmp_path)
    }
    assert ("packages/pkg/package.toml", "experimental", "value: disagrees with index.toml") in (
        problems
    )


def test_experimental_manifest_true_without_index_flag_is_rejected(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(_with_top("experimental = true"), tmp_path)
    problems = {
        (problem["file"], problem["key"], problem["problem"])
        for problem in validate_registry(tmp_path)
    }
    assert ("packages/pkg/package.toml", "experimental", "value: disagrees with index.toml") in (
        problems
    )


def test_experimental_index_wrong_type_is_an_index_error(tmp_path: Path) -> None:
    _write_index_with_experimental(tmp_path, "pkg", 'experimental = "yes"')
    _write_package(BASE, tmp_path)
    problems = {
        (problem["file"], problem["key"], problem["problem"])
        for problem in validate_registry(tmp_path)
    }
    assert ("index.toml", "packages[0].experimental", "type") in problems
