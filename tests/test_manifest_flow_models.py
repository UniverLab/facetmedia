"""A capability's per-flow model mapping: parsing and manifest validation.

A `[capabilities.<name>.flow_models]` table maps each value of an enum
input to the `[[models]]` ids that flow uses; `flow_input` names the
input and defaults to `"workflow"`. Anything else is a manifest problem.
"""

from __future__ import annotations

from pathlib import Path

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

GATED_MODEL = """
[[models]]
id = "gated-weights"
spdx = "CC-BY-NC-4.0"
commercial_use = false
requires_acceptance = true
terms_url = "https://example.invalid/gated"
commercial_cap = "USD 1M revenue"
url = "https://example.com/gated.bin"
sha256 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
bytes = 10
path = "gated.bin"
"""

CAPABILITY = """
[capabilities.make]
summary = "makes"
kind = "text"
"""

INPUT = """
[capabilities.make.inputs.workflow]
type = "enum"
values = ["free", "pro"]
default = "free"
description = "The flow."
"""

MAPPING = """
[capabilities.make.flow_models]
free = []
pro = ["gated-weights"]
"""

PREVIEW = """
[capabilities.make.preview]
viewer = "generic"
"""

VALID = BASE + GATED_MODEL + CAPABILITY + INPUT + MAPPING + PREVIEW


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


def _manifest_problems(manifest: str, root: Path) -> set[tuple[str, str, str]]:
    """Only the manifest file's own problems; the harness needs no runner."""
    return {item for item in _problems(manifest, root) if item[0] == "packages/pkg/package.toml"}


def test_flow_mapping_parses_with_defaults_and_cap(tmp_path: Path) -> None:
    """The mapping, the defaulted input name and the model's cap all parse."""
    assert _manifest_problems(VALID, tmp_path) == set()
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.flow_input == "workflow"
    assert dict(capability.flow_models) == {"free": (), "pro": ("gated-weights",)}
    (package,) = load_registry(tmp_path).packages.values()
    assert package.models[0].commercial_cap == "USD 1M revenue"


def test_flow_input_without_a_mapping_parses(tmp_path: Path) -> None:
    """A lone `flow_input` parses; with no mapping the gate stays package-wide."""
    manifest = BASE + GATED_MODEL + CAPABILITY + 'flow_input = "workflow"\n' + INPUT + PREVIEW
    assert _manifest_problems(manifest, tmp_path) == set()
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.flow_input == "workflow"
    assert dict(capability.flow_models) == {}


def test_flow_model_outside_the_package_is_rejected(tmp_path: Path) -> None:
    """Req 5: a flow naming a model the file does not declare is an error."""
    manifest = VALID.replace('pro = ["gated-weights"]', 'pro = ["nope"]')
    key = ("packages/pkg/package.toml", "capabilities.make.flow_models", "unknown model nope")
    assert key in _problems(manifest, tmp_path)


def test_flow_value_outside_the_enum_is_rejected(tmp_path: Path) -> None:
    """A flow key that is no value of the enum input is an error."""
    manifest = VALID.replace("free = []", "nope = []")
    assert (
        "packages/pkg/package.toml",
        "capabilities.make.flow_models.nope",
        "value",
    ) in _problems(manifest, tmp_path)


def test_flow_input_missing_from_the_inputs_is_rejected(tmp_path: Path) -> None:
    """`flow_input` must name an input the capability declares."""
    manifest = VALID.replace(
        "[capabilities.make.inputs.workflow]", "[capabilities.make.inputs.other]"
    )
    assert (
        "packages/pkg/package.toml",
        "capabilities.make.flow_input",
        "unknown input workflow",
    ) in _problems(manifest, tmp_path)


def test_flow_input_on_a_non_enum_input_is_rejected(tmp_path: Path) -> None:
    """`flow_input` must name an enum input, never a scalar one."""
    manifest = VALID.replace('type = "enum"', 'type = "string"')
    manifest = manifest.replace('values = ["free", "pro"]\n', "")
    manifest = manifest.replace('default = "free"\n', "")
    assert ("packages/pkg/package.toml", "capabilities.make.flow_input", "value") in _problems(
        manifest, tmp_path
    )


PATH_INPUT = """
[capabilities.make.inputs.flow]
type = "path"
description = "The flow file the piece supplies."
"""


def _own(name: str) -> str:
    return f'own_flow_input = "{name}"\nflow_input = "workflow"\n'


def test_own_flow_input_parses_beside_the_flow_mapping(tmp_path: Path) -> None:
    """A path input named by `own_flow_input` parses onto the capability."""
    manifest = BASE + GATED_MODEL + CAPABILITY + _own("flow") + PATH_INPUT + INPUT + MAPPING
    assert _manifest_problems(manifest + PREVIEW, tmp_path) == set()
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.own_flow_input == "flow"


def test_own_flow_input_without_a_flow_mapping_is_rejected(tmp_path: Path) -> None:
    """`own_flow_input` needs `flow_models` and `flow_input` on the same capability."""
    key = ("packages/pkg/package.toml", "capabilities.make.own_flow_input")
    message = "requires flow_models and flow_input"
    bare = BASE + GATED_MODEL + CAPABILITY + _own("flow") + PATH_INPUT + PREVIEW
    (tmp_path / "first").mkdir()
    assert (*key, message) in _problems(bare, tmp_path / "first")
    no_input = (
        BASE + GATED_MODEL + CAPABILITY + 'own_flow_input = "flow"\n' + PATH_INPUT + INPUT + MAPPING
    )
    (tmp_path / "second").mkdir()
    assert (*key, message) in _problems(no_input + PREVIEW, tmp_path / "second")


def test_own_flow_input_naming_no_input_is_rejected(tmp_path: Path) -> None:
    """The named input must be one the capability declares."""
    manifest = BASE + GATED_MODEL + CAPABILITY + _own("nope") + PATH_INPUT + INPUT + MAPPING
    key = ("packages/pkg/package.toml", "capabilities.make.own_flow_input", "unknown input nope")
    assert key in _problems(manifest + PREVIEW, tmp_path)


def test_own_flow_input_on_a_non_path_input_is_rejected(tmp_path: Path) -> None:
    """The named input must be a `path`, never the enum or a scalar."""
    manifest = BASE + GATED_MODEL + CAPABILITY + _own("workflow") + PATH_INPUT + INPUT + MAPPING
    key = ("packages/pkg/package.toml", "capabilities.make.own_flow_input", "value")
    assert key in _problems(manifest + PREVIEW, tmp_path)
