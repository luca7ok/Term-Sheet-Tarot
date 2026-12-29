import re
from collections.abc import Iterator
from decimal import Context, Decimal, localcontext
from fractions import Fraction
from typing import NamedTuple

from tarot.slice.verify import _NOT_MONEY, _numbers

_DOLLARS = frozenset({"USD", "CAD", "AUD", "NZD", "SGD", "HKD", "TWD", "MXN", "BRL"})
_SYMBOLS = {
    "$": _DOLLARS,
    "\u20ac": frozenset({"EUR"}),
    "\u00a3": frozenset({"GBP"}),
    "\u00a5": frozenset({"JPY", "CNY"}),
}
_PREFIXES = {
    "US": "USD",
    "C": "CAD",
    "CA": "CAD",
    "CAN": "CAD",
    "CDN": "CAD",
    "A": "AUD",
    "AU": "AUD",
    "AUS": "AUD",
    "NZ": "NZD",
    "S": "SGD",
    "SG": "SGD",
    "HK": "HKD",
    "NT": "TWD",
    "MX": "MXN",
    "R": "BRL",
}
_COUNTRIES = {
    "us": "USD",
    "united states": "USD",
    "american": "USD",
    "canadian": "CAD",
    "australian": "AUD",
    "new zealand": "NZD",
    "singapore": "SGD",
    "hong kong": "HKD",
    "taiwan": "TWD",
    "swiss": "CHF",
    "mexican": "MXN",
    "japanese": "JPY",
    "british": "GBP",
}
_UNITS = {
    "dollar": _DOLLARS,
    "euro": frozenset({"EUR"}),
    "pound": frozenset({"GBP"}),
    "yen": frozenset({"JPY"}),
    "franc": frozenset({"CHF"}),
    "peso": frozenset({"MXN"}),
}
CODES = "USD|EUR|GBP|CHF|CAD|AUD|NZD|SGD|HKD|TWD|JPY|SEK|NOK|DKK|PLN|RON|INR|ILS|BRL|MXN|CNY"
_SYMBOL = "[$\u20ac\u00a3\u00a5]"
_COUNTRY = r"u\.\s?s\.|us|" + "|".join(name for name in _COUNTRIES if name != "us")
_MARK_BEFORE = re.compile(
    rf"(?:(?<![A-Za-z])(?i:(?P<code>{CODES})|(?P<country>{_COUNTRY}))\s)?"
    rf"(?P<attached>[A-Za-z][A-Za-z.]*)?(?P<symbol>{_SYMBOL})\s?$"
    rf"|(?<![A-Za-z])(?i:(?P<alone>{CODES}))\s?$"
)
_MARK_AFTER = re.compile(
    rf"\s?\(?(?:in\s)?(?:"
    rf"(?i:(?P<code>{CODES}))\b(?!\s?{_SYMBOL}?\s?\d)"
    rf"|(?:(?i:(?P<country>{_COUNTRY}))\s|(?P<other>[A-Z][a-z]+)\s)?"
    rf"(?i:(?P<unit>{'|'.join(_UNITS)})s?(?:\ssterling)?)\b"
    rf"|(?i:(?P<adjective>{_COUNTRY}))(?=\))"
    r")\)?"
)
_LONGEST_MARK = 40
_DIGITS = re.compile(r"\d[\d,]*(?:\.(\d+))?")
_MORE_DIGITS = re.compile(
    r"(?:[.,'_]?\d+|[,']?\s(?:\d{3}|0\d?)(?![\d%]|\s%|\.\d+\s?%))+", re.IGNORECASE
)
_THOUSANDS_OR_DECIMALS = re.compile(r"[1-9]\d{0,2}\.\d{3}")
_UNREAD_UNIT = re.compile(
    r"\s?(?:-\s?(?:hundred|thousand|million|billion|trillion|k|mm?|bn|b)"
    r"|hundreds|thousands|millions|billions|trillions|thou|mil|mill|mio|mln|mrd|tn|trn"
    r"|crores?|cr|lakhs?|lacs?)\b",
    re.IGNORECASE,
)

