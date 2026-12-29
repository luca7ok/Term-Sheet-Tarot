import re
import unicodedata
from collections.abc import Callable, Collection, Iterable, Iterator
from decimal import Decimal
from fractions import Fraction
from functools import partial
from typing import Any, NamedTuple

from tarot.ontology.clauses import BENCHMARK
from tarot.schemas.extraction import DividendsIncluded, StatedSeniority
from tarot.schemas.reading import (
    AttributeSource,
    BenchmarkSource,
    Check,
    CheckFailure,
    Claim,
    FactSheet,
    Orientation,
    Paragraph,
    PayoutSource,
    RuleSource,
    VerifierReport,
)
from tarot.simulation.payout import COMMON
from tarot.slice.explain import (
    CONFIRMED_BY_YOU,
    HAS_A_SERIES_NAME,
    PLAIN_SERIES,
    SUPPLIED_BY_YOU,
    YOU_SAID_NO_CAP,
    origin,
    render_template,
)

PolicyCheck = Callable[[str], str | None]
"""Takes the paragraph text. Returns None if it is clean, or a message naming the violation."""
Compose = Callable[[FactSheet, tuple[CheckFailure, ...]], Paragraph]
"""Takes the fact sheet and the failures of the previous attempt, empty on the first."""
_MAX_REGENERATIONS = 3
_MAX_SCORE = 100
_MAX_CLAIM_LENGTH = 1000


_RULE_ATTRIBUTES = {
    "LP-MULT": ("multiple",),
    "LP-PART": ("participating",),
    "LP-CAP": ("participating", "participation_cap_multiple"),
    "LP-DIV": ("dividends_included",),
    "LP-SEN": ("seniority",),
}

_UNIT_WORDS = (
    ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
    + ("ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen")
    + ("eighteen", "nineteen")
)
_TENS_WORDS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_UNITS = {word: Fraction(value) for value, word in enumerate(_UNIT_WORDS)}
_TENS = {word: Fraction(10 * value) for value, word in enumerate(_TENS_WORDS, start=2)}
_PARTS = {"half": Fraction(1, 2), "third": Fraction(1, 3), "quarter": Fraction(1, 4)}
_TIMES = {
    "ace": Fraction(1),
    "twice": Fraction(2),
    "double": Fraction(2),
    "doubled": Fraction(2),
    "doubles": Fraction(2),
    "doubling": Fraction(2),
    "thrice": Fraction(3),
    "triple": Fraction(3),
    "tripled": Fraction(3),
    "triples": Fraction(3),
    "tripling": Fraction(3),
    "quadruple": Fraction(4),
    "dozen": Fraction(12),
}
_SCALES = {
    "%": Fraction(1, 100),
    "percent": Fraction(1, 100),
    "per cent": Fraction(1, 100),
    "hundred": Fraction(100),
    "thousand": Fraction(1000),
    "k": Fraction(1000),
    "million": Fraction(10**6),
    "mm": Fraction(10**6),
    "m": Fraction(10**6),
    "billion": Fraction(10**9),
    "bn": Fraction(10**9),
    "b": Fraction(10**9),
    "trillion": Fraction(10**12),
}


_NOT = r"(?:\b(?:not|never|no|nor|neither|without|cannot)|n't)"
_FILLER = (
    r"(?:[^\w.;]+(?!(?:cap|limit|dividends?|and|but|only|merely|just|simply)\b)\w+){0,3}?[^\w.;]+"
)
_FOUND = r"(?:found|stated|specified|identified)"
_CAP = r"(?:participation\s+)?(?:cap|limit)\b(?!\s+table)"
_NO_CAP_FOUND = (
    rf"{_NOT}{_FILLER}(?:state|specify|mention)\s+(?:an?\s+|any\s+)?{_CAP}"
    rf"|\bno\s+{_CAP}(?:\s+on\s+participation)?(?:\s+(?:is|was))?\s+{_FOUND}"
    rf"|\b{_CAP}\s+(?:is|was)\s+not\s+{_FOUND}"
)
_THE_BENCHMARK = r"\s+(?:the\s+)?(?:benchmark|market|standard)\b"

_Wording = tuple[str, Callable[[Any], bool]]

