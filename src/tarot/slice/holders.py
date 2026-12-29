import re
from fractions import Fraction
from typing import Any

from tarot.ontology.clauses import DragHolder, VetoMatter, VotingThreshold

_CHARTER = (
    r"(?:certificates? of (?:incorporation|designations?)|charter|articles of (?:incorporation|"
    r"association)|by-?laws|memorandum)"
)
_TERM = r"(?:dividends?|distributions?|liquidation|redemption|dissolution|winding[- ]up|voting|conversion)"
_THE_RIGHT_TO = (
    r"(?:(?:the|any)\s+)?(?:payments?|declaration|distributions?|rights?|amounts?)\s+"
    r"(?:of|upon|on|in|to receive)\s+"
)
_CORPORATE_ACTION = (
    r"(?:splits?|dividends?|combinations?|recapitalizations?|subdivisions?|reclassifications?"
    r"|reorganizations?|like|events?|transactions?)"
)
_NOT_A_MATTER = re.compile(
    r"\bby\b(?:(?!\b(?:holders?|stockholders?|shareholders?|preferred|common|not|shall|will|pay"
    r"|declare|redeem|repurchase|incur|sell|issue|create)\b)[^.;()]){0,120}?"
    r"\b(?:otherwise|other means|similar transaction)\b"
    r"|\bmerger,? (?:or )?consolidation,? or otherwise\b"
    rf"|\b{_TERM}(?:(?:,|,?\s+(?:and/or|and|or))\s+{_TERM})*"
    r"\s+(?:prices?|preferences?|rates?|rights?|amounts?|provisions?|proceeds)\b"
    rf"|\b(?:with respect to|as to|regarding|relating to)\s+(?:{_THE_RIGHT_TO})?{_TERM}\b"
    rf"(?:(?:,|,?\s+(?:and/or|and|or))\s+(?:{_THE_RIGHT_TO}|(?:up)?on\s+)?{_TERM}\b"
    r"(?!\s+of\s+(?:any|its|all|shares|stock)\b))*"
    r"|(?<!vote )\b(?:upon|on|in|in the event of)\s+(?:(?:the|any|a|such)\s+)?"
    r"(?:voluntary or involuntary\s+)?liquidation"
    r"(?:,?\s+(?:(?:and|or)\s+)?(?:dissolution|winding[- ]up))*\b"
    r"|\([^()]*\badjust\w*[^()]*\)"
    rf"|\badjust(?:ed|ments?)\b[^.;()]{{0,60}}?\b{_CORPORATE_ACTION}\b"
    rf"(?:(?:,|,?\s+(?:and|or))\s+(?:(?:stock|other|similar|any|the)\s+)*{_CORPORATE_ACTION}\b)*"
    r"|\bit being understood that\b[^.;]*",
    re.IGNORECASE,
)
_EXCEPTION_IN_BRACKETS = re.compile(
    r"\((?:other than|except|excluding|provided|but)\b"
    r"(?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)",
    re.IGNORECASE,
)
_LEADING_EXCEPTION = re.compile(r"^\W*except\b[^,;]*,", re.IGNORECASE)
_EXCEPTION = (
    r"(?:(?<=[\w)%\"',;]\s)(?:other than|except(?:ing)?(?!\s+as\b)|excluding|save for"
    r"|but(?!\s+(?:not limited|without limit))"
    r"|provided(?:,?\s+(?:however|further|that)\b,?)+)"
    r"|(?:;|\band)\s+(?:(?:the\s+)?(?:company|corporation|it)\s+)?may(?!\s+(?:not|only)\b))\b"
)
_SHORT_EXCEPTION = re.compile(rf"{_EXCEPTION}[^,;]*", re.IGNORECASE)
_LONG_EXCEPTION = re.compile(
    rf"{_EXCEPTION}(?:\s*\((?:i|a|x|1)\)[^;]*|(?:(?!\s\(\w{{1,4}}\)\s)[^;])*)", re.IGNORECASE
)
_SENTENCE_END = re.compile(
    r"(?<=[\w)%\"']{2})(?<!\s\d\d)\.\s+(?!\(?[A-Za-z]{1,4}[).]\s)(?=\W*[A-Z])"
)
_MATTERS: dict[VetoMatter, str] = {
    VetoMatter.amend_charter: (
        rf"\b(?:amend|alter|repeal|chang|modif|waiv|restat)\w*\b[^;]{{0,200}}?\b(?:{_CHARTER}"
        r"|(?:rights|preferences|privileges|powers)\b[^;]{0,60}?\b(?:preferred|series))"
        r"|\b(?:amend|repeal|modify)(?: or (?:amend|repeal|modify))?\s+"
        r"(?:the proviso set forth in\s+)?(?:this\s+)?section\b"
        rf"|\b{_CHARTER}\b[^;]{{0,80}}?\b(?:amended|altered|repealed|changed|modified)\b"
    ),
    VetoMatter.new_senior_security: (
        r"\b(?:authori[sz]|creat|issu|designat|reclassif)\w*\b[^;]{0,250}?\b(?:senior|prior to"
        r"|superior|parity|pari passu|preference over|priority over|in preference to)\b"
    ),
    VetoMatter.change_board_size: (
        r"\b(?:number|size)\s+of\s+(?:the\s+)?(?:authorized\s+)?(?:members\s+of\s+)?(?:the\s+)?"
        r"(?:corporation's\s+|company's\s+)?(?:directors|board)\b"
        r"|\bboard(?:\s+of\s+directors)?\s+size\b"
    ),
    VetoMatter.dividends: r"\bdividends?\b",
    VetoMatter.liquidation_or_sale: (
        r"\b(?:liquidat(?:e|es|ing|ion)|dissolv\w+|dissolution|wind(?:ing)?[- ]up|merge[rs]?"
        r"|consolidat(?:e|es|ing|ions?)|(?:merged|consolidated) (?:with|into)"
        r"|change (?:of|in) control|asset transfer"
        r"|acquisition(?!\s+(?:by the|of (?:another|other|any|an?|all|shares|stock|securities"
        r"|equity|capital|assets))\b))\b"
        r"|\b(?:sale|sell|lease|dispos\w+|transfer|convey\w*)\b[^;]{0,120}?"
        r"\b(?:substantially all|all of (?:its|the|their)\b[^;,]{0,40}?"
        r"\b(?:assets|property|properties|business))\b"
        r"|\b(?:sale|sell|dispos\w+|transfer)\s+(?:of\s+)?the (?:company|corporation)\b"
        r"(?!'s?\s+(?:stock|shares|securities|capital|equity))"
    ),
    VetoMatter.debt_above_threshold: r"\b(?:indebtedness|debts?|borrow\w*)\b",
    VetoMatter.redemption: r"\b(?:redeem\w*|redemptions?|repurchas\w*)\b",
}
_NEEDS_CONSENT = re.compile(
    r"\b(?:shall not|may not|will not|cannot|none of|without|consent|approval|affirmative vote"
    r"|veto|protective provisions?)\b",
    re.IGNORECASE,
)
_NO_CONSENT_NEEDED = re.compile(
    r"\b(?:no|not|without)\b[^.;]{0,25}?\b(?:require|need)\w*\b"
    r"|\bmay\b[^.;]{0,120}?\bwithout\b[^.;]{0,60}?\b(?:consent|approval|vote)\b"
    r"|\bno\s+(?:veto|protective provisions?|consent|approval)\b",
    re.IGNORECASE,
)
_CONSENT_OF_DIRECTORS = re.compile(
    r"\b(?:consent|approval|vote) of (?:the |a majority of the |at least \w+ of the )?"
    r"(?:board|directors?|[\w-]+ directors?)\b",
    re.IGNORECASE,
)
_HOLDERS = re.compile(r"\b(?:holders?|stockholders?|shareholders?|preferred)\b", re.IGNORECASE)

