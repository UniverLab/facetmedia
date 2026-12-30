import argparse
import errno
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from facetmedia import __version__, cli_pipe
from facetmedia import cli as cli_module
from facetmedia.cli import build_parser, main

EXIT_USAGE = 2
EXIT_MACHINE_CANNOT = 5
DEFAULT_WAIT_TIMEOUT_S = 3600.0
SHORT_TIMEOUT_S = 5.0
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"


def test_version_prints_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["--json", "list"],
        ["list", "--json"],
        ["--json", "license", "list"],
        ["license", "list", "--json"],
    ],
    ids=" ".join,
)
def test_json_flag_accepted_before_and_after_verb(argv: list[str]) -> None:
    assert build_parser().parse_args(argv).json is True


def test_json_flag_defaults_to_false() -> None:
    assert build_parser().parse_args(["list"]).json is False


def test_run_flags_default_to_the_spec() -> None:
    args = build_parser().parse_args(["run", "echo.text", "piece.toml"])
    assert args.capability == "echo.text"
    assert args.piece == "piece.toml"
    assert args.out is None
    assert args.verify is True
    assert args.pull is True
    assert args.ephemeral is False
    assert args.timeout is None
    assert args.wait is True
    assert args.wait_timeout == DEFAULT_WAIT_TIMEOUT_S


def test_run_flags_are_booleans_that_flip() -> None:
    args = build_parser().parse_args(["run", "echo.text", "-", "--ephemeral"])
    assert args.ephemeral is True


def test_remove_and_gc_flags_default_to_the_spec() -> None:
    rm = build_parser().parse_args(["remove", "echo"])
    assert rm.package == "echo"
    assert rm.models is False
    assert rm.wait is True
    gc = build_parser().parse_args(["clean"])
    assert gc.dry_run is False
    assert gc.wait is True


def test_run_no_flags_flip_their_dests() -> None:
    args = build_parser().parse_args(
        ["run", "echo.text", "-", "--no-verify", "--no-pull", "--timeout", "5", "--no-wait"]
    )
    assert args.verify is False
    assert args.pull is False
    assert args.timeout == SHORT_TIMEOUT_S
    assert args.wait is False


def test_no_verb_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == EXIT_USAGE
    assert "usage" in capsys.readouterr().err


def test_python_m_facetmedia_prints_version() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "facetmedia", "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0
    assert __version__ in result.stdout