# shortcut: the checks ignore wording that is not in this table, such as "generous terms". Add
# phrases when composer output needs them, or use a model as judge if false claims still pass.
_WORDINGS: dict[str, tuple[_Wording, ...]] = {
    "participating": (
        (r"\bnot\s+non-?\s?participating\b", lambda value: value is True),
        (
            rf"\bnon-?\s?participat\w+|\bsingle[- ]dip"
            rf"|{_NOT}{_FILLER}participat\w+\b(?!\s+(?:cap|limit)\b)"
            r"|\bparticipation\s+is\s+not\s+(?:allowed|permitted|included)",
            lambda value: value is False,
        ),
        (
            r"\bparticipat(?:ing|es?)\b|\bdouble[- ]dip|\b(?:full|with)\s+participation\b"
            r"|\bparticipation\s+rights?\b",
            lambda value: value is True,
        ),
    ),
    "participation_cap_multiple": (
        (rf"\b{YOU_SAID_NO_CAP}\b", lambda value: value is None),
        (_NO_CAP_FOUND, lambda value: value is None),
        (
            rf"\buncapped\b|\bunlimited\b|{_NOT}{_FILLER}(?:capped\b|{_CAP})",
            lambda value: False,
        ),
        (rf"\bcapped\b|\b{_CAP}", lambda value: value is not None),
    ),
    "seniority": (
        (
            rf"{_NOT}{_FILLER}(?:(?:senior|junior|subordinated?|pari|ahead|equally)\b"
            r"|on\s+(?:a\s+)?parity\b|paid\s+(?:before|after)\b)",
            lambda value: False,
        ),
        (
            r"\b(?:senior\s+to|ahead\s+of|paid\s+before)\s+"
            r"(?:(?!(?:but|not|except)\b)\w+\s+){0,4}?(?:preferred|series)\b",
            lambda value: value == StatedSeniority.senior_to_prior_preferred,
        ),
        (
            r"\b(?:senior\s+to|ahead\s+of|paid\s+before)\s+(?:\w+\s+){0,4}?common\b",
            lambda value: value == StatedSeniority.senior_to_common,
        ),
        (
            r"\bpari[- ]passu\b|\branks?\s+equally\b|\bon\s+(?:a\s+)?parity\b",
            lambda value: value == StatedSeniority.pari_passu_with_preferred,
        ),
        (
            r"\b(?:junior|subordinated?)\s+to\b|\bpaid\s+after\b|\bbehind\b",
            lambda value: value == StatedSeniority.junior_to_prior_preferred,
        ),
        (r"\b(?:senior\s+to|ahead\s+of|paid\s+before)\b", lambda value: False),
    ),
    "dividends_included": (
        (
            r"\b(?:no|exclud(?:es?|ing)|without)\s+cumulative\s+dividends?\b"
            r"|\bcumulative\s+dividends?\s+(?:is|are)\s+(?:not\s+(?:included|payable|paid)|excluded)\b",
            lambda value: value not in (None, DividendsIncluded.cumulative),
        ),
        (
            r"\bdeclared\W+(?:(?:but|and)\s+)?unpaid\s+dividends?\s+(?:is|are)\s+"
            r"(?:not\s+(?:included|payable|paid)|excluded)\b",
            lambda value: value == DividendsIncluded.none,
        ),
        (
            rf"\bno\s+dividends?(?:\s+terms?)?\s+(?:is|are|was|were)\s+{_FOUND}"
            rf"|\bdividends?\s+(?:is|are|was|were)\s+not\s+{_FOUND}",
            lambda value: value is None,
        ),
        (
            r"\b(?:no|exclud(?:es?|ing)|without|not\s+include)\s+(?:\w+\s+){0,4}?dividends?\b"
            r"|\bdividends?\s+(?:is|are)\s+(?:not\s+(?:included|payable|paid)|excluded)\b",
            lambda value: value == DividendsIncluded.none,
        ),
        (
            rf"\bnon-?\s?cumulative\b|{_NOT}{_FILLER}cumulative\b",
            lambda value: value not in (None, DividendsIncluded.cumulative),
        ),
        (
            r"\bdeclared\W+(?:(?:but|and)\s+)?unpaid\b",
            lambda value: value == DividendsIncluded.declared_unpaid_only,
        ),
        (r"\bcumulative\b|\baccru\w+", lambda value: value == DividendsIncluded.cumulative),
    ),
}
_LEVEL_WITH = r"(?:in\s+line\s+with|matche?s?|same\s+as|equal\s+to)"
_COMPARISON: tuple[_Wording, ...] = (
    (
        rf"{_NOT}{_FILLER}worse\s+than{_THE_BENCHMARK}",
        lambda result: not result.worse_than_benchmark,
    ),
    (rf"\bworse\s+than{_THE_BENCHMARK}", lambda result: result.worse_than_benchmark),
    (
        rf"{_NOT}{_FILLER}{_LEVEL_WITH}{_THE_BENCHMARK}",
        lambda result: bool(result.deviations) or result.worse_than_benchmark,
    ),
    (
        rf"{_NOT}{_FILLER}(?:differ|deviate)\s+from{_THE_BENCHMARK}",
        lambda result: not result.deviations,
    ),
    (
        rf"\b(?:differ|deviate)s?\s+from{_THE_BENCHMARK}",
        lambda result: bool(result.deviations),
    ),
    (
        rf"{_NOT}{_FILLER}better\s+than{_THE_BENCHMARK}",
        lambda result: result.worse_than_benchmark or not result.deviations,
    ),
    (
        rf"\bbetter\s+than{_THE_BENCHMARK}",
        lambda result: bool(result.deviations) and not result.worse_than_benchmark,
    ),
    (
        rf"\b{_LEVEL_WITH}{_THE_BENCHMARK}",
        lambda result: not result.deviations and not result.worse_than_benchmark,
    ),
)
_DIFFERENCE: tuple[_Wording, ...] = (
    (r"\b(?:more|higher|above|gains?)\b", lambda amount: amount >= 0),
    (r"\b(?:less|lower|below|fewer|loses?)\b", lambda amount: amount <= 0),
)
_THE_SCORE = r"\s+(?:(?:[\w-]+\s+){0,5}?(?:points?|score)\b|-?\d+)"
_RAISES = r"\b(?:adds?|added|adding|rais\w+|rises?|rising|rose|increas\w+|gains?)\b"
_LOWERS = r"\b(?:subtract|lower|reduc|deduct|drop|fall|decreas)\w*(?!\s+than)\b"
_POINTS: tuple[_Wording, ...] = (
    (rf"{_RAISES}{_THE_SCORE}", lambda points: points >= 0),
    (rf"{_LOWERS}{_THE_SCORE}", lambda points: points <= 0),
)