_HALF = r"(?:50(?:\.0+)?\s*%|fifty\s+percent(?:\s*\(\s*50(?:\.0+)?\s*%\s*\))?|one[- ]half)"
_MAJORITY = re.compile(
    rf"\b(?:(?:a|the|simple)\s+majority\b|majority\s+of\b"
    rf"|(?:at\s+least|not\s+less\s+than|more\s+than|over)\s+{_HALF})",
    re.IGNORECASE,
)
_SUPERMAJORITY = re.compile(
    r"\bsuper-?\s?majority\b|\btwo[- ]thirds\b|\bthree[- ](?:fourths|quarters)\b"
    r"|(?<![\d/])(?:2\s*/\s*3|3\s*/\s*4)(?![\d/])",
    re.IGNORECASE,
)
_PERCENT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)(?:\s*[- ]?\s*2/3)?\s*(?:%|percent\b)", re.I)
_OF_COMMON = re.compile(
    r"\b(?:majority|%|percent|thirds)\)?\s+of\s+(?:the\s+)?(?:then[- ])?(?:issued and\s+)?"
    r"(?:outstanding\s+)?(?:shares\s+of\s+)?(?:the\s+)?common\b",
    re.IGNORECASE,
)

_SHARE = (
    r"(?:majority|supermajority|%|percent|two[- ]thirds|thirds|requisite|required|holders|vote"
    r"|consent|approval|approved by|approve)"
)
_TRIGGERS: dict[DragHolder, re.Pattern[str]] = {
    DragHolder.board: re.compile(r"\bboard\b", re.IGNORECASE),
    DragHolder.preferred_majority: re.compile(
        rf"{_SHARE}[^.;]{{0,120}}?\b(?:preferred|series [a-z])\b", re.IGNORECASE
    ),
    DragHolder.common_majority: re.compile(
        rf"{_SHARE}[^.;]{{0,120}}?\bcommon\b(?! stock (?:basis|issu))", re.IGNORECASE
    ),
}
_TRIGGERS_THE_DRAG = re.compile(
    r"\b(?:approv\w+|consent\w*|elect\w*|vote[sd]?|propos\w+|request\w*|decid\w+|requir\w+"
    r"|agree\w*|accept\w*|majority)\b",
    re.IGNORECASE,
)
_NOT_A_TRIGGER = re.compile(
    r"\b(?:without|regardless of|other than|not require|no|need not|instead of|except)\b",
    re.IGNORECASE,
)
_NEAR = 150

