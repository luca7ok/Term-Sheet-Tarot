import argparse
import json
import re
from pathlib import Path

from tarot.golden.labelstudio import to_tasks
from tarot.ingest.parse import ParsedDocument, parse_file
from tarot.ontology.clauses import HEADINGS, ClauseType
from tarot.schemas import DocumentSource

MODEL_VERSION = "headings-v1"
LLM_MODEL_VERSION = "g1-llm-v0"
_NUM = re.compile(r"^(?:(?:section|article)\s+(?:[ivxlc]+|\d+(?:\.\d+)*)\b|\d+(?:\.\d+)*)[.:]?\s*")


def _hit(ctype: ClauseType, title: str, body: str) -> bool:
    for p in HEADINGS[ctype]:
        if p == "liquidation" and title != p:  # bare word: only a heading that is just that
            continue
        if p in title and (p != "board of directors" or "elect" in body[:400].lower()):
            return True
    return False


def prelabel(parsed: ParsedDocument) -> list[tuple[int, int, ClauseType]]:
    hs = parsed.headings
    out = []
    for i, h in enumerate(hs):
        stop = next((n.span.start for n in hs[i + 1 :] if n.level <= h.level), len(parsed.text))
        body = parsed.text[h.span.end : stop]
        start = h.span.end + len(body) - len(body.lstrip())
        end = h.span.end + len(body.rstrip())
        if end <= start:
            continue
        title = _NUM.sub("", h.title.lower()).strip(" .:")
        out += [(start, end, t) for t in ClauseType if _hit(t, title, body.lstrip())]
    return sorted(out)


def tasks(docs: list[ParsedDocument]) -> list[dict]:
    out = to_tasks(docs)
    for task, p in zip(out, docs, strict=True):
        result = [
            {
                "id": f"pre{i}",
                "from_name": "label",
                "to_name": "text",
                "type": "labels",
                "value": {"start": s, "end": e, "text": p.text[s:e], "labels": [t.value]},
            }
            for i, (s, e, t) in enumerate(prelabel(p))
        ]
        task["predictions"] = [{"model_version": MODEL_VERSION, "result": result}]
    return out


# Clause-edge snapping for LLM pre-labels. The LLM quoted single wrapped lines, so its spans
# start and end at line edges: mid-sentence, or on a section number or heading (guide rules 2, 3).
_ABBR = {"inc", "co", "corp", "ltd", "no", "nos", "sec", "st", "mr", "ms", "dr", "e.g", "i.e"}
_STOP = re.compile(r"\.[”\"'’)]*(?=\s|$)")  # a period that can end a sentence
_LEAD = re.compile(
    r"(?:(?:section|article)\s+[\w.()\-]+\.?|\(?\d{1,2}(?:\.\d+)*\)?\.?|\([a-z]{1,5}(?:-\d+)?\)|"
    r"\([A-Z0-9]{1,3}\)|[A-Z]\.|-\s*\d+\s*-)\s+",
    re.IGNORECASE,
)
_HEADING = re.compile(r"([A-Z][^.:]{0,199}?)[.:](?=\s)")
_VERB = re.compile(
    r"\b(shall|will|may|must|is|are|be|been|has|have|means?|receive[sd]?|elect|entitled|"
    r"provided|issue[sd]?|pa(?:y|id)|not)\b",
    re.IGNORECASE,
)
_PARA_BREAK = re.compile(r"\n[ \t]*\n\s*")
# a paragraph that is only a page number, e.g. "7" or "- 5 -"
_PAGE_NUM = r"(?:-\s*)?\d{1,3}(?:\s*-)?"
_CONTINUES = re.compile(r"\([a-z0-9]{1,5}(?:-\d+)?\)|[a-z]")  # list item or lowercase carry-on
_MAX_REACH = 1500  # never move an edge further than this; leave the span for the annotator


