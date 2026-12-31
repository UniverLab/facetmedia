"""The quote of a paid capability: the runner's ``dry-run`` verb, shown before any spend.

A paid capability writes ordinary files but spends the person's own money, so
its run starts with the same dry-run call an outward post makes. The call is
shared with ``run``; what is specific here is the quote itself, the line that
shows it, the question that follows and the refusal when nobody can answer.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import questionary

from facetmedia import post, runner, secrets, theme
from facetmedia.contract import FacetError
from facetmedia.registry_types import Secret
from facetmedia.runner import Invocation, Outcome

if TYPE_CHECKING:
    from facetmedia.run import RunJob

__all__ = ["DryCall", "announce", "ask", "confirmed", "dry_call", "parse_quote", "refuse"]

#: The question a real paid run asks at a terminal; anything but yes cancels.
PAID_PROMPT = "spend this?"


@dataclass(frozen=True)
class DryCall:
    """One ``dry-run`` call: its invocation, its outcome and the secret findings."""

    inv: Invocation
    outcome: Outcome
    missing: tuple[Secret, ...]
    vault_warn: str | None


def dry_call(job: RunJob, temp_dir: Path) -> DryCall:
    """Call the runner's ``dry-run`` verb for this job.

    The runner gets only the secrets that are stored, the names of the ones
    that are not, and never a network of its own: a dry run asks for a quote
    or a preview and sends nothing.
    """
    stored, missing, vault_warn = secrets.dry_run_view(job.home, job.package)
    inv = Invocation(
        job.package,
        job.home,
        job.env_dir,
        temp_dir,
        job.run_id,
        job.timeout_s,
        env_override=stored,
    )
    models = runner.model_paths(job.package, job.home)
    request = runner.with_sources(
        runner.with_missing_secrets(
            runner.make_request(
                post.DRY_RUN_VERB,
                job.capability.id,
                job.inputs,
                temp_dir,
                job.piece_dir,
                models,
            ),
            [secret.name for secret in missing],
        ),
        post.sources(
            job.input_paths,
            job.input_entries,
            piece_dir=job.piece_dir,
            ai_generated=job.ai_generated,
        ),
    )
    outcome = runner.call(inv, post.DRY_RUN_VERB, request)
    return DryCall(inv, outcome, missing, vault_warn)


def parse_quote(result: Mapping[str, object], temp_dir: Path) -> dict[str, object]:
    """The quote: a numeric amount, a currency and the basis it was worked out from."""
    quote = result.get("quote")
    if not isinstance(quote, Mapping):
        raise _protocol(temp_dir, "the dry-run result has no quote object")
    amount = quote.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        raise _protocol(temp_dir, "the quote has no numeric amount")
    currency = quote.get("currency")
    if not isinstance(currency, str) or not currency.strip():
        raise _protocol(temp_dir, "the quote has no currency")
    basis = quote.get("basis")
    if not isinstance(basis, str) or not basis.strip():
        raise _protocol(temp_dir, "the quote has no basis")
    return {"amount": amount, "currency": currency, "basis": basis}


def _protocol(temp_dir: Path, message: str) -> FacetError:
    return FacetError("runner_failed", message, details={"temp": str(temp_dir)})


def announce(quote: Mapping[str, object]) -> None:
    """The quote as one plain line; it says nothing was spent, so only use it before a yes."""
    print(f"quote: {quote['amount']} {quote['currency']} ({quote['basis']}); nothing spent")


def ask(question: str) -> bool:
    """Ask a person at a terminal; only a yes says yes."""
    if theme.styled():
        return bool(questionary.confirm(question, default=False).unsafe_ask())
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        answer = ""
    return answer.strip().lower() == "y"


def confirmed(quoted: Mapping[str, object], *, yes: bool, as_json: bool) -> bool:
    """Show the quote, then ask a person; without a terminal or with --json, refuse.

    ``yes`` is the only thing that skips the question. The quote is shown
    before the question, and before a ``--yes`` spend, unless the output is JSON.
    """
    if not as_json:
        announce(quoted)
    if yes:
        return True
    if as_json or not sys.stdin.isatty():
        raise refuse(quoted)
    return ask(PAID_PROMPT)


def refuse(quote: Mapping[str, object]) -> FacetError:
    """The refusal when a paid run has no yes to go on: nothing was spent."""
    return FacetError(
        "confirmation_required",
        f"a paid run needs an explicit yes to spend {quote['amount']} {quote['currency']}",
        hint="add --yes once the quote is what you meant to pay",
        details={"quote": dict(quote)},
    )
