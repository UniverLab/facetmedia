"""The Hugging Face token of a gated model: who receives it, and the refusal.

A local ``http.server`` stands in for every host, so nothing reaches the
network. The token is a fake value and every home is a scratch directory.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import threading
import time
import urllib.request
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from facetmedia import env as env_module
from facetmedia import secrets
from facetmedia.contract import FacetError
from facetmedia.env import download as env_download
from facetmedia.env.download import (
    USER_AGENT,
    Access,
    _DropAuthOnRedirect,
    _stream_to_part,
    auth_header,
    download_model,
    mask_token,
    read_token,
)
from facetmedia.home import Home, open_checked_url
from facetmedia.registry_types import Model, Package, Requirements, Secret

TOKEN = "fake-token-0123456789"
TERMS = "https://example.test/terms"
MODEL_PATH = "/model.bin"


class _Site:
    """A loopback server that records each request's headers and serves fixed routes."""

    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, dict[str, str], bytes]] = {}
        self.seen: list[dict[str, str]] = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                site.seen.append({key.lower(): value for key, value in self.headers.items()})
                code, headers, body = site.routes.get(self.path, (404, {}, b""))
                self.send_response(code)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port: int = self._server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def site() -> Iterator[_Site]:
    server = _Site()
    yield server
    server.close()


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path / "facet-home")


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    return sleeps


def _package(*secret_names: str) -> Package:
    return Package(
        name="pkg",
        version="0.1.0",
        requires_facet=">=0.1.0b1,<0.2",
        protocol=1,
        provider="t",
        tool_name="Pkg",
        description="d",
        facet="image",
        engine_type="python-env",
        python="3.12",
        transport_type="cli",
        entry="runner.py",
        invocation_template="run",
        requirements=Requirements(),
        directory=Path("."),
        secrets=tuple(Secret(name=name, description=f"{name} secret") for name in secret_names),
    )


def _model(url: str, terms_url: str = TERMS) -> Model:
    return Model(
        id="flux",
        spdx="MIT",
        commercial_use=True,
        requires_acceptance=True,
        bytes=0,
        terms_url=terms_url,
        url=url,
        path="flux.bin",
    )


def _fetch(url: str, headers: dict[str, str]) -> http.client.HTTPResponse:
    """Open ``url`` the way production does, with the redirect-dropping opener."""
    opener = urllib.request.build_opener(_DropAuthOnRedirect)
    return open_checked_url(url, headers=headers, timeout=5, opener=opener)


