"""Vary the D4 training data: reworded synthetic clauses and a few labelled EDGAR clauses.

Offline data preparation only. Claude never runs in the app and never sees an upload. It writes
wording and proposes labels; the W1-03 and W1-12 checks decide which rows are kept.
"""

import csv
import io
import json
import random
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from anthropic import Anthropic, transform_schema
from anthropic.types.messages import MessageBatchIndividualResponse
from anthropic.types.messages.batch_create_params import Request

from tarot.ingest.chunk import chunk
from tarot.ingest.parse import ParsedDocument, parse_file
from tarot.ontology.clauses import ClauseType
from tarot.schemas import ChunkingVariant, DocumentSource, sha256_hex
from tarot.schemas.extraction import ATTRIBUTES, ClauseSpan
from tarot.schemas.status import Status
from tarot.slice.extract import _check, _reply_schema, extract_span
from tarot.slice.locate import _under_a_clause_heading
from tarot.synthetic.seeds import require_train_seed
from tarot.synthetic.sft import _doc_clauses, _Recorder, _write_atomic

REWORD_MODEL = "claude-sonnet-5-6"
LABEL_MODEL = "claude-opus-5-6"
MAX_TOKENS = 16_000
POLL_SECONDS = 60
MAX_PER_FILING_AND_TYPE = 3
SPOT_CHECK_ROWS = 50
SHINGLE_WORDS = 8
# Different companies' filings in G1 share at most 0.55 of their shingles. Amended copies share
# nearly all of them.
MAX_SHARED_TEXT = 0.7
SOURCES = ("synthetic", "reworded", "real")
README = Path("data/training/README.md")
GOLDEN = Path("data/golden")
G3_DOCUMENTS = Path("g3_readings/real_documents.jsonl")
STYLES = (
    "a formal restated certificate of incorporation",
    "a short venture term sheet in plain business English",
    "an investors' rights agreement with long, subordinate clauses",
    "a term sheet written as terse notes, still in full sentences",
    "an older charter with traditional legal phrasing",
    "a modern agreement that puts the main rule first and the detail after it",
)

_COUNTS = re.compile(r"(?<=<!-- counts:start -->\n).*?(?=<!-- counts:end -->)", re.DOTALL)
_PERMISSION = re.compile(r"^Training permission: confirmed\b", re.MULTILINE)
_REWORD_SYSTEM = (
    "You reword one clause of a made-up venture term sheet, to train a narrow extraction model. "
    "Keep the legal meaning exactly the same and change the wording and sentence structure as "
    "much as you can. State every listed fact clearly, in words that stand on their own. Keep "
    "the series name exactly as written. Add no fact: say nothing about the topics listed as not "
    "stated, and no other numbers, parties or rights. In `quotes`, give for each fact the exact "
    "words of your new text that state it, copied character for character."
)

Effort = Literal["low", "medium"]


@dataclass(frozen=True)
class Ask:
    model: str
    effort: Effort
    system: str
    user: str
    schema: dict[str, Any]


@dataclass(frozen=True)
class Reply:
    text: str | None
    problem: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class Source:
    clause_type: ClauseType
    text: str
    target: dict[str, Any]
    seed: int
    document_id: str


@dataclass(frozen=True)
class RealClause:
    clause_type: ClauseType
    text: str
    document_id: str
    document_sha256: str


@dataclass(frozen=True)
class Reserved:
    """The G1 and G3 filings, which training data may never contain."""

    ids: frozenset[str]
    hashes: frozenset[str]
    texts: tuple[frozenset[str], ...] = ()  # the word shingles of each filing

    def refuse(self, document_id: str, text_sha256: str) -> None:
        if document_id in self.ids:
            raise ValueError(f"{document_id} is a G1 or G3 filing, so it cannot be training data")
        if text_sha256 in self.hashes:
            raise ValueError(f"{document_id} has the same text as a G1 or G3 filing")

    def shares_text(self, shingles: frozenset[str]) -> bool:
        """Catches an amended filing, whose text differs only a little from a reserved one."""
        needed = MAX_SHARED_TEXT * len(shingles)
        return bool(shingles) and any(len(shingles & text) >= needed for text in self.texts)


