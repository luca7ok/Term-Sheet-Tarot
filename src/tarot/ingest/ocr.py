import base64
import html
import os
import re
from collections.abc import Callable, Sequence

import httpx
from pydantic import BaseModel, Field, ValidationError

from tarot.schemas import Page, PageEngine, Span, Status
from tarot.schemas.extraction import ExtractedClause

DEFAULT_URL = "http://localhost:8080"
TIMEOUT_SECONDS = 300
IMAGE_FILE_TYPE = 1
KEY_NUMBERS = frozenset(
    {
        "multiple",
        "participation_cap_multiple",
        "original_issue_price",
        "investor_seats",
        "common_seats",
        "independent_seats",
    }
)
VOTES = frozenset({"voting_threshold", "trigger_holders"})
VOTING_SHARE_RE = re.compile(r"%|\bper\s?cent\b|\d\s*/\s*\d", re.I)

OcrReader = Callable[[bytes], str]

_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_CELL_END_RE = re.compile(r"</t[dh]\s*>", re.I)
_ROW_END_RE = re.compile(r"</tr\s*>", re.I)
_TAG_RE = re.compile(
    r"</?(?:table|thead|tbody|tr|td|th|div|img|br|p|span|sup|sub|b|i|u|center)\b[^<>]*>", re.I
)
_BREAK_RE = re.compile(
    r"<br\b[^<>]*>(?!\s*\n)|</(?:p|div)\s*>(?!\s*\n)|(?<=[^\s>])(?=<(?:p|div)\b)", re.I
)
_MATH_RE = re.compile(
    r"(?<!\\)\$(?=[^$\n]*[\\^_])"
    r"((?:\\[A-Za-z]+|\\.|[A-Za-z]{1,2}(?![A-Za-z])|[^$\\A-Za-z\n])*)(?<!\\)\$"
)
_FRACTION_RE = re.compile(r"\\[dt]?frac\s*\{\s*(\d+)\s*\}\s*\{\s*(\d+)\s*\}")
_TIMES_RE = re.compile(r"\s*\\times(?![A-Za-z])")
_ESCAPED_RE = re.compile(r"\\([%$&#_])")
_RAISED_RE = re.compile(
    r"\^\s*(?:\{\s*([^{}]*?)\s*\}|(?=\w))|<sup\b[^<>]*>\s*(.*?)\s*</sup\s*>", re.I
)
_LOWERED_DIGIT_RE = re.compile(r"_\{\s*(\d+)\s*\}|<sub\b[^<>]*>\s*(\d+)\s*</sub\s*>", re.I)
_HEADING_MARK_RE = re.compile(r"^[ \t]*#{1,6}[ \t]+", re.M)
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


class OcrServiceError(RuntimeError):
    pass


class _Markdown(BaseModel):
    text: str


class _PageResult(BaseModel):
    markdown: _Markdown


class _Result(BaseModel):
    layout_parsing_results: list[_PageResult] = Field(alias="layoutParsingResults", min_length=1)


class _Reply(BaseModel):
    error_code: int = Field(alias="errorCode")
    error_msg: str = Field(default="", alias="errorMsg")
    result: _Result | None = None


def _raised(match: re.Match[str]) -> str:
    text = match[1] if match[1] is not None else match[2] or ""
    return text if text.isalpha() else f"^{text}"


def markdown_to_text(markdown: str) -> str:
    text = _IMAGE_RE.sub("", markdown)
    text = _MATH_RE.sub(lambda match: match[1].strip(), text)
    text = _FRACTION_RE.sub(r" \1/\2", text)
    text = _TIMES_RE.sub("x", text)
    text = _ESCAPED_RE.sub(r"\1", text)
    text = _RAISED_RE.sub(_raised, text)
    text = _LOWERED_DIGIT_RE.sub(lambda match: f"_{match[1] or match[2]}", text)
    text = _BREAK_RE.sub("\n", text)
    text = _CELL_END_RE.sub(" ", text)
    text = _ROW_END_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = _HEADING_MARK_RE.sub("", text)
    return html.unescape(_BOLD_RE.sub(r"\1", text))


def _without_credentials(url: str) -> str:
    return re.sub(r"//[^/]*@", "//", url)


def read_page(png: bytes, http: httpx.Client | None = None) -> str:
    if http is None:
        with httpx.Client(timeout=TIMEOUT_SECONDS, trust_env=False) as created:
            return read_page(png, created)
    url = f"{os.environ.get('TAROT_OCR_URL', DEFAULT_URL).rstrip('/')}/layout-parsing"
    body = {
        "file": base64.b64encode(png).decode("ascii"),
        "fileType": IMAGE_FILE_TYPE,
        "visualize": False,
        "markdownIgnoreLabels": [],
    }
    try:
        response = http.post(url, json=body)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise OcrServiceError(
            f"OCR request to {_without_credentials(url)} failed: {error}"
        ) from error
    try:
        reply = _Reply.model_validate_json(response.content)
    except ValidationError as error:
        raise OcrServiceError(
            f"OCR service sent an unexpected response (HTTP {response.status_code})"
        ) from error
    if response.status_code != httpx.codes.OK or reply.error_code != 0 or reply.result is None:
        raise OcrServiceError(
            f"OCR service error (HTTP {response.status_code}, code {reply.error_code})"
        )
    pages = reply.result.layout_parsing_results
    return markdown_to_text("\n\n".join(page.markdown.text for page in pages))


def overlaps(one: Span, other: Span) -> bool:
    return one.start < other.end and other.start < one.end


def _states_a_key_number(name: str, quote: str) -> bool:
    return name in KEY_NUMBERS or (name in VOTES and VOTING_SHARE_RE.search(quote) is not None)


def ocr_key_numbers(clause: ExtractedClause, pages: Sequence[Page]) -> tuple[str, ...]:
    scanned = [
        page.span
        for page in pages
        if page.engine is PageEngine.paddleocr_vl and page.span is not None
    ]
    return tuple(
        sorted(
            name
            for name, evidence in clause.evidence.items()
            if _states_a_key_number(name, evidence.quote)
            and any(overlaps(evidence.span, page) for page in scanned)
        )
    )


def review_ocr_numbers(
    clause: ExtractedClause, pages: Sequence[Page]
) -> tuple[ExtractedClause, tuple[str, ...]]:
    read_once = ocr_key_numbers(clause, pages)
    if not read_once:
        return clause, ()
    note = f"Check by hand: {', '.join(read_once)} read from a scanned page by one OCR reader only"
    if clause.status is not Status.ok:
        return clause, (note,)
    return clause.model_copy(update={"status": Status.needs_review}), (note,)
