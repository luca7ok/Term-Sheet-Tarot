import argparse
import sqlite3
from collections.abc import Callable, Sequence
from decimal import Decimal, InvalidOperation

from pydantic import TypeAdapter
from qdrant_client.http.exceptions import ApiException

from tarot.llm import LlmClient, LlmError
from tarot.mcp_server.server import Deps, default_deps
from tarot.schemas import RunId, Status
from tarot.slice.cards import card_name
from tarot.slice.explain import origin
from tarot.slice.run import ClauseReading, Deal, run_slice

_RUN_ID: TypeAdapter[str] = TypeAdapter(RunId)
_STATUS_TEXT = {
    Status.ok: "ok",
    Status.missing_evidence: "Not found / Needs review",
    Status.conflict_detected: "Conflict",
    Status.needs_review: "Needs manual review",
}


def _run_id(text: str) -> str:
    return _RUN_ID.validate_python(text)


def _amount(text: str) -> Decimal:
    try:
        return Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f"{text!r} is not a number") from error


def _without_control_codes(text: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _lines(reading: ClauseReading) -> list[str]:
    clause, sheet = reading.clause, reading.sheet
    series = _without_control_codes(clause.series or "not stated")
    if source := origin(clause, "series"):
        series += f" ({source})"
    status = _STATUS_TEXT[reading.status]
    lines = [
        f"Clause: {_without_control_codes(clause.clause_id)} | Series: {series} | Status: {status}"
    ]
    quotes = dict(reading.conflict_quotes)
    for conflict in clause.conflicts:
        sides = " | ".join(
            f'{value} "{_without_control_codes(quotes[span])}" [{span.start}:{span.end}]'
            for value, span in conflict.pairs
        )
        lines.append(f"{conflict.attribute}: {sides}. Which value governs?")
    if sheet is not None:
        terms = clause.attributes.model_dump(mode="json", exclude_none=True)
        terms |= {name: "not stated" for name in clause.user_left_out if name != "series"}
        shown = (
            f"{name}={value}" + (f" ({source})" if (source := origin(clause, name)) else "")
            for name, value in terms.items()
        )
        lines.append("Terms: " + ", ".join(shown))
        lines.append(f"Score: {sheet.rule_result.score} | Card: {card_name(sheet.card)}")
        if sheet.payout is not None:
            benchmark = sheet.payout.benchmark_payouts
            paid = ", ".join(
                f"{_without_control_codes(holder)} {amount} (benchmark {benchmark[holder]})"
                for holder, amount in sheet.payout.payouts.items()
            )
            lines.append(f"Payout: {paid}")
    lines += [_without_control_codes(note) for note in reading.notes]
    if reading.paragraph is not None:
        lines.append(
            _without_control_codes(" ".join(claim.text for claim in reading.paragraph.claims))
        )
        if reading.paragraph.is_fallback:
            lines.append("[Auto-verified template fallback]")
    return lines


def main(
    argv: Sequence[str] | None = None,
    *,
    deps_factory: Callable[[], Deps] = default_deps,
    client: LlmClient | None = None,
) -> None:
    p = argparse.ArgumentParser(prog="python -m tarot.slice")
    p.add_argument("--document-id", required=True)
    p.add_argument("--run-id", required=True, type=_run_id)
    p.add_argument("--exit-value", type=_amount)
    p.add_argument("--invested", type=_amount)
    p.add_argument("--ownership", type=_amount, help="fraction from 0 to 1")
    args = p.parse_args(argv)
    amounts = (args.exit_value, args.invested, args.ownership)
    deal = None if None in amounts else Deal(*amounts)
    try:
        deps = deps_factory()
    except (ImportError, OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        raise SystemExit(f"error: cannot start: {error}") from error
    try:
        readings = run_slice(args.document_id, args.run_id, deps, client or LlmClient(), deal=deal)
    except (LlmError, ValueError) as error:
        raise SystemExit(f"error: {error}") from error
    except sqlite3.Error as error:
        raise SystemExit(f"error: database unavailable: {error}") from error
    except ApiException as error:
        raise SystemExit(f"error: search index unavailable: {error}") from error
    print("\n\n".join("\n".join(_lines(r)) for r in readings))


if __name__ == "__main__":
    main()