def normalised(text: str) -> str:
    return " ".join(text.split())


def text_hash(text: str) -> str:
    return sha256_hex(normalised(text))


def word_shingles(text: str) -> frozenset[str]:
    """Every run of 8 words, without numbers, because an amendment often renumbers sections."""
    words = re.findall(r"[a-z]+", text.lower())
    starts = range(len(words) - SHINGLE_WORDS + 1)
    return frozenset(" ".join(words[i : i + SHINGLE_WORDS]) for i in starts)


def _filings(folder: Path) -> dict[str, ParsedDocument]:
    files = sorted(f for f in folder.iterdir() if f.suffix in (".htm", ".html", ".txt"))
    return {f.stem: parse_file(f, f.stem, DocumentSource.UPLOAD) for f in files}


def _g3_texts(rows: list[dict[str, str]], folder: Path) -> list[str]:
    filings = _filings(folder)
    texts = []
    for row in rows:
        filing = filings.get(row["document_id"])
        if filing is None or text_hash(filing.text) != row["text_sha256"]:
            raise ValueError(f"{folder} does not hold the reserved text of {row['document_id']}")
        texts.append(filing.text)
    return texts


def load_reserved(golden: Path = GOLDEN, g3_folder: Path | None = None) -> Reserved:
    """Choosing real clauses needs the G3 texts. The export compares ids and text hashes only."""
    g1 = golden / "g1_extraction"
    listed = {i for name in ("pilot.txt", "main.txt") for i in (g1 / name).read_text().split()}
    tasks = [task["data"] for task in json.loads((g1 / "g1.json").read_text(encoding="utf-8"))]
    if not listed or {task["document_id"] for task in tasks} != listed:
        raise ValueError(f"{g1}: g1.json and the id lists do not name the same filings")
    g3_path = golden / G3_DOCUMENTS
    if not g3_path.is_file():
        raise ValueError(f"{g3_path} is missing: reserve the G3 filings first")
    g3 = [json.loads(line) for line in g3_path.read_text(encoding="utf-8").splitlines()]
    if not g3:
        raise ValueError(f"{g3_path} is empty: reserve the G3 filings first")
    return Reserved(
        ids=frozenset(listed | {row["document_id"] for row in g3}),
        hashes=frozenset(
            {text_hash(task["text"]) for task in tasks} | {row["text_sha256"] for row in g3}
        ),
        texts=tuple(
            word_shingles(text)
            for text in [
                *(task["text"] for task in tasks),
                *(_g3_texts(g3, g3_folder) if g3_folder else []),
            ]
        ),
    )


def require_permission(readme: Path = README) -> None:
    if not _PERMISSION.search(readme.read_text(encoding="utf-8")):
        raise ValueError(
            f"{readme} does not record that Anthropic's terms allow this training use, "
            "so Claude may not be called"
        )


def _request(number: int, ask: Ask) -> Request:
    return {
        "custom_id": f"row-{number}",
        "params": {
            "model": ask.model,
            "max_tokens": MAX_TOKENS,
            "system": ask.system,
            "messages": [{"role": "user", "content": ask.user}],
            "output_config": {
                "effort": ask.effort,
                "format": {"type": "json_schema", "schema": transform_schema(ask.schema)},
            },
        },
    }


def _reply(response: MessageBatchIndividualResponse) -> Reply:
    result = response.result
    if result.type != "succeeded":
        return Reply(None, result.type)
    message = result.message
    used = (message.usage.input_tokens, message.usage.output_tokens)
    if message.stop_reason != "end_turn":
        return Reply(None, message.stop_reason or "no_stop_reason", *used)
    text = "".join(block.text for block in message.content if block.type == "text")
    return Reply(text, None, *used) if text else Reply(None, "empty", *used)