def _ends_sentence(text: str, dot: int) -> bool:
    """Whether the period at text[dot] ends a sentence, not an abbreviation or an initial."""
    match = re.search(r"[\w.]*$", text[:dot])
    assert match  # the pattern also matches the empty string
    word = match.group(0).lower()
    if re.fullmatch(r"[a-z]", word):  # an initial, unless it names a series: "Series D."
        return bool(re.search(r"\b(?:series|class)\s+\w$", text[:dot], re.IGNORECASE))
    return word not in _ABBR


def _is_page_break(text: str, br: re.Match) -> bool:
    """A paragraph break next to a page-number-only paragraph, which may split a sentence."""
    after = re.match(_PAGE_NUM + r"[ \t]*\n[ \t]*\n", text[br.end() : br.end() + 16])
    before = re.search(
        r"\n[ \t]*\n\s*" + _PAGE_NUM + r"[ \t]*$", text[max(0, br.start() - 16) : br.start()]
    )
    return bool(after or before)


def _breaks(text: str, lo: int, hi: int) -> list[re.Match]:
    return [b for b in _PARA_BREAK.finditer(text, lo, hi) if not _is_page_break(text, b)]


def _mid_start(text: str, s: int) -> bool:
    before = text[:s].rstrip()
    para = re.search(r"\n[ \t]*\n\s*$", text[:s])
    if not before or (para and not _is_page_break(text, para)):  # document or paragraph start
        return False
    if text[s].islower():
        return True
    c = before[-1]
    if c == ".":
        return not _ends_sentence(text, len(before) - 1)
    return c not in ';:)”"'


def _is_heading(text: str, m: re.Match) -> bool:
    """A short title-case phrase with no verb, e.g. 'Series E Liquidation Preference.'"""
    title = m.group(1)
    words = [w for w in re.findall(r"[A-Za-z][\w\-’']*", title) if len(w) > 3]
    capitalised = sum(w[0].isupper() for w in words)
    return (
        len(title.split()) <= 25
        and not _VERB.search(title)
        and (text[m.end(1)] != "." or _ends_sentence(text, m.end(1)))
        and capitalised >= 0.75 * len(words)
    )


def _strip_lead(text: str, s: int, e: int) -> int:
    """Skip section numbers and verbless headings at the start, e.g. '(b) Board. (i) Seats. The'."""
    for _ in range(6):
        if m := _LEAD.match(text, s, e):
            s = m.end()
            continue
        m = _HEADING.match(text, s, e)
        if m and _is_heading(text, m):
            s = m.end()
            while s < e and text[s].isspace():
                s += 1
            continue
        break
    return s


def _extend_end(text: str, e: int) -> int:
    """Move e to the end of its sentence, through list items, but not into a new section."""
    limit = min(len(text), e + _MAX_REACH)
    pos = e
    while pos < limit:
        m = _STOP.search(text, pos, limit)
        br = next(iter(_breaks(text, pos, m.start() if m else limit)), None)
        if br:
            if not _CONTINUES.match(text, br.end()):
                return br.start()
            pos = br.end()
            continue
        if m is None:
            break
        if _ends_sentence(text, m.start()):
            return m.end()
        pos = m.end()
    return e


def snap(text: str, start: int, end: int) -> tuple[int, int]:
    """Widen a span to the clause's sentence edges, then drop a leading number or heading."""
    s, e = start, end
    if _mid_start(text, s):
        lo = max(0, s - _MAX_REACH)
        stops = [m for m in _STOP.finditer(text, lo, s) if _ends_sentence(text, m.start())]
        cuts = [b.end() for b in _breaks(text, lo, s)] + [m.end() for m in stops]
        if cuts:
            s = max(cuts)
    while s < e and text[s].isspace():
        s += 1
    s = _strip_lead(text, s, e)
    if s >= e:
        s = start
    tail = text[:e].rstrip()
    after = text[e:].lstrip()
    if not tail.endswith((".", ".”", '."', ".)")) or after[:1].islower():
        e = _extend_end(text, e)
    return s, len(text[:e].rstrip())