def _any_of(words: Iterable[str]) -> str:
    return "|".join(words)


_SCALE_WORDS = "hundred|thousand|million|billion|trillion"
_NUMBER = re.compile(
    rf"""
    (?P<sign>(?<!\w)-\$?|\$-|\b(?:minus|negative)\s+\$?)?
    (?:
        (?P<mixed>(?<![\d.,/])(?:\d+\s+)?\d+/[1-9]\d?(?![\d/]))
      | (?P<digits>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)
      | \b(?:
            (?=(?:{_any_of(_TENS)}|{_any_of(_UNITS)})(?:\b|fold\b))
            (?:(?P<tens>{_any_of(_TENS)})(?:[\s-]+(?=(?:{_any_of(_UNITS)})\b))?)?
            (?P<unit>{_any_of(_UNITS)})?
            (?:\s+point(?P<decimals>(?:[\s-]+(?:{_any_of(_UNITS | _TENS)})\b)+))?
            (?:[\s-]+and[\s-]+(?:an?|one)[\s-]+(?P<part>{_any_of(_PARTS)}))?
          | (?P<fraction>{_any_of(_PARTS)})s?
          | (?P<times>{_any_of(_TIMES)})(?![\s-]dip)
          | (?=(?:{_SCALE_WORDS})\b)
        )(?=\b|fold\b)
    )
    (?:\s*(?P<scale>%|(?:{_SCALE_WORDS}|percent|per\ cent|k|mm|m|bn|b)\b)|\s*(?:x|times)\b|fold\b)?
    """,
    re.VERBOSE | re.IGNORECASE,
)


class _Number(NamedTuple):
    start: int
    written: str
    value: Fraction | None
    signed: bool

    def states(self, fact: Fraction) -> bool:
        if self.value is None:
            return False
        return self.value == fact or (not self.signed and self.value == abs(fact))


def _numbers(text: str) -> Iterator[_Number]:
    for match in _NUMBER.finditer(text):
        part = {name: found.lower() for name, found in match.groupdict().items() if found}
        decimals = [
            (_UNITS | _TENS)[word] for word in re.findall("[a-z]+", part.get("decimals", ""))
        ]
        has_unreadable_decimals = any(digit > 9 for digit in decimals)
        if has_unreadable_decimals:
            yield _Number(match.start(), match[0].strip(), None, "sign" in part)
            continue
        if "mixed" in part:
            value = sum(map(Fraction, part["mixed"].split()), Fraction())
        elif "digits" in part:
            value = Fraction(Decimal(part["digits"].replace(",", "")))
        elif "fraction" in part:
            value = _PARTS[part["fraction"]]
        elif "times" in part:
            value = _TIMES[part["times"]]
        elif "tens" in part or "unit" in part:
            words = _TENS | _UNITS | _PARTS
            value = sum((words[part[n]] for n in ("tens", "unit", "part") if n in part), Fraction())
            for place, digit in enumerate(decimals, start=1):
                value += digit / 10**place
        else:
            value = Fraction(1)
        if "scale" in part:
            value *= _SCALES[part["scale"]]
        yield _Number(
            match.start(), match[0].strip(), -value if "sign" in part else value, "sign" in part
        )


_DOUBLE_QUOTES = '"\u201c\u201d\u201e\u201f\u00ab\u00bb`'
_SINGLE_QUOTES = "'\u2018\u2019\u201a\u201b\u2039\u203a"
_QUOTE_MARKS = str.maketrans(
    _DOUBLE_QUOTES + _SINGLE_QUOTES, '"' * len(_DOUBLE_QUOTES) + "'" * len(_SINGLE_QUOTES)
)


def _normalize(text: str) -> str:
    # without the space, NFKC turns the character for a half after a 1 into 11/2
    text = re.sub("([\u00bc-\u00be\u2150-\u215e])", r" \1", text)
    text = unicodedata.normalize("NFKC", text).replace("\u2044", "/")
    text = re.sub("[\u2010-\u2015\u2212]", "-", text)
    text = re.sub("[\u0130\u0131]", "i", text)  # IGNORECASE matches these as an i
    text = "".join(
        char for char in text.translate(_QUOTE_MARKS) if unicodedata.category(char) != "Cf"
    )
    return " ".join(text.split())