def run_batch(
    client: Anthropic, asks: Sequence[Ask], state: Path, sleep: Callable[[float], None] = time.sleep
) -> list[Reply]:
    """One reply per ask, in order. The state file lets a second run reuse a batch already paid."""
    if not asks:
        return []
    requests = [_request(number, ask) for number, ask in enumerate(asks)]
    fingerprint = sha256_hex(json.dumps(requests, sort_keys=True))
    if state.exists():
        saved = json.loads(state.read_text(encoding="utf-8"))
        if saved["fingerprint"] != fingerprint:
            raise ValueError(f"{state} belongs to a batch with other requests; use another --out")
        batch_id = saved["batch_id"]
    else:
        batch_id = client.messages.batches.create(requests=requests).id
        _write_atomic(state, json.dumps({"batch_id": batch_id, "fingerprint": fingerprint}))
    while client.messages.batches.retrieve(batch_id).processing_status != "ended":
        sleep(POLL_SECONDS)
    replies = {r.custom_id: _reply(r) for r in client.messages.batches.results(batch_id)}
    return [replies.get(f"row-{n}", Reply(None, "no_result")) for n in range(len(asks))]


def _prompt(clause_type: ClauseType, text: str) -> list[dict[str, str]]:
    recorder = _Recorder({})
    _extract(clause_type, text, recorder)
    if recorder.messages is None:
        raise ValueError("extraction sent no prompt")
    return recorder.messages


def _extract(clause_type: ClauseType, text: str, recorder: _Recorder) -> Status:
    span = ClauseSpan(start=0, end=len(text), chunk_id="sft")
    return extract_span(
        text, span, document_id="sft", clause_id="sft", client=recorder, clause_type=clause_type
    ).status


def _passes_checks(clause_type: ClauseType, text: str, target: dict[str, Any]) -> bool:
    """The W1-03 and W1-12 checks accept every value and quote at the first attempt."""
    recorder = _Recorder(target)
    return _extract(clause_type, text, recorder) is Status.ok and recorder.calls == 1


def _json_object(raw: str) -> dict[str, Any] | None:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def reword_sources(n: int, seed: int) -> dict[ClauseType, list[Source]]:
    require_train_seed(seed)
    found: dict[ClauseType, dict[str, Source]] = {}
    for index in range(n):
        document_id, document, clauses = _doc_clauses(seed, index)
        for clause_type, span, target in clauses:
            text = document[span.start : span.end]
            source = Source(clause_type, text, target, seed, document_id)
            found.setdefault(clause_type, {}).setdefault(text, source)
    return {clause_type: list(unique.values()) for clause_type, unique in found.items()}