def _snap_doc(text: str, regions: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Snap each region, then undo any widening that would run into a neighbouring region."""
    order = sorted(range(len(regions)), key=lambda i: regions[i][0])
    out = [snap(text, *r) for r in regions]
    for a, b in zip(order, order[1:], strict=False):
        (sa, ea), (sb, eb) = out[a], out[b]
        if ea > sb:
            ea = max(regions[a][1], sb)  # give back a's widening first, then b's
            out[a], out[b] = (sa, ea), (max(sb, ea), eb)
    return [(s, e) if s < e else r for (s, e), r in zip(out, regions, strict=True)]


def _results(task: dict) -> list[dict]:
    anns = [a for a in task.get("annotations", []) if not a.get("was_cancelled")]
    return anns[0]["result"] if anns else []


def llm_regions(task: dict) -> list[tuple[dict, int, int, list[dict]]]:
    """(label result, snapped start, snapped end, attribute results) for one exported task."""
    results = _results(task)
    labels = [r for r in results if r["type"] == "labels"]
    spans = [(r["value"]["start"], r["value"]["end"]) for r in labels]
    snapped = _snap_doc(task["data"]["text"], spans)
    attrs = [{**a, "to_name": "text"} for a in results if a["type"] != "labels"]
    return [
        (r, s, e, [a for a in attrs if a["id"] == r["id"]])
        for r, (s, e) in zip(labels, snapped, strict=True)
    ]


def llm_spans(export: list[dict]) -> dict[str, list[tuple[int, int, ClauseType]]]:
    """document_id -> snapped (start, end, type), for scoring LLM pre-labels."""
    return {
        t["data"]["document_id"]: [
            (s, e, ClauseType(r["value"]["labels"][0])) for r, s, e, _ in llm_regions(t)
        ]
        for t in export
    }


def llm_tasks(docs: list[ParsedDocument], export: list[dict]) -> list[dict]:
    """Tasks whose predictions are the LLM export's regions, snapped, with their attributes."""
    by_id = {t["data"]["document_id"]: t for t in export}
    out = to_tasks(docs)
    for task, p in zip(out, docs, strict=True):
        doc = p.document.document_id
        if doc not in by_id:
            raise SystemExit(f"{doc}: not in the LLM export")
        if by_id[doc]["data"]["text"] != p.text:
            raise SystemExit(f"{doc}: parsed text differs from the export text, offsets invalid")
        result = []
        for r, s, e, attrs in llm_regions(by_id[doc]):
            value = {"start": s, "end": e, "text": p.text[s:e], "labels": r["value"]["labels"]}
            result.append(
                {
                    "id": r["id"],
                    "from_name": "label",
                    "to_name": "text",
                    "type": "labels",
                    "value": value,
                }
            )
            result += attrs
        task["predictions"] = [{"model_version": LLM_MODEL_VERSION, "result": result}]
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m tarot.golden.prelabel")
    p.add_argument("raw_dir")
    p.add_argument("ids_file", help="main.txt; refused if any id is in pilot.txt beside it")
    p.add_argument("--out", default="tasks.json")
    p.add_argument(
        "--from-export",
        metavar="FILE",
        help="pre-label from an LLM Label Studio export (spans snapped to clause edges) "
        "instead of the heading matcher",
    )
    a = p.parse_args(argv)
    ids = Path(a.ids_file).read_text().split()
    pilot = Path(a.ids_file).with_name("pilot.txt")
    clash = sorted(set(ids) & set(pilot.read_text().split())) if pilot.exists() else []
    if clash:
        raise SystemExit(f"refusing: pilot filings must be labelled without pre-labels: {clash}")
    files = {f.stem: f for f in Path(a.raw_dir).iterdir() if f.suffix in (".htm", ".html", ".txt")}
    docs = [parse_file(files[i], i, DocumentSource.UPLOAD) for i in ids]
    if a.from_export:
        out = llm_tasks(docs, json.loads(Path(a.from_export).read_text(encoding="utf-8")))
    else:
        out = tasks(docs)
    n = sum(r["type"] == "labels" for t in out for r in t["predictions"][0]["result"])
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out))
    print(f"{len(docs)} tasks, {n} pre-labels -> {a.out}")


if __name__ == "__main__":
    main()