def _names(sheet: FactSheet) -> set[str]:
    holders = sheet.payout.payouts if sheet.payout else ()
    return {_normalize(name) for name in (sheet.clause.series or "preferred", *holders)}


def _without_plain_series_name(text: str, sheet: FactSheet) -> str:
    name = _normalize(sheet.clause.series or "")
    if not PLAIN_SERIES.fullmatch(name):
        return text
    for written in (name, *_SERIES.findall(name)):
        text = re.sub(rf"(?<!\w){re.escape(written)}(?![\w-])", " ", text, flags=re.IGNORECASE)
    return text


def _attribute_numbers(sheet: FactSheet, names: Iterable[str]) -> list[Fraction]:
    values = [getattr(sheet.clause.attributes, name, None) for name in names]
    return [Fraction(str(value)) for value in values if type(value) is float]


def _allowed_numbers(claim: Claim, sheet: FactSheet) -> list[Fraction]:
    match claim.source:
        case AttributeSource() | RuleSource():
            return _attribute_numbers(sheet, _cited_attributes(claim))
        case BenchmarkSource(key=key):
            value = getattr(BENCHMARK[sheet.clause.clause_type], key)
            return [Fraction(str(value))] if type(value) is float else []
        case source:
            figure = getattr(sheet.payout, source.figure)
            amount = figure[source.holder] if source.holder else figure
            return [Fraction(amount), round(Fraction(amount), 2)]


_QUOTATION = re.compile(r"""\"([^"]*)\"|(?<!\w)'([^']*)'(?!\w)""")
_OPEN_QUOTATION = re.compile(r"""\"|(?<!\w)'(?=\w)""")
_BENCHMARK_WORD = re.compile(r"\b(?:benchmark|market|standard)\b", re.IGNORECASE)
_SERIES = re.compile(r"\b(?i:series|class)\s+(?:(?i:seed)|[A-Z]{1,2}\d*)\b(?:-\w+)*")
_AGAINST = re.compile(r"\b(?:than|compared|versus|from)\b", re.IGNORECASE)
_OTHER_OWNER = re.compile(
    r"\b(?:common|(?:prior|other|existing)\s+preferred)\s+(?:(?:stock|shares?|holders?)\s+)*"
    r"(?:has|have|gets?|receives?|ranks?|is|are)\b",
    re.IGNORECASE,
)
_ORIGIN_SUFFIX = re.compile(
    rf"(?<!not)(?<!never)(?<!nor)(?<!n't), ({SUPPLIED_BY_YOU}|{CONFIRMED_BY_YOU})(?=[.,;]|$)",
    re.IGNORECASE,
)
_ORIGIN_WORDS = re.compile(r"\b(?:supplied|confirmed)\W+by\W+you", re.IGNORECASE)
_SAID_NO_CAP = re.compile(rf"(?:^|; ){YOU_SAID_NO_CAP}(?=[.;]|$)", re.IGNORECASE)
_RULE_ID = re.compile(r"\bLP-\w+", re.IGNORECASE)


def _cited_attributes(claim: Claim) -> tuple[str, ...]:
    match claim.source:
        case AttributeSource(name=name):
            return (name,)
        case RuleSource(rule_id=rule_id):
            return _RULE_ATTRIBUTES.get(rule_id, ())
    return ()


def _without_whole_quotes(claim: Claim, sheet: FactSheet) -> str:
    text = claim.text
    for name in _cited_attributes(claim):
        if evidence := sheet.clause.evidence.get(name):
            quote = r"\s+".join(map(re.escape, evidence.quote.split()))
            mark = f"[{_DOUBLE_QUOTES}{_SINGLE_QUOTES}]"
            text = re.sub(f"{mark}{quote}[.,;]?{mark}", " ", text)
    return text


def _text_without_whole_quotes(claim: Claim, sheet: FactSheet) -> str:
    return _normalize(_without_whole_quotes(claim, sheet))


def _statement(claim: Claim, sheet: FactSheet) -> str:
    return _without_plain_series_name(_text_without_whole_quotes(claim, sheet), sheet)


def _mentions(name: str, text: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(name)}(?![\w-])", text, re.IGNORECASE))


def _names_holder(holder: str, holders: Collection[str], text: str) -> bool:
    name = _normalize(holder)
    is_only_preferred = holder != COMMON and len(holders) == 2
    if is_only_preferred and _mentions("preferred stock", text):
        return True
    if name not in (COMMON, "preferred") and not PLAIN_SERIES.fullmatch(name):
        return False
    return _mentions(name, text) or any(_mentions(short, name) for short in _SERIES.findall(text))


