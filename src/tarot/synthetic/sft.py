"""Export D4 extraction SFT examples with prompts from W1-03 and checked targets."""

import json
import os
import random
from pathlib import Path
from typing import Any

from tarot.llm import LlmClient
from tarot.ontology.clauses import (
    CLAUSE_ADAPTER,
    AntiDilution,
    AntiDilutionMethod,
    BoardComposition,
    Clause,
    ClauseType,
    DragAlong,
    LiquidationPreference,
    ProtectiveProvisions,
)
from tarot.schemas.extraction import ClauseSpan
from tarot.schemas.status import Status
from tarot.slice.extract import extract_span
from tarot.synthetic.seeds import require_train_seed
from tarot.synthetic.term_sheets import METHOD, THRESHOLD, VETO, make_doc, render

_MULTIPLE_WORDINGS: dict[float, tuple[str, str]] = {
    1: ("1x the original purchase price", "one times the original purchase price"),
    1.5: ("1.5x the original purchase price", "one and a half times the original purchase price"),
    2: ("2x the original purchase price", "two times the original purchase price"),
    3: ("3x the original purchase price", "three times the original purchase price"),
}
_SENIORITY = (
    "The Series A ranks pari passu.",
    "Ranking is pari passu with other preferred.",
)
_OIP_PRICES = (0.5, 0.8, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0)
_ANTI_TAILS = (
    "Pay-to-play applies: non-participating holders lose the protection.",
    "Holders must buy their pro rata share of new rounds on a pay-to-play basis "
    "to keep this right.",
)