SCALED_ELSEWHERE = re.compile(
    r"\bin\s(?:(?:u\.?s\.?\s)?(?:dollars|\$)\s?)?(?:thousands|millions|billions|'?000'?s?)\b"
    r"|\(\s?\$?\s?'?000'?s?\s?\)",
    re.IGNORECASE,
)
CUT_SHORT = "the number is not written in a way that can be read safely"
AMBIGUOUS = "the number may be written with a decimal point or with a dot between thousands"
UNKNOWN_CURRENCY = "the currency is not clear"


class Amount(NamedTuple):
    start: int
    stop: int
    outer_start: int
    outer_stop: int
    value: Fraction
    currencies: frozenset[str] | None
    unit: Fraction
    problem: str | None


def _marked_before(text: str, start: int) -> tuple[int, frozenset[str] | None]:
    mark = _MARK_BEFORE.search(text, max(0, start - _LONGEST_MARK), start)
    if mark is None:
        return start, None
    if mark["alone"]:
        return mark.start(), frozenset({mark["alone"].upper()})
    possible = _SYMBOLS[mark["symbol"]]
    attached = mark["attached"] or ""
    key = attached.replace(".", "").upper()
    if attached.islower() and len(key) == 1:
        pass
    elif key in CODES.split("|") or (key in _PREFIXES and mark["symbol"] == "$"):
        possible &= {_PREFIXES.get(key, key)}
    elif re.fullmatch(r"[A-Z][A-Za-z.]{0,3}", attached):
        possible = frozenset()
    if mark["code"]:
        possible &= {mark["code"].upper()}
    if mark["country"]:
        possible &= {_country(mark["country"])}
    return mark.start(), possible


def _country(name: str) -> str:
    return _COUNTRIES[re.sub(r"\.\s?", "", name).lower()]


def _marked_after(text: str, stop: int) -> tuple[int, frozenset[str] | None]:
    mark = _MARK_AFTER.match(text, stop)
    if mark is None:
        return stop, None
    if mark["code"]:
        return mark.end(), frozenset({mark["code"].upper()})
    if mark["adjective"]:
        return mark.end(), frozenset({_country(mark["adjective"])})
    if mark["other"]:
        return mark.end(), frozenset()
    possible = _UNITS[mark["unit"].lower()]
    return mark.end(), possible & {_country(mark["country"])} if mark["country"] else possible


def currency_of(possible: frozenset[str]) -> str | None:
    if len(possible) == 1:
        return min(possible)
    return next((default for default in ("USD", "JPY") if default in possible), None)


def amounts(text: str) -> Iterator[Amount]:
    read_to = 0
    for number in _numbers(text):
        if number.start < read_to or number.value is None or number.value <= 0:
            continue
        written = number.written.lstrip("$")
        if _NOT_MONEY.search(written):
            continue
        stop = number.start + len(number.written)
        digits = _DIGITS.search(written)
        unit, problem = Fraction(1), None
        if digits:
            base = Fraction(digits[0].replace(",", ""))
            scale = number.value / base if base else Fraction(1)
            unit = scale / 10 ** len(digits[1] or "")
            if written[-1].isdigit():
                if more := _MORE_DIGITS.match(text, stop):
                    stop, problem = more.end(), CUT_SHORT
                elif _THOUSANDS_OR_DECIMALS.fullmatch(written):
                    problem = AMBIGUOUS
                if _UNREAD_UNIT.match(text, stop):
                    problem = CUT_SHORT
        read_to = stop
        outer_start, before = _marked_before(text, number.start + number.written.find(written))
        outer_stop, after = _marked_after(text, stop)
        possible = before if after is None else after if before is None else before & after
        if possible is not None and currency_of(possible) is None:
            problem = problem or UNKNOWN_CURRENCY
        yield Amount(
            number.start, stop, outer_start, outer_stop, number.value, possible, unit, problem
        )


def decimal_text(value: Fraction) -> str | None:
    with localcontext(Context(prec=60)):
        exact = Decimal(value.numerator) / Decimal(value.denominator)
    if Fraction(exact) != value:
        return None
    text = f"{exact:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text
