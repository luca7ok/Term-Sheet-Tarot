import re
from collections.abc import Callable, Sequence
from typing import Any

from qdrant_client import QdrantClient

from tarot.ingest.index import Embedder
from tarot.llm import LlmClient
from tarot.ontology.clauses import HEADINGS, ClauseType
from tarot.retrieval.search import search
from tarot.schemas import Chunk, ChunkingVariant
from tarot.schemas.extraction import (
    ClauseSpan,
    Evidence,
    ExtractedClause,
    LiquidationPreferenceAttributes,
    StatedSeniority,
)
from tarot.schemas.status import AttributeConflict, Status
from tarot.slice.extract import extract_span

_CLAUSE = ClauseType.liquidation_preference
_FALLBACK_QUERY = "What liquidation preference do the holders of preferred stock receive?"
_FALLBACK_HITS = 5
_SECTION_NUMBER = re.compile(r"(?:section )?(\d+(?:\.\d+)*)", re.IGNORECASE)
_STOCK_SUFFIX = re.compile(r"( (preferred|stock|shares))+$")
_MOST_SPECIFIC_SENIORITY = StatedSeniority.pari_passu_with_preferred
_COMPATIBLE_SENIORITY = {StatedSeniority.senior_to_common, _MOST_SPECIFIC_SENIORITY}


def _names_the_clause(title: str) -> bool:
    return any(term in title.lower() for term in HEADINGS[_CLAUSE])


def _under_a_clause_heading(chunks: Sequence[Chunk]) -> list[Chunk]:
    # the parser gives "2." and "2.1" the same level, so the path of "2.1" can lack its parent
    titles = {title for c in chunks for title in c.section_path}
    numbers = {title: m[1] for title in titles if (m := _SECTION_NUMBER.match(title))}
    parents = tuple(f"{n}." for title, n in numbers.items() if _names_the_clause(title))
    matching = {t for t in titles if _names_the_clause(t) or numbers.get(t, "").startswith(parents)}
    return [c for c in chunks if matching.intersection(c.section_path)]


def _series_key(series: str | None) -> str | None:
    if series is None:
        return None
    return _STOCK_SUFFIX.sub("", " ".join(series.casefold().split()))


def _incompatible(values: set[Any]) -> bool:
    return len(values) > 1 and values != _COMPATIBLE_SENIORITY


def _merge(clauses: list[ExtractedClause], clause_id: str) -> ExtractedClause:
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
    cap_contradicted = cap in values and values.get(participating) is False
    if cap_contradicted:
        for name in (cap, participating):
            del values[name], evidence[name]

    if conflicts:
        status = Status.conflict_detected
    elif cap_contradicted or any(clause.status is Status.needs_review for clause in clauses):
        status = Status.needs_review
    else:
        status = Status.ok
    return ExtractedClause(
        document_id=clauses[0].document_id,
        clause_id=clause_id,
        series=clauses[0].series,
        status=status,
        spans=tuple(span for clause in clauses for span in clause.spans),
        attributes=LiquidationPreferenceAttributes.model_validate(values),
        evidence=evidence,
        conflicts=tuple(conflicts),
    )


def _contradict(one: list[ExtractedClause], other: list[ExtractedClause]) -> bool:
    def stated(clauses: list[ExtractedClause], name: str) -> set[Any]:
        return {getattr(clause.attributes, name) for clause in clauses} - {None}

    return any(
        (ours := stated(one, name))
        and (theirs := stated(other, name))
        and _incompatible(ours | theirs)
        for name in LiquidationPreferenceAttributes.model_fields
    )


def _series_contradicting_unnamed(groups: dict[str | None, list[ExtractedClause]]) -> set[str]:
    unnamed = groups.get(None, [])
    return {key for key, group in groups.items() if key and _contradict(unnamed, group)}


def _merge_and_flag_contradictions(
    groups: dict[str | None, list[ExtractedClause]], base_id: str
) -> tuple[ExtractedClause, ...]:
    contradicting = _series_contradicting_unnamed(groups)
    to_review = contradicting | {None} if contradicting else set()

    def merged(number: int, key: str | None) -> ExtractedClause:
        clause = _merge(groups[key], f"{base_id}/{number}")
        if key in to_review and clause.status is Status.ok:
            return clause.model_copy(update={"status": Status.needs_review})
        return clause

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
    check: Callable[[ExtractedClause], ExtractedClause] = lambda clause: clause,
) -> tuple[ExtractedClause, ...]:
    base_id = f"{document_id}/{_CLAUSE}"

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
                document_text, s, document_id=document_id, clause_id=base_id, client=client
            )
            for s in sorted(spans, key=lambda s: s.start)
        ]
        return [check(c) for c in clauses if c.status is not Status.missing_evidence]

    under_heading = [
        clause_span(str(c.chunk_id), c.span.start, c.span.end, c.text, c.section_path)
        for c in _under_a_clause_heading(chunks)
    ]
    stated = extract_stated(under_heading)
    if not stated:
        limit = _FALLBACK_HITS + len(under_heading)
        hits = search(qdrant, embed, variant, document_id, _FALLBACK_QUERY, limit)
        if chunks and not hits:
            raise ValueError(f"{document_id!r} has chunks but none are in the search index")
        found = [
            clause_span(h.chunk_id, h.span_start, h.span_end, h.text, h.section_path) for h in hits
        ]
        stated = extract_stated([s for s in found if s not in under_heading][:_FALLBACK_HITS])
    if not stated:
        return (
            ExtractedClause(
                document_id=document_id, clause_id=f"{base_id}/1", status=Status.missing_evidence
            ),
        )

    groups: dict[str | None, list[ExtractedClause]] = {}
    for clause in stated:
        groups.setdefault(_series_key(clause.series), []).append(clause)
    return _merge_and_flag_contradictions(groups, base_id)
