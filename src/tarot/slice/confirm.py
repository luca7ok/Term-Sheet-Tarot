from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from tarot.schemas.extraction import ATTRIBUTES, Evidence, ExtractedClause, attributes_to_review
from tarot.schemas.span import Span
from tarot.schemas.status import AttributeValue, Status
from tarot.slice.rules import REQUIRED

Choice = tuple[str, AttributeValue | None]
SERIES = "series"
_PARTICIPATING = "participating"
_CAP = "participation_cap_multiple"
_DECIDED_TOGETHER = {_PARTICIPATING, _CAP}


class ChoiceRejected(ValueError):
    pass


def _checked_value(clause: ExtractedClause, name: str, value: AttributeValue | None) -> Any:
    model = ATTRIBUTES[clause.clause_type]
    if name == SERIES:
        if value is not None and not (isinstance(value, str) and value.strip()):
            raise ChoiceRejected("series must be a name")
        return value
    if name not in model.model_fields:
        raise ChoiceRejected(f"a {clause.clause_type} clause has no such attribute")
    if value is None:
        if name in REQUIRED[clause.clause_type]:
            raise ChoiceRejected(f"{name} is needed for a score and cannot be left out")
        return None
    try:
        return getattr(model.model_validate({name: value}), name)
    except ValidationError as error:
        raise ChoiceRejected(f"{name}: {error.errors()[0]['msg']}") from error


def _quoted(clause: ExtractedClause, name: str, value: Any, document_text: str) -> Evidence | None:
    if name in clause.evidence and getattr(clause.attributes, name) == value:
        return clause.evidence[name]
    spans: list[Span] = [
        span
        for conflict in clause.conflicts
        if conflict.attribute == name
        for found, span in conflict.pairs
        if found == value
    ]
    if not spans:
        return None
    return Evidence(quote=document_text[spans[0].start : spans[0].end], span=spans[0])


def settle(
    original: ExtractedClause, choices: Iterable[Choice], document_text: str
) -> ExtractedClause:
    required = REQUIRED[original.clause_type]
    lacks_a_value = any(getattr(original.attributes, name) is None for name in required)
    if original.status is Status.ok and not lacks_a_value:
        raise ChoiceRejected("the clause is already ok, there is nothing to confirm")
    doubtful = attributes_to_review(original)
    in_doubt = doubtful | {conflict.attribute for conflict in original.conflicts}
    if in_doubt & _DECIDED_TOGETHER:
        in_doubt |= _DECIDED_TOGETHER
    chosen: dict[str, Any] = {}
    for name, value in choices:
        checked = _checked_value(original, name, value)
        stated = original.series if name == SERIES else getattr(original.attributes, name)
        if name not in in_doubt and stated is not None:
            raise ChoiceRejected(f"{name} is not in doubt")
        chosen[name] = checked

    values = original.attributes.model_dump(exclude_none=True)
    evidence = dict(original.evidence)
    if chosen.get(_PARTICIPATING) is False and _CAP in values and _CAP not in chosen:
        del values[_CAP], evidence[_CAP]
        doubtful.add(_CAP)
    supplied, confirmed = set(), set()
    for name, value in chosen.items():
        values.pop(name, None)
        evidence.pop(name, None)
        if value is None:
            continue
        if name == SERIES:
            supplied.add(name)
            continue
        values[name] = value
        if quoted := _quoted(original, name, value, document_text):
            evidence[name] = quoted
            confirmed.add(name)
        else:
            supplied.add(name)
    try:
        attributes = ATTRIBUTES[original.clause_type].model_validate(values)
    except ValidationError as error:
        raise ChoiceRejected(error.errors()[0]["msg"]) from error

    conflicts = tuple(c for c in original.conflicts if c.attribute not in chosen)
    missing = {name for name in required if name not in values}
    conflicting = {conflict.attribute for conflict in conflicts}
    to_review = ((doubtful - chosen.keys()) | missing) - conflicting
    if conflicts:
        status = Status.conflict_detected
    elif not to_review:
        status = Status.ok
    elif original.status is Status.missing_evidence:
        status = Status.missing_evidence
    else:
        status = Status.needs_review
    return ExtractedClause(
        document_id=original.document_id,
        clause_id=original.clause_id,
        clause_type=original.clause_type,
        series=chosen.get(SERIES, original.series),
        status=status,
        spans=original.spans,
        attributes=attributes,
        evidence=evidence,
        conflicts=conflicts,
        confidence=original.confidence,
        to_review=tuple(sorted(to_review)),
        user_supplied=tuple(sorted(supplied)),
        user_confirmed=tuple(sorted(confirmed)),
        user_left_out=tuple(sorted(name for name, value in chosen.items() if value is None)),
    )