class _Recorder(LlmClient):
    def __init__(self, target: dict[str, Any]) -> None:
        self._reply = json.dumps(target)
        self.messages: list[dict[str, str]] | None = None
        self.calls = 0

    def complete_json(self, messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        self.calls += 1
        self.messages = messages
        return self._reply


def _directors(count: int) -> str:
    return f"director{'s' if count > 1 else ''}"


def _and_list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _liquidation(
    rng: random.Random, clause: LiquidationPreference, index: int
) -> tuple[str, dict[str, Any]]:
    variant = index % 6
    include_multiple = variant != 1
    include_participating = variant != 2
    include_seniority = variant != 3
    include_dividends = variant != 4
    include_oip = variant != 5
    target: dict[str, Any] = {}

    def finish(sentence: str) -> str:
        sentences = [sentence]
        if include_seniority:
            seniority = rng.choice(_SENIORITY)
            sentences.append(seniority)
            target["seniority"] = {"value": "pari_passu_with_preferred", "quote": seniority}
        if include_dividends:
            kind = index % 4
            if kind == 0:
                text = rng.choice(
                    (
                        "Dividends are cumulative whether or not declared.",
                        "Dividends accumulate whether or not declared.",
                    )
                )
                value = "cumulative"
            elif kind == 1:
                text = "Dividends declared but unpaid are included."
                value = "declared_unpaid_only"
            elif kind == 2:
                text = "No dividends are included."
                value = "none"
            else:
                text = "Dividends are cumulative whether or not declared."
                value = "cumulative"
            sentences.append(text)
            target["dividends_included"] = {"value": value, "quote": text}
        if include_oip:
            price = rng.choice(_OIP_PRICES)
            text = f"The Original Issue Price per share is ${price:.2f}."
            sentences.append(text)
            target["original_issue_price"] = {"value": float(price), "quote": text}
        body = " ".join(sentences)
        if "Series A" in body:
            target["series"] = "Series A"
        return body

    phrase = rng.choice(_MULTIPLE_WORDINGS[clause.multiple]) if include_multiple else ""
    if include_multiple:
        target["multiple"] = {"value": float(clause.multiple), "quote": phrase}
    if not include_participating:
        return finish(f"On a liquidation, holders first receive {phrase}."), target
    if clause.participating:
        cap = clause.cap
        if cap is None:
            tail = "then participate with the common on an as-converted basis."
            cap_quote = None
        else:
            tail, cap_quote = rng.choice(
                (
                    (
                        f"then participate with the common, capped at {cap:g}x total proceeds.",
                        f"capped at {cap:g}x",
                    ),
                    (
                        f"then participate with the common up to a cap of {cap:g}x.",
                        f"up to a cap of {cap:g}x",
                    ),
                    (
                        "then participate with the common until total proceeds reach "
                        f"a cap of {cap:g}x.",
                        f"a cap of {cap:g}x",
                    ),
                )
            )
        if include_multiple:
            sentence = f"On a liquidation, holders first receive {phrase}, {tail}"
        else:
            sentence = f"On a liquidation, holders {tail}"
        target["participating"] = {
            "value": True,
            "quote": "then participate with the common",
        }
        if cap is not None and cap_quote is not None:
            target["participation_cap_multiple"] = {
                "value": float(cap),
                "quote": cap_quote,
            }
        return finish(sentence), target
    quote = "the Preferred is non-participating"
    target["participating"] = {"value": False, "quote": quote}
    if include_multiple:
        sentence = f"On a liquidation, holders first receive {phrase}, and {quote}."
    else:
        sentence = f"On a liquidation, {quote}."
    return finish(sentence), target


def _anti_dilution(
    rng: random.Random, clause: AntiDilution, index: int
) -> tuple[str, dict[str, Any]]:
    variant = index % 3
    if clause.method is AntiDilutionMethod.none:
        method = rng.choice(
            (
                "The Series A has no anti-dilution protection.",
                "No anti-dilution protection applies.",
            )
        )
    else:
        method = rng.choice(METHOD[clause.method])
    tail = rng.choice(_ANTI_TAILS) if clause.pay_to_play else "Pay-to-play does not apply."
    if variant == 1:
        return tail, {"pay_to_play": {"value": clause.pay_to_play, "quote": tail}}
    target: dict[str, Any] = {"method": {"value": clause.method.value, "quote": method}}
    if variant == 2:
        body = method
    elif clause.pay_to_play:
        body = f"{method} {tail}"
        target["pay_to_play"] = {"value": True, "quote": tail}
    else:
        body = method
    if "Series A" in body:
        target["series"] = "Series A"
    return body, target


def _board(clause: BoardComposition, index: int) -> tuple[str, dict[str, Any]]:
    variant = index % 4
    parts: list[str] = []
    target: dict[str, Any] = {}
    if variant != 1:
        phrase = (
            f"{clause.investor_seats} {_directors(clause.investor_seats)} "
            "elected by the holders of Preferred"
        )
        parts.append(phrase)
        target["investor_seats"] = {"value": clause.investor_seats, "quote": phrase}
    if variant != 2:
        phrase = (
            f"{clause.common_seats} {_directors(clause.common_seats)} "
            "elected by the holders of Common"
        )
        parts.append(phrase)
        target["common_seats"] = {"value": clause.common_seats, "quote": phrase}
    sentences: list[str] = []
    if variant != 3:
        if clause.independent_seats:
            phrase = (
                f"{clause.independent_seats} independent {_directors(clause.independent_seats)}"
            )
            target["independent_seats"] = {"value": clause.independent_seats, "quote": phrase}
            sentences.append(f"The board has {', '.join(parts)}, and {phrase}.")
        else:
            quote = "There are no independent directors."
            target["independent_seats"] = {"value": 0, "quote": quote}
            sentences.extend((f"The board has {', '.join(parts)}.", quote))
    else:
        sentences.append(f"The board has {', '.join(parts)}.")
    return " ".join(sentences), target


def _drag_along(rng: random.Random, clause: DragAlong, index: int) -> tuple[str, dict[str, Any]]:
    variant = index % 3
    carve = (
        " Founder carve-outs apply." if clause.founder_carve_outs else " There are no carve-outs."
    )
    full = render(rng, clause)
    trigger = full.removesuffix(carve)
    carve_quote = carve.strip()
    target: dict[str, Any] = {}
    if variant != 2:
        target["trigger_holders"] = {
            "value": sorted(holder.value for holder in clause.trigger_holders),
            "quote": trigger,
        }
    if variant != 1:
        target["founder_carve_outs"] = {
            "value": clause.founder_carve_outs,
            "quote": carve_quote,
        }
    if variant == 1:
        body = trigger
    elif variant == 2:
        body = carve_quote
    else:
        body = full
    return body, target


def _protective(
    rng: random.Random, clause: ProtectiveProvisions, index: int
) -> tuple[str, dict[str, Any]]:
    variant = index % 3
    matters = _and_list([rng.choice(VETO[matter]) for matter in sorted(clause.veto_matters)])
    vote = rng.choice(THRESHOLD[clause.voting_threshold])
    target: dict[str, Any] = {}
    if variant == 1:
        body = f"Consent of the Preferred is required for {matters}."
        target["veto_matters"] = {
            "value": sorted(matter.value for matter in clause.veto_matters),
            "quote": body,
        }
    elif variant == 2:
        body = f"Consent of {vote} of the Preferred is required."
        target["voting_threshold"] = {"value": clause.voting_threshold.value, "quote": body}
    else:
        body = f"Consent of {vote} of the Preferred is required for {matters}."
        target["veto_matters"] = {
            "value": sorted(matter.value for matter in clause.veto_matters),
            "quote": body,
        }
        target["voting_threshold"] = {"value": clause.voting_threshold.value, "quote": body}
    return body, target


def _clause_example(rng: random.Random, clause: Clause, index: int) -> tuple[str, dict[str, Any]]:
    match clause:
        case LiquidationPreference():
            return _liquidation(rng, clause, index)
        case AntiDilution():
            return _anti_dilution(rng, clause, index)
        case BoardComposition():
            return _board(clause, index)
        case DragAlong():
            return _drag_along(rng, clause, index)
        case ProtectiveProvisions():
            return _protective(rng, clause, index)
    raise TypeError(f"unsupported clause: {type(clause).__name__}")


def _doc_rows(seed: int, index: int) -> list[dict[str, Any]]:
    doc_id, text, labels = make_doc(seed, index)
    rng = random.Random(f"{seed}-{index}-sft")
    pieces: list[str] = []
    spans: list[tuple[ClauseType, ClauseSpan, dict[str, Any]]] = []
    cursor = 0
    length = 0
    for label in labels:
        old_start, old_end = label["span"]["start"], label["span"]["end"]
        ontology = CLAUSE_ADAPTER.validate_python(label["clause"])
        body, target = _clause_example(rng, ontology, index)
        prefix = text[cursor:old_start]
        start = length + len(prefix)
        pieces.extend((prefix, body))
        length = start + len(body)
        spans.append(
            (ontology.clause_type, ClauseSpan(start=start, end=length, chunk_id="sft"), target)
        )
        cursor = old_end
    pieces.append(text[cursor:])
    document = "".join(pieces)
    rows: list[dict[str, Any]] = []
    for clause_type, span, target in spans:
        recorder = _Recorder(target)
        extracted = extract_span(
            document,
            span,
            document_id=doc_id,
            clause_id=f"{doc_id}-{clause_type.value}",
            client=recorder,
            clause_type=clause_type,
        )
        if recorder.calls != 1 or recorder.messages is None or extracted.status is not Status.ok:
            raise ValueError(
                f"{doc_id} {clause_type.value}: expected one ok extraction, got "
                f"{recorder.calls} calls and status {extracted.status.value}"
            )
        rows.append(
            {
                "prompt": recorder.messages,
                "target": target,
                "seed": seed,
                "document_id": doc_id,
                "clause_type": clause_type.value,
            }
        )
    return rows


def _write_atomic(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_bytes(data.encode())
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def export_sft(n: int, seed: int, out: str | Path) -> int:
    require_train_seed(seed)
    rows = [row for index in range(n) for row in _doc_rows(seed, index)]
    data = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
    _write_atomic(Path(out), data)
    return len(rows)