def pick_rewordings(
    sources: dict[ClauseType, list[Source]], per_type: int, seed: int
) -> list[tuple[Source, str]]:
    """Cycle through the clauses of each type, with another style on every round."""
    picked = []
    for clause_type in sorted(sources):
        unique = sources[clause_type].copy()
        random.Random(f"{seed}-{clause_type.value}-reword").shuffle(unique)
        size = len(unique)
        for k in range(min(per_type, size * len(STYLES))):
            picked.append((unique[k % size], STYLES[(k % size + k // size) % len(STYLES)]))
    return picked


def _facts(target: dict[str, Any]) -> dict[str, Any]:
    return {name: item for name, item in target.items() if name != "series"}


def reword_ask(source: Source, style: str) -> Ask:
    facts = _facts(source.target)
    known = {"series", *ATTRIBUTES[source.clause_type].model_fields}
    request = {
        "clause": source.text,
        "facts": facts,
        "series": source.target.get("series"),
        "not_stated": sorted(known - source.target.keys()),
        "style": style,
    }
    quotes = {
        "type": "object",
        "properties": {name: {"type": "string"} for name in facts},
        "required": list(facts),
        "additionalProperties": False,
    }
    schema = {
        "type": "object",
        "properties": {"text": {"type": "string"}, "quotes": quotes},
        "required": ["text", "quotes"],
        "additionalProperties": False,
    }
    return Ask(REWORD_MODEL, "low", _REWORD_SYSTEM, json.dumps(request, sort_keys=True), schema)


def read_ask(clause_type: ClauseType, text: str, model: str, effort: Effort) -> Ask:
    system, user = _prompt(clause_type, text)
    schema = _reply_schema(ATTRIBUTES[clause_type])
    return Ask(model, effort, system["content"], user["content"], schema)


def reworded_row(source: Source, raw: str) -> dict[str, Any] | str:
    """The checked training row, or the reason for dropping the rewording."""
    reply = _json_object(raw)
    if reply is None or not isinstance(reply.get("text"), str) or not reply["text"].strip():
        return "invalid_reply"
    text, quotes = reply["text"].strip(), reply.get("quotes")
    facts = _facts(source.target)
    if not isinstance(quotes, dict) or quotes.keys() != facts.keys():
        return "other_attributes"
    if normalised(text) == normalised(source.text):
        return "unchanged"
    # The values are ours. Only the quotes come from the model.
    target = {name: {"value": item["value"], "quote": quotes[name]} for name, item in facts.items()}
    if "series" in source.target:
        target["series"] = source.target["series"]
    if not _passes_checks(source.clause_type, text, target):
        return "failed_checks"
    return {
        "prompt": _prompt(source.clause_type, text),
        "target": target,
        "seed": source.seed,
        "document_id": source.document_id,
        "clause_type": source.clause_type.value,
        "source": "reworded",
    }


def adds_a_fact(clause_type: ClauseType, text: str, target: dict[str, Any], raw: str) -> bool:
    """A blind reading claims an attribute that the target leaves null, or cannot be read."""
    span = ClauseSpan(start=0, end=len(text), chunk_id="sft")
    claimed = _check(raw, text, span, ATTRIBUTES[clause_type]).supplied_names
    return _json_object(raw) is None or not claimed <= target.keys()


def _lines(rows: Iterable[dict[str, Any]]) -> str:
    return "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)


def _write_stage(
    out: Path,
    rows: list[dict[str, Any]],
    model: str,
    asked: int,
    rejected: Counter[str],
    replies: Iterable[Reply],
) -> None:
    replies = list(replies)
    report = {
        "model": model,
        "asked": asked,
        "rejected": dict(sorted(rejected.items())),
        "input_tokens": sum(r.input_tokens for r in replies),
        "output_tokens": sum(r.output_tokens for r in replies),
    }
    _write_atomic(out, _lines(rows))
    _write_atomic(_report_path(out), json.dumps(report, sort_keys=True, indent=2) + "\n")


def _report_path(out: Path) -> Path:
    return out.with_suffix(".report.json")


def reword(client: Anthropic, n: int, seed: int, per_type: int, out: Path) -> Counter[str]:
    """Write the reworded rows that pass every check. Returns the dropped ones, by reason."""
    sources = reword_sources(n, seed)
    picked = pick_rewordings(sources, per_type, seed)
    replies = run_batch(client, [reword_ask(*p) for p in picked], out.with_suffix(".batch.json"))
    rejected: Counter[str] = Counter()
    seen = {(s.clause_type, normalised(s.text)) for unique in sources.values() for s in unique}
    checked: list[tuple[ClauseType, str, dict[str, Any]]] = []
    for (source, _), reply in zip(picked, replies, strict=True):
        if reply.text is None:
            rejected[reply.problem or "no_result"] += 1
            continue
        row = reworded_row(source, reply.text)
        if isinstance(row, str):
            rejected[row] += 1
            continue
        text = json.loads(reply.text)["text"].strip()
        key = (source.clause_type, normalised(text))
        if key in seen:
            rejected["duplicate"] += 1
            continue
        seen.add(key)
        checked.append((source.clause_type, text, row))
    readings = run_batch(
        client,
        [read_ask(clause_type, text, REWORD_MODEL, "low") for clause_type, text, _ in checked],
        out.with_suffix(".reading.batch.json"),
    )
    rows = []
    for (clause_type, text, row), reading in zip(checked, readings, strict=True):
        if reading.text is None:
            rejected[f"reading_{reading.problem}"] += 1
        elif adds_a_fact(clause_type, text, row["target"], reading.text):
            rejected["added_fact"] += 1
        else:
            rows.append(row)
    _write_stage(out, rows, REWORD_MODEL, len(picked), rejected, [*replies, *readings])
    return rejected


def real_clauses(
    raw_dir: Path,
    reserved: Reserved,
    count_tokens: Callable[[str], int],
    is_flagged: Callable[[str], bool],
    per_type: int,
    seed: int,
) -> tuple[list[RealClause], Counter[str]]:
    """Clauses under a matching heading, cut as the app cuts them. Any reserved filing stops it."""
    documents = []
    for document_id, parsed in _filings(raw_dir).items():
        digest = text_hash(parsed.text)
        reserved.refuse(document_id, digest)
        documents.append((parsed, digest))
    dropped: Counter[str] = Counter()
    found: dict[ClauseType, list[RealClause]] = {t: [] for t in ClauseType}
    seen: set[tuple[ClauseType, str]] = set()
    rng = random.Random(f"{seed}-real")
    for parsed, digest in documents:
        if reserved.shares_text(word_shingles(parsed.text)):
            dropped["amended_reserved_filing"] += 1
            continue
        if is_flagged(parsed.text):
            dropped["flagged_filing"] += 1
            continue
        chunks = chunk(parsed, ChunkingVariant.C2, count_tokens)
        for clause_type in ClauseType:
            usable = []
            for piece in _under_a_clause_heading(chunks, clause_type):
                text = normalised(piece.text)
                shingles = word_shingles(text)
                if not shingles:
                    dropped["too_short"] += 1
                elif reserved.shares_text(shingles):
                    dropped["text_in_reserved_filing"] += 1
                elif (clause_type, text) not in seen:
                    seen.add((clause_type, text))
                    usable.append(
                        RealClause(clause_type, piece.text, parsed.document.document_id, digest)
                    )
            found[clause_type] += rng.sample(usable, min(len(usable), MAX_PER_FILING_AND_TYPE))
    clauses = []
    for clause_type in ClauseType:
        pool = found[clause_type]
        clauses += rng.sample(pool, min(len(pool), per_type))
    return clauses, dropped


def real_row(clause: RealClause, raw: str) -> dict[str, Any] | str:
    reply = _json_object(raw)
    if reply is None:
        return "invalid_reply"
    target = {name: item for name, item in reply.items() if item is not None}
    if not _facts(target):
        return "nothing_stated"
    if not _passes_checks(clause.clause_type, clause.text, target):
        return "failed_checks"
    return {
        "prompt": _prompt(clause.clause_type, clause.text),
        "target": target,
        "seed": None,
        "document_id": clause.document_id,
        "document_sha256": clause.document_sha256,
        "clause_type": clause.clause_type.value,
        "source": "real",
    }


def _spot_check(rows: list[tuple[RealClause, dict[str, Any]]], seed: int) -> str:
    sample = random.Random(f"{seed}-spot").sample(rows, min(len(rows), SPOT_CHECK_ROWS))
    sheet = io.StringIO()
    writer = csv.writer(sheet, lineterminator="\n")
    writer.writerow(["document_id", "clause_type", "text", "label", "correct", "comment"])
    for clause, row in sample:
        label = json.dumps(row["target"], sort_keys=True, indent=1)
        writer.writerow([clause.document_id, clause.clause_type.value, clause.text, label, "", ""])
    return sheet.getvalue()


def label_real(
    client: Anthropic,
    raw_dir: Path,
    reserved: Reserved,
    count_tokens: Callable[[str], int],
    is_flagged: Callable[[str], bool],
    per_type: int,
    seed: int,
    out: Path,
) -> Counter[str]:
    """Write the labelled real clauses that pass the checks, and a sample for a person to check."""
    clauses, rejected = real_clauses(raw_dir, reserved, count_tokens, is_flagged, per_type, seed)
    asks = [read_ask(c.clause_type, c.text, LABEL_MODEL, "medium") for c in clauses]
    replies = run_batch(client, asks, out.with_suffix(".batch.json"))
    kept: list[tuple[RealClause, dict[str, Any]]] = []
    for clause, reply in zip(clauses, replies, strict=True):
        row = reply.problem or "no_result" if reply.text is None else real_row(clause, reply.text)
        if isinstance(row, str):
            rejected[row] += 1
        else:
            kept.append((clause, row))
    _write_stage(out, [row for _, row in kept], LABEL_MODEL, len(clauses), rejected, replies)
    _write_atomic(out.with_suffix(".spot_check.csv"), _spot_check(kept, seed))
    return rejected


def _read_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _guard(row: dict[str, Any], reserved: Reserved) -> None:
    source, document_id, seed = row.get("source"), row.get("document_id"), row.get("seed")
    if source not in SOURCES:
        raise ValueError(f"{document_id}: unknown source {source!r}")
    if not document_id:
        raise ValueError(f"a {source} row has no document id")
    if source == "real":
        if seed is not None or not row.get("document_sha256"):
            raise ValueError(f"{document_id}: a real row needs a text hash and no seed")
        reserved.refuse(document_id, row["document_sha256"])
    elif type(seed) is not int:
        raise ValueError(f"{document_id}: a {source} row needs a seed")
    else:
        require_train_seed(seed)


def _counts(data: bytes, reports: dict[str, dict[str, Any]]) -> str:
    rows = [json.loads(line) for line in data.decode().splitlines()]
    by_type = Counter((row["clause_type"], row["source"]) for row in rows)
    totals = Counter(row["source"] for row in rows)
    lines = [
        f"File SHA-256: `{sha256_hex(data)}`",
        "",
        "| Clause type | Synthetic | Reworded | Real |",
        "| --- | --- | --- | --- |",
    ]
    for clause_type in ClauseType:
        cells = " | ".join(str(by_type[clause_type.value, source]) for source in SOURCES)
        lines.append(f"| {clause_type.value} | {cells} |")
    lines.append(f"| **Total** | {' | '.join(str(totals[source]) for source in SOURCES)} |")
    for name, report in reports.items():
        dropped = ", ".join(f"{k} {v}" for k, v in report["rejected"].items()) or "none"
        lines += [
            "",
            f"**{name.capitalize()}:** model `{report['model']}`, {report['asked']} clauses sent. "
            f"Dropped: {dropped}.",
        ]
    used = sorted({row["document_id"] for row in rows if row["source"] == "real"})
    lines += ["", "Real filings used:", "", *(f"- `{i}`" for i in used or ["none"])]
    return "\n".join(lines) + "\n"


def _readme_block(readme: Path) -> tuple[str, str]:
    text = readme.read_text(encoding="utf-8")
    block = _COUNTS.search(text)
    if block is None:
        raise ValueError(f"{readme} has no counts block")
    return text, block[0]


def _reports(reworded: Path, real: Path) -> dict[str, dict[str, Any]]:
    paths = {"reworded": reworded, "real": real}
    return {n: json.loads(_report_path(p).read_text(encoding="utf-8")) for n, p in paths.items()}


def export_mixed(
    synthetic: Path, reworded: Path, real: Path, out: Path, reserved: Reserved, readme: Path
) -> int:
    """Join the three sources. Nothing is written unless every row passes the leakage guard."""
    rows = [row | {"source": "synthetic"} for row in _read_rows(synthetic)]
    for path, source in ((reworded, "reworded"), (real, "real")):
        extra = _read_rows(path)
        if any(row.get("source") != source for row in extra):
            raise ValueError(f"{path} may hold only {source} rows")
        rows += extra
    for row in rows:
        _guard(row, reserved)
    data = _lines(rows)
    counts = _counts(data.encode(), _reports(reworded, real))
    text, _ = _readme_block(readme)
    _write_atomic(out, data)
    _write_atomic(readme, _COUNTS.sub(lambda _: counts, text))
    return len(rows)


def check_readme(reworded: Path, real: Path, out: Path, readme: Path) -> None:
    _, written = _readme_block(readme)
    if written != _counts(out.read_bytes(), _reports(reworded, real)):
        raise ValueError(f"the counts in {readme} do not match {out}")