def _quote_errors(claim: Claim, sheet: FactSheet, document_text: str) -> Iterator[str]:
    quotes = []
    for name in _cited_attributes(claim):
        if evidence := sheet.clause.evidence.get(name):
            quotes.append(" ".join(evidence.quote.split()))
            if not evidence.is_verbatim(document_text):
                yield f"the quote for {name!r} is not in the document"
    text = _without_whole_quotes(claim, sheet)
    marked = text.translate(_QUOTE_MARKS)
    for match in _QUOTATION.finditer(marked):
        quoted = text[match.start() + 1 : match.end() - 1].rstrip(".,;")
        quoted = " ".join(quoted.split())
        known = _normalize(quoted) in _names(sheet) or any(quoted in quote for quote in quotes)
        if not quoted.strip() or not known:
            yield f"quotation {quoted!r} is not in the cited evidence"
    if _OPEN_QUOTATION.search(_QUOTATION.sub(" ", marked)):
        yield "a quotation is not closed"


def _subject_errors(claim: Claim, sheet: FactSheet) -> Iterator[str]:
    text = _text_without_whole_quotes(claim, sheet)
    source = claim.source
    for series in _SERIES.findall(text):
        if not any(_mentions(series, name) for name in _names(sheet)):
            yield f"{series!r} is not in the fact sheet"
    for name in _names(sheet):
        if _SERIES.search(name) and not PLAIN_SERIES.fullmatch(name) and _mentions(name, text):
            yield f"write 'the preferred stock' instead of {name!r}"
    for rule_id in _RULE_ID.findall(text):
        if not (isinstance(source, RuleSource) and source.rule_id == rule_id.upper()):
            yield f"rule {rule_id!r} is not the cited rule"
    if isinstance(source, PayoutSource) and sheet.payout:
        for holder in sheet.payout.payouts:
            if _names_holder(holder, sheet.payout.payouts, text) != (holder == source.holder):
                yield f"the claim must be about {source.holder or 'the exit value'!r} only"
                break
    elif _OTHER_OWNER.search(text):
        yield "the claim gives the term to another class of stock"
    about_benchmark = isinstance(source, BenchmarkSource) or (
        isinstance(source, PayoutSource) and source.figure == "benchmark_payouts"
    )
    text = _without_plain_series_name(text, sheet)
    if isinstance(source, PayoutSource) and source.figure == "difference":
        stated = any(_phrases_first_match_wins(_DIFFERENCE, text)) or any(
            n.signed for n in _numbers(text)
        )
        if not stated and not re.search(r"\bdifference\b", text, re.IGNORECASE):
            yield "the claim does not say that the amount is a difference"
        if _BENCHMARK_WORD.search(text) and not _AGAINST.search(text):
            yield "the claim must compare the payout with the benchmark, not describe the benchmark"
        return
    if isinstance(source, RuleSource):
        for pattern, _ in _COMPARISON:
            text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
    if bool(_BENCHMARK_WORD.search(text)) != about_benchmark:
        yield f"the claim must {'' if about_benchmark else 'not '}be about the benchmark"


_SUIT = r"(?:pentacle|coin|sword|wand|cup)s?\b"
_SUIT_NAME = re.compile(rf"\b{_SUIT}", re.IGNORECASE)
_COURT = "page|jack|knight|queen|king"
_CARD_WORD = re.compile(
    rf"([\w.]+)\s+of\s+(?:the\s+)?{_SUIT}|\brank\s+(?:(?:is|of)\s+)?({_COURT})\b", re.IGNORECASE
)
_ORIENTATION = re.compile(
    rf"(?P<denied>{_NOT}{_FILLER})?\b(?:(?P<upright>upright)|reversed|inverted|upside[- ]down)\b",
    re.IGNORECASE,
)
_OTHER_CARD = re.compile(
    r"\bthe\s+(?:fool|magician|high\s+priestess|empress|emperor|hierophant|lovers|chariot|hermit"
    r"|hanged\s+man|devil|tower|star|moon|sun|world)\b|\bwheel\s+of\s+fortune\b"
    r"|\bcard\s+(?:is|was|shows)\s+(?:the\s+|an?\s+)?"
    rf"(?:death|justice|judge?ment|strength|temperance|(?:{_COURT})\b(?!\s+of))\b",
    re.IGNORECASE,
)