_FOUNDER = r"\b(?:founders?|key holders?)\b"
_CARVED_OUT = (
    r"\b(?:except\w*|exclud\w+|exempt\w*|carve[- ]?outs?|other than|(?:shall|does|do|will|are|is)"
    r" not (?:apply|be (?:subject|bound|required|obligated)|subject|bound|required|obligated))\b"
)
_NOT_CARVED_OUT = (
    rf"\b(?:no|without(?: any)?)\s+(?:{_FOUNDER}\s+)?(?:carve[- ]?outs?|exceptions?|exemptions?"
    rf"|exclusions?)\b"
    rf"|{_FOUNDER}[^.;]{{0,40}}?\b(?:are|is|shall be|will be)\s+(?:also\s+|equally\s+|fully\s+)?"
    rf"(?:subject|bound|required|obligated|included)\b"
    rf"|\bincluding\s+(?:all\s+|the\s+|each\s+)?{_FOUNDER}"
)
_CARVED = re.compile(
    rf"{_FOUNDER}[^.;]{{0,80}}?{_CARVED_OUT}|{_CARVED_OUT}[^.;]{{0,80}}?{_FOUNDER}", re.IGNORECASE
)
_NOT_CARVED = re.compile(_NOT_CARVED_OUT, re.IGNORECASE)


def matters_named(text: str, exception: re.Pattern[str] = _LONG_EXCEPTION) -> set[VetoMatter]:
    listed = _LEADING_EXCEPTION.sub(" ", _EXCEPTION_IN_BRACKETS.sub(" ", text))
    listed = exception.sub(" ", _NOT_A_MATTER.sub(" ", listed))
    return {matter for matter, words in _MATTERS.items() if re.search(words, listed, re.IGNORECASE)}


def threshold_named(text: str) -> set[VotingThreshold]:
    found: set[VotingThreshold] = set()
    if _SUPERMAJORITY.search(text):
        found.add(VotingThreshold.supermajority)
    if _MAJORITY.search(text):
        found.add(VotingThreshold.majority)
    for match in _PERCENT.finditer(text):
        percent = Fraction(match[1])
        if percent > 50:
            found.add(VotingThreshold.supermajority)
    return found


def holders_named(text: str) -> set[DragHolder]:
    return {holder for holder, words in _TRIGGERS.items() if words.search(text)}


def _unsupported_matters(value: Any, quote: str, sentence: str) -> str | None:
    if _NO_CONSENT_NEEDED.search(sentence) or _CONSENT_OF_DIRECTORS.search(sentence):
        return "the sentence does not give these holders a veto"
    if not (_NEEDS_CONSENT.search(sentence) and _HOLDERS.search(sentence)):
        return "the text around the quote does not ask for the consent of holders"
    if _SENTENCE_END.search(quote):
        return "the quote runs into the next sentence"
    for exception in (_SHORT_EXCEPTION, _LONG_EXCEPTION):
        named = matters_named(quote, exception)
        if not set(value) <= named:
            return "the quote does not name every matter in the value"
        if named - set(value):
            return "the quote names a matter that the value leaves out"
    return None


def _unsupported_threshold(value: Any, quote: str, sentence: str) -> str | None:
    if _OF_COMMON.search(quote) or not _HOLDERS.search(sentence):
        return "the quote does not give the vote of the preferred holders"
    if threshold_named(quote) != {value}:
        return "the quote does not clearly state this voting threshold"
    return None


def _unsupported_holders(value: Any, quote: str, before: str, after: str) -> str | None:
    if not _TRIGGERS_THE_DRAG.search(" ".join((before[-_NEAR:], quote, after[:_NEAR]))):
        return "the quote does not say whose approval triggers the sale"
    if _NOT_A_TRIGGER.search(" ".join((before[-40:], quote))):
        return "the sentence limits or denies this approval"
    if holders_named(quote) != set(value):
        return "the quote does not name exactly these holders"
    if holders_named(" ".join((before[-_NEAR:], quote, after[:_NEAR]))) != set(value):
        return "the sentence names another group whose approval counts"
    return None


def _unsupported_carve_out(value: Any, quote: str) -> str | None:
    denied = _NOT_CARVED.search(quote) is not None
    stated = _CARVED.search(_NOT_CARVED.sub(" ", quote)) is not None
    if denied == stated or stated is not value:
        return "the quote does not clearly say whether founders are carved out"
    return None


def unsupported_choice(name: str, value: Any, quote: str, before: str, after: str) -> str | None:
    sentence = " ".join((before, quote, after))
    match name:
        case "veto_matters":
            return _unsupported_matters(value, quote, sentence)
        case "voting_threshold":
            return _unsupported_threshold(value, quote, sentence)
        case "trigger_holders":
            return _unsupported_holders(value, quote, before, after)
        case "founder_carve_outs":
            return _unsupported_carve_out(value, quote)
    return None
