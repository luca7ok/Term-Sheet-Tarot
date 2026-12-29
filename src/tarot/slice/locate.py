import re
from collections.abc import Callable, Sequence
from typing import Any

from pydantic import ValidationError
from qdrant_client import QdrantClient

from tarot.ingest.index import Embedder
from tarot.llm import LlmClient
from tarot.ontology.clauses import HEADINGS, ClauseType
from tarot.retrieval.search import search
from tarot.schemas import Chunk, ChunkingVariant
from tarot.schemas.extraction import (
    ATTRIBUTES,
    ClauseSpan,
    Evidence,
    ExtractedClause,
    ExtractedType,
    StatedSeniority,
    attributes_to_review,
    held_for_review,
)
from tarot.schemas.status import AttributeConflict, Status
from tarot.slice.extract import extract_span
from tarot.slice.verify import _SERIES, _normalize

_FALLBACK_QUERIES: dict[ClauseType, str] = {
    ClauseType.liquidation_preference: (
        "What liquidation preference do the holders of preferred stock receive?"
    ),
    ClauseType.anti_dilution: (
        "How is the conversion price of the preferred stock adjusted for a dilutive issue?"
    ),
    ClauseType.board_composition: "How many directors does each class of stock elect?",
    ClauseType.drag_along: "Whose approval forces the other holders to join a sale of the company?",
    ClauseType.protective_provisions: (
        "Which actions need the consent of the holders of preferred stock?"
    ),
}
_FALLBACK_HITS = 5
_INVESTOR_SEATS = "investor_seats"
_SECTION_NUMBER = re.compile(r"(?:section )?(\d+(?:\.\d+)*)", re.IGNORECASE)
_STOCK_SUFFIX = re.compile(r"( (preferred|stock|shares))+$")
_MOST_SPECIFIC_SENIORITY = StatedSeniority.pari_passu_with_preferred
_NAMED_SERIES = re.compile(rf"{_SERIES.pattern}(?:(?:,|,? (?:and|or)) [A-Z]{{1,2}}\d*\b(?:-\w+)*)*")
_COMPATIBLE_SENIORITY = {StatedSeniority.senior_to_common, _MOST_SPECIFIC_SENIORITY}


def _names_the_clause(title: str, clause_type: ClauseType) -> bool:
    return any(term in title.lower() for term in HEADINGS[clause_type])


def _under_a_clause_heading(chunks: Sequence[Chunk], clause_type: ClauseType) -> list[Chunk]:
    # the parser gives "2." and "2.1" the same level, so the path of "2.1" can lack its parent
    titles = {title for c in chunks for title in c.section_path}
    numbers = {title: m[1] for title in titles if (m := _SECTION_NUMBER.match(title))}
    named = {title for title in titles if _names_the_clause(title, clause_type)}
    parents = tuple(f"{n}." for title, n in numbers.items() if title in named)
    matching = named | {t for t in titles if numbers.get(t, "").startswith(parents)}
    return [c for c in chunks if matching.intersection(c.section_path)]


def _series_key(series: str | None) -> str | None:
    if series is None:
        return None
    return _STOCK_SUFFIX.sub("", " ".join(series.casefold().split()))


def _incompatible(values: set[Any]) -> bool:
    return len(values) > 1 and values != _COMPATIBLE_SENIORITY


def _merge(clauses: list[ExtractedClause], clause_id: str) -> ExtractedClause:
    model = ATTRIBUTES[clauses[0].clause_type]
    stated: dict[str, list[tuple[Any, Evidence]]] = {}
    for clause in clauses:
        for name, value in clause.attributes.model_dump(exclude_none=True).items():
            stated.setdefault(name, []).append((value, clause.evidence[name]))

    values: dict[str, Any] = {}
    evidence: dict[str, Evidence] = {}
    conflicts: list[AttributeConflict] = []
    for name, found in stated.items():
        if _incompatible({value for value, _ in found}):
            pairs = tuple((value, item.span) for value, item in found)
            conflicts.append(AttributeConflict(attribute=name, pairs=pairs))
        else:
            values[name], evidence[name] = next(
                (pair for pair in found if pair[0] == _MOST_SPECIFIC_SENIORITY), found[0]
            )

    cap, participating = "participation_cap_multiple", "participating"
    to_review = {name for clause in clauses for name in attributes_to_review(clause)}
    if cap in stated and values.get(participating) is False:
        for name in {cap, participating} & values.keys():
            del values[name], evidence[name]
            to_review.add(name)
    try:
        attributes = model.model_validate(values)
    except ValidationError:
        attributes, evidence = model(), {}
        to_review |= values.keys()

    if conflicts:
        status = Status.conflict_detected
    elif to_review:
        status = Status.needs_review
    else:
        status = Status.ok
    return ExtractedClause(
        document_id=clauses[0].document_id,
        clause_id=clause_id,
        clause_type=clauses[0].clause_type,
        series=clauses[0].series,
        status=status,
        spans=tuple(span for clause in clauses for span in clause.spans),
        attributes=attributes,
        evidence=evidence,
        conflicts=tuple(conflicts),
        to_review=tuple(sorted(to_review - {conflict.attribute for conflict in conflicts})),
    )