_DENIED = re.compile(
    rf"{_NOT}(?:\s+(?!participat)\w+){{0,3}}\s+\$?$"
    r"|\b(?:(?:less|more|fewer|greater|higher|lower)\s+than|at\s+least|at\s+most|below|above)"
    r"\s+\$?$",
    re.IGNORECASE,
)
_UPPER_BOUND = re.compile(
    rf"(?:{_NOT}(?:\s+\w+){{0,3}}\s+more\s+than|\bat\s+most)\s+\$?$", re.IGNORECASE
)
_CHANGES = rf"(?:{_RAISES}|{_LOWERS}|\bcontribut\w+|\bincludes?\b|\bworth\b)"
_POINTS_BEFORE = re.compile(
    rf"{_CHANGES}(?:\s+(?!(?:to|of|is)\b)\w+){{0,4}}\s+$|\bpoints?\s*:\s*$", re.IGNORECASE
)
_POINTS_AFTER = re.compile(r"[\s-]+(?:[a-z]+\s+)?points?\b", re.IGNORECASE)
_SCORE_BEFORE = re.compile(
    r"\bscores?(?:\s+(?!by\b)[a-z]+){0,3}\s*[:(]?\s*$|\bscore\b[^.;]*\bto\s+$|\btotal\s+of\s+$",
    re.IGNORECASE,
)
_OUT_OF_BEFORE = re.compile(r"\bscores?\s+(?:(?:is|of|was)\s+)?\d+\s+out\s+of\s+$", re.IGNORECASE)
_RANK_BEFORE = re.compile(r"\brank\s+(?:(?:is|of)\s+)?$", re.IGNORECASE)
_RANK_AFTER = re.compile(rf"\s+of\s+(?:the\s+)?{_SUIT}", re.IGNORECASE)
_TERMS = {
    "multiple": "multiple",
    "participation_cap_multiple": "cap(?:ped)?",
    "original_issue_price": r"issue\s+price",
}
_BARE_RATIO = "bare ratio"
_RATIO = re.compile(r"(?:x|times)$", re.IGNORECASE)
_NOT_MONEY = re.compile(
    r"(?:x|times|%|percent|per cent|fold|twice|thrice|doubl\w+|tripl\w+|quadruple)$", re.IGNORECASE
)


def _role(text: str, number: _Number) -> str | None:
    before = text[: number.start].removesuffix("$")
    after = text[number.start + len(number.written) :]
    if _RANK_BEFORE.search(before) or _RANK_AFTER.match(after):
        return "rank"
    if _POINTS_BEFORE.search(before):
        return "points"
    if _SCORE_BEFORE.search(before):
        return "score"
    if _POINTS_AFTER.match(after):
        return "points"
    ratio = bool(_RATIO.search(number.written))
    for name, term in _TERMS.items():
        if re.match(rf"\s+(?:participation\s+)?{term}\b", after, re.IGNORECASE):
            return name
    for name, term in _TERMS.items():
        multiplies_the_price = ratio and name == "original_issue_price"
        if multiplies_the_price:
            continue
        if re.search(rf"\b{term}(?:\s+[a-z]+){{0,2}}\s+$", before, re.IGNORECASE):
            return name
    return _BARE_RATIO if ratio else None


def _phrases_first_match_wins(
    wordings: Iterable[_Wording], text: str
) -> Iterator[tuple[str, Callable[[Any], bool]]]:
    for pattern, holds in wordings:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            yield match[0], holds
        text = re.sub(pattern, " ; ", text, flags=re.IGNORECASE)


def _states_wording(name: str, text: str) -> bool:
    wordings = _WORDINGS[name]
    if name == "participating":
        wordings += _WORDINGS["participation_cap_multiple"]
    return any(_phrases_first_match_wins(wordings, text))


def _polarity_errors(claim: Claim, sheet: FactSheet) -> Iterator[str]:
    source = claim.source
    terms: object = sheet.clause.attributes
    if isinstance(source, BenchmarkSource):
        terms = BENCHMARK[sheet.clause.clause_type]
    facts: list[tuple[str, tuple[_Wording, ...], Any]]
    facts = [(name, words, getattr(terms, name, None)) for name, words in _WORDINGS.items()]
    result = sheet.rule_result
    facts.append(("the benchmark comparison", _COMPARISON, result))
    if isinstance(source, RuleSource):
        facts.append(("the rule points", _POINTS, dict(result.fired)[source.rule_id]))
    if isinstance(source, PayoutSource) and source.figure == "difference" and sheet.payout:
        difference = sheet.payout.difference[source.holder or ""]
        facts.append(("the payout difference", _DIFFERENCE, difference))
    text = _statement(claim, sheet)
    for name, wordings, fact in facts:
        for phrase, holds in _phrases_first_match_wins(wordings, text):
            if not holds(fact):
                yield f"{phrase!r} contradicts {name}"
    capped = "participation_cap_multiple" in _cited_attributes(claim)
    for number in _numbers(text):
        before = text[: number.start]
        if _DENIED.search(before) and not (capped and _UPPER_BOUND.search(before)):
            yield f"{number.written!r} is denied or only a bound"
    if isinstance(source, PayoutSource) and source.figure != "difference":
        for phrase, _ in _phrases_first_match_wins(_DIFFERENCE, text):
            yield f"{phrase!r} describes a difference, not an amount"
    yield from _hidden_loss_errors(claim, sheet, text)


