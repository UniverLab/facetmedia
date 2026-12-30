"""Quiet exit when the reader of stdout has closed the pipe.

``facet list --available | head`` closes stdout after the first lines. That is
normal use, not an internal error: facet stops without a message on stderr and
without an entry in the run log, and exits the way a shell expects a writer
that lost its reader (128 + SIGPIPE).
"""

from __future__ import annotations

import errno
import logging
import signal
import sys
import traceback
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from facetmedia import contract, updates
from facetmedia.contract import FacetError

#: The status a shell reports for a writer killed by SIGPIPE (128 + 13).
BROKEN_PIPE_EXIT: Final[int] = 141


def restore_sigpipe() -> None:
    """Let SIGPIPE end the process, as it does for other Unix filters.

    Python ignores SIGPIPE at start-up, so a write to a closed pipe would raise
    ``BrokenPipeError`` instead. Restoring the default makes the kernel stop the
    process at the first write, with nothing printed. Off the main thread, or on
    a platform without SIGPIPE, the call does nothing.
    """
    sigpipe = getattr(signal, "SIGPIPE", None)
    if sigpipe is None:
        return
    try:
        signal.signal(sigpipe, signal.SIG_DFL)
    except (ValueError, OSError):
        return


def is_broken_pipe(exc: BaseException) -> bool:
    """True for a write that failed because the reader closed the pipe."""
    if isinstance(exc, BrokenPipeError):
        return True
    return isinstance(exc, OSError) and exc.errno == errno.EPIPE


def outer(exc: OSError, as_json: bool) -> int:
    """Handle an OSError that escaped the run: quiet on a broken pipe, else report it."""
    if is_broken_pipe(exc):
        return BROKEN_PIPE_EXIT
    traceback.print_exc(file=sys.stderr)
    fallback = FacetError("internal", "internal error, see stderr", details={"log": "stderr"})
    contract.emit(contract.failure(fallback), as_json)
    return 1


def internal_error(as_json: bool, path: Path) -> int:
    """Report an unexpected verb exception as ``internal`` (exit 1); the log has the traceback."""
    fallback = FacetError(
        "internal",
        f"internal error, see {path}",
        details={"log": str(path)},
    )
    contract.emit(contract.failure(fallback), as_json)
    return 1


def print_notice_quietly(
    notices: Sequence[Mapping[str, object]],
    as_json: bool,
    logger: logging.Logger,
) -> None:
    """Print the update notice; a broken pipe here is silent, any other error is logged."""
    try:
        updates.print_notice(notices, as_json)
    except Exception as exc:
        if is_broken_pipe(exc):
            return
        logger.exception("update notice failed")