def _contradictions(
    one: list[ExtractedClause], other: list[ExtractedClause], clause_type: ClauseType
) -> set[str]:
    def stated(clauses: list[ExtractedClause], name: str) -> set[Any]:
        return {getattr(clause.attributes, name) for clause in clauses} - {None}

    return {
        name
        for name in ATTRIBUTES[clause_type].model_fields
        if (ours := stated(one, name))
        and (theirs := stated(other, name))
        and _incompatible(ours | theirs)
    }


def _series_contradicting_unnamed(
    groups: dict[str | None, list[ExtractedClause]], clause_type: ClauseType
) -> dict[str | None, set[str]]:
    unnamed = groups.get(None, [])
    found: dict[str | None, set[str]] = {
        key: names
        for key, group in groups.items()
        if key and (names := _contradictions(unnamed, group, clause_type))
    }
    return found | {None: set().union(*found.values())} if found else {}


def _series_that_elect(clause: ExtractedClause) -> frozenset[str]:
    quote = _normalize(clause.evidence[_INVESTOR_SEATS].quote)
    if re.search(r"\bother\b", quote, re.IGNORECASE):
        return frozenset()
    return frozenset(name.casefold() for name in _NAMED_SERIES.findall(quote))


def _hold_seats_that_may_add_up(
    merged: tuple[ExtractedClause, ...], stated: list[ExtractedClause]
) -> tuple[ExtractedClause, ...]:
    electors = {_series_that_elect(c) for c in stated if _INVESTOR_SEATS in c.evidence}
    counted = sum(_INVESTOR_SEATS in clause.evidence for clause in stated)
    unclear = any(clause.status is Status.needs_review for clause in stated)
    same_series = len(electors) == 1 and frozenset() not in electors
    if len(stated) == 1 or not (unclear or (counted > 1 and not same_series)):
        return merged
    different_series = len(electors) > 1 and frozenset() not in electors

    def held(clause: ExtractedClause) -> ExtractedClause:
        conflicts = tuple(
            conflict
            for conflict in clause.conflicts
            if not (different_series and conflict.attribute == _INVESTOR_SEATS)
        )
        status = Status.conflict_detected if conflicts else Status.needs_review
        in_doubt = attributes_to_review(clause) | {_INVESTOR_SEATS}
        to_review = tuple(sorted(in_doubt - {conflict.attribute for conflict in conflicts}))
        return clause.model_copy(
            update={"status": status, "conflicts": conflicts, "to_review": to_review}
        )

    return tuple(held(clause) for clause in merged)


def _merge_and_flag_contradictions(
    groups: dict[str | None, list[ExtractedClause]], base_id: str, clause_type: ClauseType
) -> tuple[ExtractedClause, ...]:
    to_review = _series_contradicting_unnamed(groups, clause_type)

    def merged(number: int, key: str | None) -> ExtractedClause:
        clause = _merge(groups[key], f"{base_id}/{number}")
        return held_for_review(clause, to_review.get(key, ()))

    return tuple(merged(number, key) for number, key in enumerate(groups, 1))


def extract_document(
    document_text: str,
    chunks: Sequence[Chunk],
    *,
    document_id: str,
    client: LlmClient,
    qdrant: QdrantClient,
    embed: Embedder,
    variant: ChunkingVariant,
    clause_type: ExtractedType = ClauseType.liquidation_preference,
    check: Callable[[ExtractedClause], ExtractedClause] = lambda clause: clause,
) -> tuple[ExtractedClause, ...]:
    base_id = f"{document_id}/{clause_type}"

    def clause_span(
        chunk_id: str, start: int, end: int, text: str, path: Sequence[str]
    ) -> ClauseSpan:
        if document_text[start:end] != text:
            raise ValueError(f"chunk {chunk_id} does not match the document text")
        section = " › ".join(path) or None
        return ClauseSpan(start=start, end=end, chunk_id=chunk_id, section=section)

    def extract_stated(spans: list[ClauseSpan]) -> list[ExtractedClause]:
        clauses = [
            extract_span(
                document_text,
                s,
                document_id=document_id,
                clause_id=base_id,
                client=client,
                clause_type=clause_type,
            )
            for s in sorted(spans, key=lambda s: s.start)
        ]
        return [check(c) for c in clauses if c.status is not Status.missing_evidence]

    under_heading = [
        clause_span(str(c.chunk_id), c.span.start, c.span.end, c.text, c.section_path)
        for c in _under_a_clause_heading(chunks, clause_type)
    ]
    stated = extract_stated(under_heading)
    if not stated:
        limit = _FALLBACK_HITS + len(under_heading)
        query = _FALLBACK_QUERIES[clause_type]
        hits = search(qdrant, embed, variant, document_id, query, limit)
        if chunks and not hits:
            raise ValueError(f"{document_id!r} has chunks but none are in the search index")
        found = [
            clause_span(h.chunk_id, h.span_start, h.span_end, h.text, h.section_path) for h in hits
        ]
        stated = extract_stated([s for s in found if s not in under_heading][:_FALLBACK_HITS])
    if not stated:
        return (
            ExtractedClause(
                document_id=document_id,
                clause_id=f"{base_id}/1",
                clause_type=clause_type,
                status=Status.missing_evidence,
            ),
        )

    groups: dict[str | None, list[ExtractedClause]] = {}
    for clause in stated:
        groups.setdefault(_series_key(clause.series), []).append(clause)
    merged = _merge_and_flag_contradictions(groups, base_id, clause_type)
    if clause_type is ClauseType.board_composition:
        return _hold_seats_that_may_add_up(merged, stated)
    return merged