def test_unexpected_exception_is_logged_to_run_log(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(_args: argparse.Namespace) -> int:
        raise RuntimeError("kablam")

    parser = cli_module.build_parser()
    monkeypatch.setattr(
        parser,
        "parse_args",
        lambda argv=None: argparse.Namespace(handler=_boom, json=False),
    )
    monkeypatch.setattr(cli_module, "build_parser", lambda: parser)
    assert main(["list"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    log_path = Path(captured.err.removeprefix("internal error, see ").strip())
    assert log_path.is_file()
    assert log_path.parent.parent == Path(os.environ["FACET_HOME"]) / "logs"
    content = log_path.read_text(encoding="utf-8")
    assert "Traceback" in content
    assert "kablam" in content


def test_every_invocation_creates_the_home_layout(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    assert main(["clean"]) == 0
    capsys.readouterr()
    root = Path(os.environ["FACET_HOME"])
    for directory in (
        root / "registry",
        root / "state",
        root / "envs",
        root / "models" / "direct",
        root / "models" / "hf",
        root / "python",
        root / "cache" / "uv",
        root / "logs",
        root / "tmp",
    ):
        assert directory.is_dir()


def test_main_refuses_native_windows(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.platform", "win32")
    assert main(["list", "--json"]) == EXIT_MACHINE_CANNOT
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "machine_cannot"
    assert "WSL" in envelope["error"]["message"]
    assert not Path(os.environ["FACET_HOME"]).exists()


def test_describe_help_names_one_capability(
    capsys: pytest.CaptureFixture[str],
) -> None:
    top = build_parser().format_help()
    assert "show one capability's contract" in top
    assert "tool's manifest" not in top
    with pytest.raises(SystemExit) as exit_info:
        main(["describe", "--help"])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    assert "show one capability's contract" in out
    assert "a capability id such as ffmpeg.normalize" in out
    assert "from `facet list" in out


@pytest.mark.parametrize(("platform", "name"), [("win32", "native Windows"), ("darwin", "macOS")])
def test_entry_refuses_a_platform_other_than_linux(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    name: str,
) -> None:
    from facetmedia import entry  # noqa: PLC0415

    def no_cli(argv: list[str] | None = None) -> int:
        raise AssertionError("the CLI must not load on an unsupported platform")

    monkeypatch.setattr(cli_module, "main", no_cli)
    monkeypatch.setattr("sys.platform", platform)
    assert entry.main(["list", "--json"]) == EXIT_MACHINE_CANNOT
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["message"].startswith(f"{name} is not supported")
    assert error["details"] == {"platform": platform, "supported": ["linux"]}


class _ClosedStdout:
    """A stdout whose reader has gone: every write fails the way a closed pipe does."""

    def write(self, _text: str) -> int:
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    def flush(self) -> None:
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")


def _writer(args: argparse.Namespace) -> int:
    sys.stdout.write("line\n")
    return 0


def _use_handler(monkeypatch: pytest.MonkeyPatch, handler: object) -> None:
    parser = cli_module.build_parser()
    monkeypatch.setattr(
        parser,
        "parse_args",
        lambda argv=None: argparse.Namespace(handler=handler, json=False),
    )
    monkeypatch.setattr(cli_module, "build_parser", lambda: parser)


def _run_log_text() -> str:
    logs = Path(os.environ["FACET_HOME"]) / "logs"
    assert any(logs.rglob("*")), "the run log must exist, so the check below means something"
    return "".join(p.read_text(encoding="utf-8") for p in logs.rglob("*") if p.is_file())


def test_closed_stdout_in_a_verb_ends_quietly(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_pipe, "restore_sigpipe", lambda: None)
    monkeypatch.setattr(sys, "stdout", _ClosedStdout())
    _use_handler(monkeypatch, _writer)
    assert main(["list"]) == cli_pipe.BROKEN_PIPE_EXIT
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "internal error" not in captured.err
    assert "unhandled exception" not in _run_log_text()


def test_broken_pipe_oserror_outside_the_verb_ends_quietly(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _closed(_argv: list[str] | None, _run_id: str) -> int:
        raise OSError(errno.EPIPE, "Broken pipe")

    monkeypatch.setattr(cli_pipe, "restore_sigpipe", lambda: None)
    monkeypatch.setattr(cli_module, "_run_logged", _closed)
    assert main(["list"]) == cli_pipe.BROKEN_PIPE_EXIT
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == ""


def test_other_oserror_is_still_reported_as_internal(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def _denied(_argv: list[str] | None, _run_id: str) -> int:
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(cli_pipe, "restore_sigpipe", lambda: None)
    monkeypatch.setattr(cli_module, "_run_logged", _denied)
    assert main(["list"]) == 1
    captured = capsys.readouterr()
    assert "Permission denied" in captured.err
    assert "internal error, see stderr" in captured.err


@pytest.mark.skipif(not hasattr(signal, "SIGPIPE"), reason="needs a POSIX pipe")
def test_facet_piped_into_a_reader_that_quits_prints_no_error() -> None:
    script = (
        "import argparse, sys\n"
        "from facetmedia import cli\n"
        "def flood(_args):\n"
        "    for _ in range(200000):\n"
        "        sys.stdout.write('x' * 80 + '\\n')\n"
        "    return 0\n"
        "class Parser:\n"
        "    def parse_args(self, argv=None):\n"
        "        return argparse.Namespace(handler=flood, json=False)\n"
        "cli.build_parser = lambda: Parser()\n"
        "sys.exit(cli.main(['list']))\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None
    proc.stdout.readline()
    proc.stdout.close()
    stderr = proc.stderr.read() if proc.stderr is not None else b""
    proc.wait(timeout=60.0)
    assert b"internal error" not in stderr
    assert stderr == b""
    assert proc.returncode in (-signal.SIGPIPE, cli_pipe.BROKEN_PIPE_EXIT)