def _hidden_loss_errors(claim: Claim, sheet: FactSheet, text: str) -> Iterator[str]:
    numbers = list(_numbers(text))
    match claim.source:
        case PayoutSource(figure="difference", holder=str(holder)) if sheet.payout:
            loss = sheet.payout.difference[holder] < 0
            wordings = _DIFFERENCE
        case RuleSource(rule_id=rule_id):
            loss = dict(sheet.rule_result.fired)[rule_id] < 0
            wordings = _POINTS
            numbers = [number for number in numbers if _role(text, number) == "points"]
        case _:
            return
    if not loss or not numbers:
        return
    signed = any(number.signed for number in numbers)
    worded = any(holds(-1) for _, holds in _phrases_first_match_wins(wordings, text))
    if signed and worded:
        yield "the claim takes away a negative amount, which is a gain"
    elif not signed and not any(_phrases_first_match_wins(wordings, text)):
        yield "the claim does not say that the amount is a loss"


def _evidence_errors(claim: Claim, sheet: FactSheet, document_text: str) -> Iterator[str]:
    yield from _quote_errors(claim, sheet, document_text)
    yield from _subject_errors(claim, sheet)
    text = _statement(claim, sheet)
    has_number = any(_numbers(text))
    match claim.source:
        case RuleSource(rule_id=rule_id):
            wordings = [*_COMPARISON, *_POINTS]
            for name in _cited_attributes(claim):
                wordings += _WORDINGS.get(name, ())
            names_card = any(
                pattern.search(text) for pattern in (_SUIT_NAME, _ORIENTATION, _OTHER_CARD)
            )
            if not (has_number or names_card or _RULE_ID.search(text)) and not any(
                _phrases_first_match_wins(wordings, text)
            ):
                yield f"the claim states nothing that rule {rule_id!r} supports"
        case AttributeSource(name="series"):
            series = sheet.clause.series or ""
            written = series if PLAIN_SERIES.fullmatch(series) else HAS_A_SERIES_NAME
            if not _mentions(written, _text_without_whole_quotes(claim, sheet)):
                yield "the claim does not state the series name"
        case AttributeSource(name=name) | BenchmarkSource(key=name):
            if _allowed_numbers(claim, sheet):
                if not has_number:
                    yield "the claim does not state the cited value"
            elif not _states_wording(name, text):
                yield f"the claim does not state {name!r}"
        case _:
            if not has_number:
                yield "the claim does not state the cited value"


def _facts_for_role(claim: Claim, sheet: FactSheet, role: str | None) -> list[Fraction]:
    allowed = _allowed_numbers(claim, sheet)
    if role in ("score", "points") and not isinstance(claim.source, RuleSource):
        return []
    match claim.source:
        case RuleSource(rule_id=rule_id):
            if role == "score":
                return [Fraction(sheet.rule_result.score)]
            if role == "points":
                return [Fraction(dict(sheet.rule_result.fired)[rule_id])]
            read = _cited_attributes(claim)
            return _attribute_numbers(sheet, [n for n in read if role in (n, _BARE_RATIO)])
        case AttributeSource(name=name) | BenchmarkSource(key=name):
            return [] if role in _TERMS and role != name else allowed
    return allowed


def _number_errors(claim: Claim, sheet: FactSheet) -> Iterator[str]:
    text = _statement(claim, sheet)
    money = isinstance(claim.source, PayoutSource) or _cited_attributes(claim) == (
        "original_issue_price",
    )
    for number in _numbers(text):
        role = _role(text, number)
        judged_by_card_check = role == "rank" and isinstance(claim.source, RuleSource)
        if judged_by_card_check:
            continue
        if number.value == _MAX_SCORE and _OUT_OF_BEFORE.search(text[: number.start]):
            continue
        written = number.written
        dollars = "$" in written or text[: number.start].endswith("$")
        if not any(number.states(fact) for fact in _facts_for_role(claim, sheet, role)):
            yield f"number {written[:40]!r} is not in the cited source (write amounts in digits)"
        elif _NOT_MONEY.search(written) if money else dollars:
            yield f"number {written[:40]!r} has the wrong unit"


def _stated_attributes(claim: Claim, sheet: FactSheet) -> set[str]:
    if isinstance(claim.source, AttributeSource):
        return {claim.source.name}
    text = _statement(claim, sheet)
    roles = {_role(text, number) for number in _numbers(text)}
    by_number = {
        name
        for name in _TERMS
        if name in roles or (_BARE_RATIO in roles and name in _cited_attributes(claim))
    }
    by_wording = {
        name for name, words in _WORDINGS.items() if any(_phrases_first_match_wins(words, text))
    }
    values = sheet.clause.attributes.model_dump(exclude_none=True)
    return (by_number | by_wording) & values.keys()


