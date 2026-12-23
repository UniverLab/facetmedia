"""Tests for the autouse outbound-network guard in ``tests/conftest.py``."""

from __future__ import annotations

import ipaddress
import socket

import pytest

from tests.conftest import _is_local_host

EXTERNAL_IP = "203.0.113.1"
EXTERNAL_PORT = 443
EXTERNAL_HOST = "github.com"


def test_connect_blocks_external_ip() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(AssertionError, match=EXTERNAL_IP),
    ):
        sock.connect((EXTERNAL_IP, EXTERNAL_PORT))


def test_connect_ex_blocks_external_ip() -> None:
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(AssertionError, match=EXTERNAL_IP),
    ):
        sock.connect_ex((EXTERNAL_IP, EXTERNAL_PORT))


def test_getaddrinfo_blocks_external_host() -> None:
    with pytest.raises(AssertionError, match=EXTERNAL_HOST):
        socket.getaddrinfo(EXTERNAL_HOST, EXTERNAL_PORT)


def test_loopback_connect_and_connect_ex_succeed() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(2)
        addr = listener.getsockname()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.connect(addr)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client_ex:
            assert client_ex.connect_ex(addr) == 0


@pytest.mark.parametrize(
    ("host", "allow_empty", "expected"),
    [
        ("::1", False, True),
        ("localhost", False, True),
        (None, True, True),
        (None, False, False),
        ("", True, True),
        ("", False, False),
        (str(ipaddress.IPv4Address(0)), False, False),
        (b"127.0.0.1", False, True),
    ],
)
def test_is_local_host_cases(host: object, allow_empty: bool, expected: bool) -> None:
    assert _is_local_host(host, allow_empty=allow_empty) is expected