def _patch_header(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend the URL is a Hugging Face one, so the token-sent branch runs on loopback."""

    def header(url: str, token: str | None) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"} if token else {}

    monkeypatch.setattr(env_download, "auth_header", header)


# --- Who receives the token.


def test_loopback_request_never_carries_authorization(site: _Site, tmp_path: Path) -> None:
    site.routes[MODEL_PATH] = (200, {}, b"weights")
    part = tmp_path / "model.part"
    _stream_to_part(site.base + MODEL_PATH, part, token=TOKEN)
    assert part.read_bytes() == b"weights"
    assert "authorization" not in site.seen[0]
    assert site.seen[0]["user-agent"] == USER_AGENT


def test_authorization_only_for_https_huggingface_host() -> None:
    assert auth_header("https://huggingface.co/x/resolve/main/a.bin", TOKEN) == {
        "Authorization": f"Bearer {TOKEN}"
    }
    assert auth_header("https://huggingface.co:443/x", TOKEN) == {
        "Authorization": f"Bearer {TOKEN}"
    }
    refused = [
        "http://huggingface.co/x",
        "https://cdn-lfs.huggingface.co/x",
        "https://cas-bridge.xethub.hf.co/x",
        "https://huggingface.co.evil.test/x",
        "https://huggingface.co@evil.test/x",
        "https://huggingface.co:8443/x",
        "https://huggingface.co:notaport/x",
        "file:///tmp/huggingface.co/x",
        "http://127.0.0.1:8000/x",
    ]
    for url in refused:
        assert auth_header(url, TOKEN) == {}, url


def test_no_token_means_no_authorization_even_for_huggingface() -> None:
    assert auth_header("https://huggingface.co/x", None) == {}
    assert auth_header("https://huggingface.co/x", "") == {}


def test_redirect_to_another_port_drops_authorization(site: _Site) -> None:
    other = _Site()
    try:
        other.routes["/file"] = (200, {}, b"payload")
        site.routes["/go"] = (302, {"Location": other.base + "/file"}, b"")
        headers = {"Authorization": f"Bearer {TOKEN}", "User-Agent": USER_AGENT}
        with _fetch(site.base + "/go", headers) as response:
            assert response.read() == b"payload"
        assert site.seen[0]["authorization"] == f"Bearer {TOKEN}"
        assert "authorization" not in other.seen[0]
        assert other.seen[0]["user-agent"] == USER_AGENT
    finally:
        other.close()


def test_redirect_to_another_host_drops_authorization(site: _Site) -> None:
    other = _Site()
    try:
        other.routes["/file"] = (200, {}, b"payload")
        site.routes["/go"] = (302, {"Location": f"http://localhost:{other.port}/file"}, b"")
        with _fetch(site.base + "/go", {"Authorization": f"Bearer {TOKEN}"}) as response:
            assert response.read() == b"payload"
        assert "authorization" not in other.seen[0]
    finally:
        other.close()


def test_same_origin_redirect_keeps_authorization(site: _Site) -> None:
    site.routes["/go"] = (302, {"Location": site.base + "/final"}, b"")
    site.routes["/final"] = (200, {}, b"payload")
    with _fetch(site.base + "/go", {"Authorization": f"Bearer {TOKEN}"}) as response:
        assert response.read() == b"payload"
    assert [seen.get("authorization") for seen in site.seen] == [f"Bearer {TOKEN}"] * 2


# --- A refusal is one attempt, explained in plain words.


@pytest.mark.parametrize("code", [401, 403])
def test_refusal_is_not_retried_and_names_the_host(
    site: _Site, tmp_path: Path, no_sleep: list[float], code: int
) -> None:
    site.routes[MODEL_PATH] = (code, {}, b"nope")
    part = tmp_path / "model.part"
    access = Access("pkg", None)
    with pytest.raises(FacetError) as excinfo:
        download_model(part, site.base + MODEL_PATH, _model(site.base + MODEL_PATH), access)
    error = excinfo.value
    assert error.code == "download_failed"
    assert error.message == f"127.0.0.1 refused the download (HTTP {code}) for flux"
    assert len(site.seen) == 1
    assert no_sleep == []
    assert not part.exists()


HINT_CASES = [
    (
        TERMS,
        False,
        f"Accept the licence at {TERMS}, then store your Hugging Face access token "
        "with `facet auth login pkg`",
    ),
    (
        TERMS,
        True,
        "The token was refused: check that it is a read token and that its account "
        f"accepted the licence at {TERMS}",
    ),
    ("", False, "Store your Hugging Face access token with `facet auth login pkg`"),
    (
        "",
        True,
        "The token was refused: check that it is a read token and that its account "
        "accepted the model's licence",
    ),
]


@pytest.mark.parametrize(("terms_url", "sent", "hint"), HINT_CASES)
def test_refusal_hint_depends_on_terms_and_token(
    site: _Site,
    tmp_path: Path,
    no_sleep: list[float],
    monkeypatch: pytest.MonkeyPatch,
    terms_url: str,
    sent: bool,
    hint: str,
) -> None:
    _patch_header(monkeypatch)
    site.routes[MODEL_PATH] = (401, {}, b"")
    access = Access("pkg", TOKEN if sent else None)
    url = site.base + MODEL_PATH
    with pytest.raises(FacetError) as excinfo:
        download_model(tmp_path / "m.part", url, _model(url, terms_url), access)
    assert excinfo.value.hint == hint
    assert len(site.seen) == 1
    assert ("authorization" in site.seen[0]) is sent


def test_token_is_absent_from_the_refusal(
    site: _Site, tmp_path: Path, no_sleep: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_header(monkeypatch)
    site.routes[MODEL_PATH] = (403, {"X-Echo": TOKEN}, TOKEN.encode())
    url = site.base + MODEL_PATH
    with pytest.raises(FacetError) as excinfo:
        download_model(tmp_path / "m.part", url, _model(url), Access("pkg", TOKEN))
    error = excinfo.value
    rendered = json.dumps({"message": error.message, "hint": error.hint, "details": error.details})
    assert TOKEN not in rendered
    assert TOKEN not in str(error)
    assert error.details == {"host": "127.0.0.1", "status": 403, "model": "flux"}


def test_server_error_still_retries_three_times(
    site: _Site, tmp_path: Path, no_sleep: list[float]
) -> None:
    site.routes[MODEL_PATH] = (500, {}, b"boom")
    url = site.base + MODEL_PATH
    with pytest.raises(FacetError) as excinfo:
        download_model(tmp_path / "m.part", url, _model(url), Access("pkg", None))
    assert len(site.seen) == env_download.ATTEMPTS
    assert no_sleep == [2.0, 8.0]
    assert excinfo.value.code == "download_failed"
    assert excinfo.value.message.startswith("download failed after 3 attempts: HTTP Error 500")


def test_token_is_masked_in_generic_failure(
    site: _Site, tmp_path: Path, no_sleep: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_header(monkeypatch)
    site.routes[MODEL_PATH] = (500, {"X-Echo": TOKEN}, b"")
    url = site.base + MODEL_PATH
    with pytest.raises(FacetError) as excinfo:
        download_model(tmp_path / "m.part", url, _model(url), Access("pkg", TOKEN))
    assert TOKEN not in str(excinfo.value.details)
    assert TOKEN not in excinfo.value.message


# --- Masking.


@pytest.mark.parametrize(
    ("text", "token", "expected"),
    [
        ("token abcdefghij here", "abcdefghij", "token *** here"),
        ("xabcdefgy", "abcdefghij", "x***y"),
        ("zabcdefz", "abcdefghij", "z***z"),
        ("abcdefg", "abcdefg", "***"),
        ("no secret here", "abcdefghij", "no secret here"),
        ("ab cd", "abcde", "ab cd"),
        ("abc abcd", "abc", "*** ***d"),
        ("keep this", "", "keep this"),
        ("keep this", None, "keep this"),
    ],
)
def test_mask_token(text: str, token: str | None, expected: str) -> None:
    assert mask_token(text, token) == expected


def test_mask_token_never_leaves_a_run_of_six() -> None:
    masked = mask_token(f"<{TOKEN}>", TOKEN)
    assert masked == "<***>"
    for start in range(len(TOKEN) - 5):
        assert TOKEN[start : start + 6] not in masked


# --- Reading the stored token.


def test_read_token_is_none_for_a_package_that_does_not_declare_it(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    def vault_must_not_open(*_args: object) -> dict[str, str]:
        raise AssertionError("the vault was read")

    monkeypatch.setattr(secrets, "env_for", vault_must_not_open)
    assert read_token(home, _package("app-password")) is None


def test_read_token_is_none_until_a_value_is_stored(home: Home) -> None:
    assert read_token(home, _package("huggingface-token")) is None


def test_read_token_returns_the_stored_value_stripped(home: Home) -> None:
    package = _package("huggingface-token")
    secrets.set_value(home, package, "huggingface-token", f"  {TOKEN}  ")
    assert read_token(home, package) == TOKEN


def test_read_token_treats_a_blank_value_as_no_token(home: Home) -> None:
    package = _package("huggingface-token")
    secrets.set_value(home, package, "huggingface-token", "   ")
    assert read_token(home, package) is None


def test_pull_hands_the_stored_token_to_the_model_download(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = b"weights"
    digest = hashlib.sha256(body).hexdigest()
    package = _package("huggingface-token")
    package = replace(
        package,
        models=(
            replace(
                _model("https://huggingface.co/m.bin"),
                requires_acceptance=False,
                bytes=len(body),
                sha256=digest,
            ),
        ),
    )
    secrets.set_value(home, package, "huggingface-token", TOKEN)
    home.tmp_dir.mkdir(parents=True, exist_ok=True)
    seen: list[Access] = []

    def fake_download(part: Path, url: str, model: Model, access: Access, on_bytes: Any) -> Any:
        seen.append(access)
        part.write_bytes(body)
        return digest, len(body)

    monkeypatch.setattr(env_download, "download_model", fake_download)
    env_module._fetch_models(package, home, verify=False)
    assert seen == [Access("pkg", TOKEN)]


def test_a_dry_run_never_reads_or_sends_the_token(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = b"weights"
    digest = hashlib.sha256(body).hexdigest()
    package = _package("huggingface-token")
    package = replace(
        package,
        models=(
            replace(
                _model("https://huggingface.co/m.bin"),
                requires_acceptance=False,
                bytes=len(body),
                sha256=digest,
            ),
        ),
    )
    secrets.set_value(home, package, "huggingface-token", TOKEN)
    home.tmp_dir.mkdir(parents=True, exist_ok=True)
    seen: list[Access] = []

    def fake_download(part: Path, url: str, model: Model, access: Access, on_bytes: Any) -> Any:
        seen.append(access)
        part.write_bytes(body)
        return digest, len(body)

    def vault_must_not_be_read(*_args: object) -> str | None:
        raise AssertionError("a dry run read the stored token")

    monkeypatch.setattr(env_download, "download_model", fake_download)
    monkeypatch.setattr(env_download, "read_token", vault_must_not_be_read)
    env_module._fetch_models(package, home, verify=False, send_token=False)
    assert seen == [Access("pkg", None)]


def test_a_model_off_huggingface_never_reads_the_vault(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = b"weights"
    digest = hashlib.sha256(body).hexdigest()
    package = _package("huggingface-token")
    package = replace(
        package,
        models=(
            replace(
                _model("https://example.test/m.bin"),
                requires_acceptance=False,
                bytes=len(body),
                sha256=digest,
            ),
        ),
    )
    home.tmp_dir.mkdir(parents=True, exist_ok=True)
    seen: list[Access] = []

    def fake_download(part: Path, url: str, model: Model, access: Access, on_bytes: Any) -> Any:
        seen.append(access)
        part.write_bytes(body)
        return digest, len(body)

    def vault_must_not_be_read(*_args: object) -> str | None:
        raise AssertionError("a non-Hugging Face download read the vault")

    monkeypatch.setattr(env_download, "download_model", fake_download)
    monkeypatch.setattr(env_download, "read_token", vault_must_not_be_read)
    env_module._fetch_models(package, home, verify=False)
    assert seen == [Access("pkg", None)]