def _origin_errors(claim: Claim, sheet: FactSheet) -> Iterator[str]:
    if not isinstance(claim.source, AttributeSource | RuleSource):
        return
    text = _normalize(claim.text)
    said = {match[1].lower() for match in _ORIGIN_SUFFIX.finditer(text)}
    names = sorted(_stated_attributes(claim, sheet))
    origins = {origin(sheet.clause, name) for name in names}
    subject = f" on {', '.join(map(repr, names))}" if names else ""
    if other := _ORIGIN_WORDS.search(_ORIGIN_SUFFIX.sub(" ", text)):
        yield f"the claim may name an origin only as ', {SUPPLIED_BY_YOU}', not as {other[0]!r}"
    elif wrong := sorted(said - origins):
        yield f"the claim{subject} wrongly says {wrong[0]!r}"
    elif len(origins) > 1:
        yield f"the claim{subject} states values from different origins"
    else:
        for words in origins - said - {None}:
            yield f"the claim{subject} does not say {words!r}"
    text, no_cap_said = _SAID_NO_CAP.subn(" ", text)
    left_out = "participation_cap_multiple" in sheet.clause.user_left_out
    if re.search(r"\byou\s+said\b", text, re.IGNORECASE) or (no_cap_said and not left_out):
        yield f"the claim wrongly says {YOU_SAID_NO_CAP!r}"
    elif left_out and re.search(_NO_CAP_FOUND, text, re.IGNORECASE):
        yield f"the claim does not say {YOU_SAID_NO_CAP!r}"


def _citation_error(claim: Claim, sheet: FactSheet) -> str | None:
    match claim.source:
        case AttributeSource(name=name):
            clause = sheet.clause
            if name not in clause.evidence and name not in clause.user_supplied:
                return f"attribute {name!r} is not stated in the document"
        case RuleSource(rule_id=rule_id):
            if rule_id not in dict(sheet.rule_result.fired):
                return f"rule {rule_id!r} did not fire"
        case BenchmarkSource(key=key):
            if key not in BENCHMARK[sheet.clause.clause_type].model_fields_set:
                return f"benchmark {key!r} does not exist"
        case source:
            if sheet.payout is None:
                return "no payout was simulated"
            if source.holder and source.holder not in sheet.payout.payouts:
                return f"there are no {source.figure} for {source.holder!r}"
    return None


def _card_errors(claim: Claim, sheet: FactSheet) -> Iterator[str]:
    text = _statement(claim, sheet)
    card = sheet.card
    for suit in _SUIT_NAME.findall(text):
        if not suit.lower().startswith(card.suit.removesuffix("s")):
            yield f"suit {suit!r} is not the drawn suit"
    for number in _numbers(text):
        if _role(text, number) == "rank" and number.value != card.rank:
            yield f"rank {number.written!r} is not the drawn rank"
    for match in _CARD_WORD.finditer(text):
        word = match[1] or match[2]
        if word.lower() != "suit" and not any(_numbers(word)):
            yield f"rank {word!r} is not the drawn rank"
    for match in _ORIENTATION.finditer(text):
        shown = Orientation.upright if match["upright"] else Orientation.reversed
        if (shown is card.orientation) == bool(match["denied"]):
            yield f"orientation {match[0]!r} is not the drawn orientation"
    for match in _OTHER_CARD.finditer(text):
        yield f"card {match[0]!r} is not the drawn card"


def verify_paragraph(
    paragraph: Paragraph, sheet: FactSheet, document_text: str, policy: PolicyCheck | None
) -> VerifierReport:
    if policy is None:
        raise ValueError("a policy function is required")
    failures = []

    def fail(check: Check, claim: Claim, error: str) -> None:
        failures.append(
            CheckFailure(check=check, message=f"{error}: {claim.text[:_MAX_CLAIM_LENGTH]!r}")
        )

    cited, overlong = [], []
    for claim in paragraph.claims:
        if error := _citation_error(claim, sheet):
            fail(Check.citation, claim, error)
        elif len(claim.text) > _MAX_CLAIM_LENGTH:
            overlong.append(claim)
        else:
            cited.append(claim)
    for claim in overlong:
        fail(Check.evidence, claim, f"the claim is longer than {_MAX_CLAIM_LENGTH} characters")
    for check, errors_of in (
        (Check.citation, _origin_errors),
        (Check.evidence, partial(_evidence_errors, document_text=document_text)),
        (Check.number, _number_errors),
        (Check.polarity, _polarity_errors),
        (Check.card, _card_errors),
    ):
        for claim in cited:
            for error in errors_of(claim, sheet):
                fail(check, claim, error)
    violation = policy(" ".join(claim.text for claim in paragraph.claims))
    if violation is not None:
        message = f"the text breaks the policy: {violation}"
        failures.append(CheckFailure(check=Check.policy, message=message))
    return VerifierReport(passed=not failures, failures=tuple(failures))


def compose_verified(
    sheet: FactSheet, document_text: str, compose: Compose, policy: PolicyCheck | None
) -> Paragraph:
    if policy is None:
        raise ValueError("a policy function is required")
    failures: tuple[CheckFailure, ...] = ()
    for _ in range(1 + _MAX_REGENERATIONS):
        paragraph = compose(sheet, failures)
        failures = verify_paragraph(paragraph, sheet, document_text, policy).failures
        if not failures:
            return paragraph.model_copy(update={"is_fallback": False})
    template = render_template(sheet)
    report = verify_paragraph(template, sheet, document_text, policy)
    if not report.passed:
        raise ValueError(f"the template paragraph fails its checks: {report.failures[0].message}")
    return template
