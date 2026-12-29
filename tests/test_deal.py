import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from pydantic import ValidationError
from test_mcp_server import call, make_deps, refusal
from test_slice import ONE_X, ONE_X_REPLY, FilingWithFakeModel, quoted

from tarot import traces
from tarot.ingest.parse import parse_and_store
from tarot.ingest.second_reader import PageReading
from tarot.llm import LlmClient
from tarot.schemas import DocumentSource, Page, PageEngine, Span, Status, TraceRecord
from tarot.schemas.deal import DealTerm, DealTermName
from tarot.slice.deal import DealRejected, extract_deal, supply, typed_value

FULL = """TERM SHEET
Company: Acme Robotics, Inc.
Round: Series A Preferred Stock financing
Investment Amount: $2,000,000 in new money
Pre-Money Valuation: $8,000,000 on a fully diluted basis
Post-Money Valuation: $10,000,000 at closing
Price Per Share: $1.25 for each share
Shares sold at closing: 1,600,000 shares of new stock
Fully Diluted Shares: 8,000,000 in total
"""
REPLY = {
    "company_name": quoted("Acme Robotics, Inc.", "Company: Acme Robotics, Inc."),
    "round": quoted("Series A", "Round: Series A"),
    "series": quoted("Series A", "Series A Preferred Stock"),
    "invested": quoted("2000000", "Investment Amount: $2,000,000"),
    "pre_money": quoted("8000000", "Pre-Money Valuation: $8,000,000"),
    "post_money": quoted("10000000", "Post-Money Valuation: $10,000,000"),
    "share_price": quoted("1.25", "Price Per Share: $1.25"),
    "shares_purchased": quoted("1600000", "Shares sold at closing: 1,600,000 shares"),
    "fully_diluted_shares": quoted("8000000", "Fully Diluted Shares: 8,000,000"),
}
VALUATIONS = ("pre_money", "post_money")


class Chunk:
    def __init__(self, text, start):
        self.text, self.span = text, Span(start=start, end=start + len(text))


def model(*replies):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        reply = replies[min(len(requests), len(replies)) - 1]
        content = reply if isinstance(reply, str) else json.dumps(reply)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return LlmClient(httpx.Client(transport=httpx.MockTransport(handler))), requests


def read(text, *replies, pages=(), read_again=None):
    client, requests = model(*replies)
    deal, readings = extract_deal(
        text,
        [Chunk(text, 0)],
        document_id="d",
        client=client,
        count_tokens=lambda t: len(t.split()),
        pages=pages,
        read_again=read_again,
    )
    return deal, readings, requests


def without(text, reply, *names):
    lines = {"pre_money": "Pre-Money", "post_money": "Post-Money", "invested": "Investment"}
    kept = [x for x in text.splitlines() if not any(x.startswith(lines[n]) for n in names)]
    return "\n".join(kept) + "\n", {k: v for k, v in reply.items() if k not in names}


def test_a_full_term_sheet_gives_every_term_with_its_quote():
    deal, _, requests = read(FULL, REPLY)

    assert (deal.status, deal.missing, deal.conflict) == (Status.ok, (), None)
    assert deal.ownership == Decimal("0.2")
    for name, term in deal.terms.items():
        assert term.status is Status.ok
        assert term.stated.value == REPLY[name]["value"]
        assert term.stated.evidence.is_verbatim(FULL)
        assert not term.user_supplied
    assert deal.terms["invested"].stated.currency == "USD"
    assert deal.terms["shares_purchased"].stated.currency is None
    assert len(requests) == 1


def test_no_valuation_is_listed_as_missing_and_ownership_is_not_computed():
    deal, _, _ = read(*without(FULL, REPLY, *VALUATIONS))
    assert deal.missing == VALUATIONS
    assert deal.status is Status.missing_evidence
    assert (deal.ownership, deal.ownership_reason) == (None, "the valuation is not stated")


@pytest.mark.parametrize(
    "written", ["$5 million", "$5,000,000", "US$5.0M", "USD 5,000,000", "5 million dollars"]
)
def test_the_same_amount_written_in_different_ways(written):
    text = f"Investment Amount: {written} at closing\n"
    reply = {"invested": quoted("5000000", f"Investment Amount: {written}")}
    stated = read(text, reply)[0].terms["invested"].stated
    assert (stated.value, stated.currency) == ("5000000", "USD")


def test_an_amount_written_in_words_and_digits_is_one_amount():
    quote = "Investment Amount: Five Million Dollars ($5,000,000)"
    deal, _, _ = read(f"{quote}\n", {"invested": quoted("5000000", quote)})
    assert deal.terms["invested"].stated.value == "5000000"


def test_disagreeing_numbers_are_a_conflict_until_one_is_corrected():
    text = FULL.replace("$10,000,000", "$11,000,000")
    reply = REPLY | {"post_money": quoted("11000000", "Post-Money Valuation: $11,000,000")}
    deal, _, _ = read(text, reply)

    assert deal.status is Status.conflict_detected
    assert deal.conflict.stated_post_money == Decimal(11_000_000)
    assert deal.conflict.computed_post_money == Decimal(10_000_000)
    assert deal.missing == ("invested", "pre_money", "post_money")
    assert deal.ownership is None
    fixed = supply(deal, [("post_money", typed_value(deal, "post_money", "10000000", None))])
    assert (fixed.status, fixed.conflict, fixed.missing) == (Status.ok, None, ())
    assert fixed.ownership == Decimal("0.2")
    kept = supply(deal, [("post_money", typed_value(deal, "post_money", "11000000", None))])
    assert kept.status is Status.conflict_detected


@pytest.mark.parametrize(
    ("pre", "invested", "post", "status"),
    [
        ("$8M", "$2.4M", "$10M", Status.ok),
        ("$8M", "$2.5M", "$10M", Status.ok),
        ("$8M", "$2.6M", "$10M", Status.conflict_detected),
        ("$8.0M", "$2.4M", "$10.0M", Status.conflict_detected),
        ("$8,000,000", "$2,000,000", "$10,000,001", Status.conflict_detected),
    ],
)
def test_only_rounding_in_the_last_stated_digit_is_allowed(pre, invested, post, status):
    written = {
        "pre_money": f"Pre-Money: {pre}",
        "invested": f"Investment: {invested}",
        "post_money": f"Post-Money: {post}",
    }
    reply = {n: quoted(q.split("$")[1].replace("M", " million"), q) for n, q in written.items()}
    deal, _, _ = read("\n".join(written.values()) + "\n", reply)
    found = Status.conflict_detected if deal.conflict else Status.ok
    assert found is status


def test_ownership_from_pre_money_and_the_invested_amount_is_exact():
    deal, _, _ = read(*without(FULL, REPLY, "post_money"))
    assert deal.ownership == Decimal("0.2")
    assert deal.missing == ()


def test_an_investment_above_the_post_money_valuation_gives_no_ownership():
    text, reply = without(FULL, REPLY, "pre_money")
    text = text.replace("$2,000,000", "$12,000,000")
    reply["invested"] = quoted("12000000", "Investment Amount: $12,000,000")
    deal, _, _ = read(text, reply)
    assert deal.ownership is None
    assert deal.status is Status.needs_review
    assert deal.missing == ("invested", "post_money")


@pytest.mark.parametrize("replies", [{}, {"pre_money": quoted("8000000", "Valuation: $8,000,000")}])
def test_a_plain_valuation_needs_review_and_can_be_named_by_the_user(replies):
    text = "Investment Amount: $2,000,000\nValuation: $8,000,000\n"
    reply = {"invested": quoted("2000000", "Investment Amount: $2,000,000")} | replies
    deal, _, _ = read(text, reply)

    for name in VALUATIONS:
        assert deal.terms[name].status is Status.needs_review
        assert "pre-money or post-money" in deal.terms[name].reason
        assert name in deal.missing
    assert deal.ownership is None
    named = supply(deal, [("pre_money", typed_value(deal, "pre_money", "8000000", None))])
    assert named.terms["pre_money"].stated.evidence.is_verbatim(text)
    assert not named.terms["pre_money"].user_supplied
    assert named.ownership == Decimal("0.2")


@pytest.mark.parametrize(
    ("name", "value", "quote"),
    [
        ("invested", "500000", "Investment Amount: $5,000,000"),
        ("invested", "5000", "Investment Amount: $5,000"),
        ("invested", "5000000", "Investment Amount: up to $5,000,000"),
        ("invested", "3000000", "Investment Amount: $3,000,000"),
        ("invested", "8000000", "Pre-Money Valuation: $8,000,000"),
        ("invested", "20", "Investment Amount: 20%"),
        ("post_money", "8000000", "Pre-Money Valuation: $8,000,000"),
        ("pre_money", "8000000", "$8,000,000"),
        ("pre_money", "8000000", "Pre-Money Valuation: $8,000,000 or $9,000,000"),
        ("share_price", "2.5", "Conversion price per share: $2.50"),
        ("shares_purchased", "1600000", "Shares sold: $1,600,000"),
        ("shares_purchased", "15", "Shares sold: 1.5 shares"),
        ("company_name", "the Company", "the Company"),
        ("company_name", "Beta LLC", "Company: Acme"),
        ("company_name", "Big Ventures LP", "Big Ventures LP"),
        ("invested", "1000000", "aggregate of $1,000,000 of notes"),
        ("invested", "25000", "aggregate costs of $25,000"),
        ("share_price", "0.0001", "par value $0.0001 per share"),
        ("round", "Growth", "Round: Growth"),
        ("invested", "5000000", "not in the text"),
    ],
)
def test_a_quote_that_does_not_state_its_value_needs_review(name, value, quote):
    text = (
        "Investment Amount: $5,000,000\nInvestment Amount: up to $5,000,000\n"
        "Investment Amount: $3,000,000 to $4,000,000\nInvestment Amount: 20%\n"
        "Pre-Money Valuation: $8,000,000 or $9,000,000\nConversion price per share: $2.50\n"
        "Shares sold: $1,600,000\nShares sold: 1.5 shares\nCompany: Acme\nthe Company\n"
        "Round: Growth\nInvestor: Big Ventures LP, lead investor in the Company\n"
        "An aggregate of $1,000,000 of notes will convert\nThe Company pays aggregate costs of "
        "$25,000\npar value $0.0001 per share\n"
    )
    deal, _, requests = read(text, {name: quoted(value, quote)})
    assert deal.terms[name].status is Status.needs_review
    assert deal.terms[name].reason
    assert len(requests) == 2


def test_a_wrong_reply_is_corrected_once():
    wrong = REPLY | {"invested": quoted("200000", "Investment Amount: $2,000,000")}
    deal, _, requests = read(FULL, wrong, REPLY)
    assert deal.status is Status.ok
    assert "invested: the value is not the amount" in requests[1]["messages"][-1]["content"]


def test_a_value_that_changes_between_replies_needs_review():
    text = FULL + "Investment Amount: $3,000,000\n"
    broken = {"round": quoted("x", "y")}
    second = REPLY | {"invested": quoted("3000000", "Investment Amount: $3,000,000")}
    deal, _, _ = read(text, REPLY | broken, second)
    assert deal.terms["invested"].status is Status.needs_review


def test_an_unusable_reply_leaves_every_term_in_review():
    deal, _, _ = read(FULL, "not json")
    assert {term.status for term in deal.terms.values()} == {Status.needs_review}


def test_two_parts_of_a_long_document_that_disagree_are_a_conflict():
    first = "Investment Amount: $2,000,000\n"
    second = "Investment Amount: $3,000,000\n"
    text = first + second
    client, _ = model(
        {"invested": quoted("2000000", first.strip())},
        {"invested": quoted("3000000", second.strip())},
    )
    deal, _ = extract_deal(
        text,
        [Chunk(first, 0), Chunk(second, len(first))],
        document_id="d",
        client=client,
        count_tokens=lambda _: 2000,
    )
    term = deal.terms["invested"]
    assert term.status is Status.conflict_detected
    assert [c.value for c in term.candidates] == ["2000000", "3000000"]
    chosen = supply(deal, [("invested", typed_value(deal, "invested", "3000000", "USD"))])
    assert chosen.terms["invested"].stated.evidence.quote == second.strip()


def test_another_currency_is_shown_as_stated():
    text = FULL.replace("$", "\u20ac")
    reply = json.loads(json.dumps(REPLY, ensure_ascii=False).replace("$", "\u20ac"))
    deal, _, _ = read(text, reply)
    assert deal.terms["invested"].stated.currency == "EUR"
    assert deal.terms["invested"].stated.value == "2000000"
    assert deal.ownership == Decimal("0.2")


def test_amounts_in_two_currencies_give_no_ownership():
    text, reply = without(FULL, REPLY, "post_money")
    text = text.replace("Amount: $", "Amount: \u20ac")
    reply["invested"] = quoted("2000000", "Investment Amount: \u20ac2,000,000")
    deal, _, _ = read(text, reply)
    assert deal.ownership is None
    assert "different currencies" in deal.ownership_reason


@pytest.mark.parametrize(
    ("again", "status"),
    [
        (FULL, Status.ok),
        (FULL.replace("$2,000,000", "$7,000,000"), Status.needs_review),
        (None, Status.needs_review),
    ],
)
def test_a_number_from_a_scanned_page_is_read_twice(again, status):
    page = Page(
        number=1,
        engine=PageEngine.paddleocr_vl,
        span=Span(start=0, end=len(FULL)),
        image="a" * 64 + "-page-1.png",
    )
    reader = None if again is None else lambda image: PageReading(text=again)
    deal, readings, _ = read(FULL, REPLY, pages=(page,), read_again=reader)
    assert deal.terms["invested"].status is status
    assert deal.terms["company_name"].status is Status.ok
    assert bool(readings) is (again is not None)


@pytest.mark.parametrize(
    ("name", "value", "currency", "message"),
    [
        ("invested", "a lot", None, "must be one amount"),
        ("invested", "0", "USD", "must be one amount above zero"),
        ("invested", "-5", "USD", "must be one amount above zero"),
        ("invested", "$5", "EUR", "written in USD, not in EUR"),
        ("invested", "5", "XXX", "not a known currency"),
        ("invested", "5", None, "say which currency"),
        ("shares_purchased", "1.5", None, "whole number"),
        ("company_name", "  ", None, "must not be blank"),
    ],
)
def test_a_typed_value_that_is_refused(name, value, currency, message):
    deal, _, _ = read("Nothing here.\n", {})
    with pytest.raises(DealRejected, match=message):
        typed_value(deal, DealTermName(name), value, currency)


def test_a_term_that_is_not_in_doubt_cannot_be_changed():
    deal, _, _ = read(FULL, REPLY)
    with pytest.raises(DealRejected, match="not in doubt"):
        supply(deal, [("invested", typed_value(deal, "invested", "3000000", None))])


def test_a_term_must_say_where_its_value_comes_from():
    typed = {"value": "5", "currency": "USD"}
    with pytest.raises(ValidationError, match="has a quote unless"):
        DealTerm(status="ok", stated=typed)
    with pytest.raises(ValidationError, match="if and only if it is ok"):
        DealTerm(status="needs_review", stated=typed, user_supplied=True)


RUN = {"document_id": "d", "run_id": "r1"}


def stored(tmp_path, text, reply):
    deps = make_deps(tmp_path)
    (tmp_path / "d.txt").write_text(text)
    parse_and_store(deps.store, tmp_path / "d.txt", "d", DocumentSource.UPLOAD)
    deps.llm, _ = model(reply)
    return deps


def test_tools_extract_and_then_record_what_the_user_types(tmp_path):
    text, reply = without(FULL, REPLY, *VALUATIONS)
    deps = stored(tmp_path, text, reply)
    first = call(deps, "extract_deal_terms", **RUN).structured_content["deal"]
    assert first["missing"] == [*VALUATIONS]

    typed = {"name": "post_money", "value": "10000000"}
    second = call(deps, "supply_deal_term", **RUN, **typed).structured_content["deal"]
    assert second["terms"]["post_money"]["user_supplied"] is True
    assert second["terms"]["post_money"]["stated"]["currency"] == "USD"
    assert second["ownership"] == "0.2"
    last = call(deps, "supply_deal_term", **RUN, name="post_money", value="$20 million")
    assert last.structured_content["deal"]["ownership"] == "0.1"
    records = traces.read("r1", deps.runs)
    assert [r.step for r in records] == [
        "extract_deal_terms",
        "supply_deal_term",
        "supply_deal_term",
    ]
    assert records[0].output["deal"] == first
    assert records[1].input == RUN | typed | {"currency": None}


def test_a_refused_deal_value_logs_nothing(tmp_path):
    deps = stored(tmp_path, FULL, REPLY)
    assert "has no deal terms" in refusal(
        stored_run(deps), "supply_deal_term", **RUN, name="invested", value="5"
    )
    call(deps, "extract_deal_terms", **RUN)
    before = traces.read("r1", deps.runs)
    for name, value in (("invested", "3000000"), ("exit_value", "5")):
        assert call(deps, "supply_deal_term", **RUN, name=name, value=value).is_error
    assert traces.read("r1", deps.runs) == before


def stored_run(deps):
    record = TraceRecord(
        run_id="r1",
        document_id="d",
        step="note",
        status=Status.ok,
        input={},
        output={},
        created_at=datetime.now(UTC),
    )
    traces.append(record, deps.runs)
    return deps


def test_a_model_that_is_down_stores_nothing(tmp_path):
    deps = stored(tmp_path, FULL, REPLY)

    def down(request):
        raise httpx.ConnectError("refused")

    deps.llm = LlmClient(httpx.Client(transport=httpx.MockTransport(down)))
    assert "language model is unavailable" in refusal(deps, "extract_deal_terms", **RUN)
    assert not deps.runs.exists()


CLAUSE = RUN | {"clause_id": "d/liquidation_preference/1", "exit_value": "10000000"}


@pytest.mark.parametrize(
    ("deal_text", "reply", "status", "reason"),
    [
        (*without(FULL, REPLY), "ok", None),
        (
            *without(FULL, REPLY, *VALUATIONS),
            "missing_evidence",
            "payout skipped: the valuation is not stated",
        ),
        (
            *without(FULL, REPLY, "invested"),
            "missing_evidence",
            "payout skipped: the invested amount is not settled",
        ),
    ],
)
def test_the_payout_uses_the_deal_terms_or_says_why_not(tmp_path, deal_text, reply, status, reason):
    sections = (ONE_X, "Section 9 Deal. Terms.\n" + deal_text)
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, *sections)
    filing.run()
    filing.deps.llm, _ = model(reply)
    before = call(filing.deps, "simulate_payout", **CLAUSE).structured_content
    assert "this run has no deal terms" in before["reason"]
    assert not call(filing.deps, "extract_deal_terms", **RUN).is_error

    result = call(filing.deps, "simulate_payout", **CLAUSE).structured_content
    assert (result["status"], result["reason"]) == (status, reason)
    if status == "ok":
        assert Decimal(result["result"]["payouts"]["Series A"]) == 2_000_000
        used = traces.read("r1", filing.runs)[-1].input
        assert (used["invested"], used["ownership"]) == ("2000000", "0.2")


@pytest.mark.parametrize(
    ("name", "value", "quote"),
    [
        ("invested", "4000000", "aggregate purchase price of $4,000,000"),
        ("pre_money", "20000000", "pre-money valuation of $20 million"),
        ("company_name", "Acme, Inc.", "Acme, Inc., a Delaware corporation"),
    ],
)
def test_wording_from_running_text_is_accepted(name, value, quote):
    text = f"The parties agree on {quote} as described here.\n"
    assert read(text, {name: quoted(value, quote)})[0].terms[name].stated.value == value


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("pre_money", "10.000.000"),
        ("pre_money", "10.000"),
        ("pre_money", "10.000.000,00"),
        ("pre_money", "5'000'000"),
        ("pre_money", "5\u2019000\u2019000"),
        ("pre_money", "5 000 000"),
        ("pre_money", "5\u00a0000\u00a0000"),
        ("pre_money", "5,00,000"),
        ("pre_money", "5,0000"),
        ("pre_money", "1,5 million"),
        ("pre_money", "$5 mil"),
        ("pre_money", "$5 crore"),
        ("pre_money", "$5-million"),
        ("pre_money", "$5,000 (in thousands)"),
        ("pre_money", "$5 million to 7 million"),
        ("pre_money", "approximately $5,000,000"),
        ("pre_money", "20%"),
        ("pre_money", "twice"),
        ("pre_money", "I do not know, ask one of the lawyers"),
        ("fully_diluted_shares", "8.000.000"),
        ("fully_diluted_shares", "8.000"),
        ("fully_diluted_shares", "100%"),
        ("fully_diluted_shares", "$8,000,000"),
    ],
)
def test_a_typed_value_that_is_not_one_whole_amount_is_refused(tmp_path, name, value):
    text, reply = without(FULL, REPLY, *VALUATIONS)
    text = text.replace("Fully Diluted Shares: 8,000,000 in total\n", "")
    reply.pop("fully_diluted_shares")
    deps = stored(tmp_path, text, reply)
    call(deps, "extract_deal_terms", **RUN)
    before = traces.read("r1", deps.runs)
    message = f"{name} must be one amount above zero"
    assert message in refusal(deps, "supply_deal_term", **RUN, name=name, value=value)
    assert traces.read("r1", deps.runs) == before


@pytest.mark.parametrize(
    ("name", "value", "stored_value", "currency"),
    [
        ("pre_money", "$5 million", "5000000", "USD"),
        ("pre_money", "$5,000,000", "5000000", "USD"),
        ("pre_money", " $5,000,000.00. ", "5000000", "USD"),
        ("pre_money", "US$5.0M", "5000000", "USD"),
        ("pre_money", "5000000", "5000000", "USD"),
        ("pre_money", "5000000 USD", "5000000", "USD"),
        ("pre_money", "EUR 5m", "5000000", "EUR"),
        ("pre_money", "5m eur", "5000000", "EUR"),
        ("pre_money", "\u20ac 5 million", "5000000", "EUR"),
        ("pre_money", "Five million dollars", "5000000", "USD"),
        ("pre_money", "$1.125 million", "1125000", "USD"),
        ("pre_money", "$5M CAD", "5000000", "CAD"),
        ("pre_money", "NZ$5,000,000", "5000000", "NZD"),
        ("share_price", "$1.125", "1.125", "USD"),
        ("share_price", "$1.25 per share", "1.25", "USD"),
        ("fully_diluted_shares", "8,000,000", "8000000", None),
        ("fully_diluted_shares", "8 million shares", "8000000", None),
    ],
)
def test_a_normal_way_to_type_an_amount_is_accepted(tmp_path, name, value, stored_value, currency):
    text, reply = "Investment Amount: $2,000,000\n", {"invested": REPLY["invested"]}
    deps = stored(tmp_path, text, reply)
    call(deps, "extract_deal_terms", **RUN)
    result = call(deps, "supply_deal_term", **RUN, name=name, value=value)
    assert not result.is_error
    stated = result.structured_content["deal"]["terms"][name]["stated"]
    assert (stated["value"], stated["currency"]) == (stored_value, currency)


@pytest.mark.parametrize(
    ("line", "quote", "value"),
    [
        ("Investment Amount: \u20ac5.000.000", None, "5"),
        ("Investment Amount: \u20ac5.000.000", None, "5000000"),
        ("Investment Amount: \u20ac5.000", None, "5"),
        ("Investment Amount: \u20ac5 000 000", None, "5"),
        ("Investment Amount: \u20ac1,5 million", None, "1"),
        ("Investment Amount: $5 mil", None, "5"),
        ("Investment Amount: $5 millions", None, "5"),
        ("Investment Amount: $5 crore", None, "5"),
        ("Investment Amount: $5,000 (in thousands)", "Investment Amount: $5,000", "5000"),
        ("Investment Amount (in thousands): $5,000", None, "5000"),
        ("Investment Amount: $5\nmillion", "Investment Amount: $5", "5"),
        ("Investment Amount: $5\n\nMillion", "Investment Amount: $5", "5"),
        ("Investment Amount: $5,000,\n000", "Investment Amount: $5,000", "5000"),
        ("Shares sold at closing: 8.000.000 shares", None, "8"),
    ],
)
def test_an_amount_that_is_cut_short_needs_review(line, quote, value):
    name = "shares_purchased" if line.startswith("Shares") else "invested"
    deal, _, _ = read(f"{line}\n", {name: quoted(value, quote or line)})
    assert deal.terms[name].status is Status.needs_review


@pytest.mark.parametrize(
    ("written", "currency"),
    [
        ("$5,000,000 CAD", "CAD"),
        ("$5,000,000 (CAD)", "CAD"),
        ("$5,000,000 Canadian dollars", "CAD"),
        ("$5,000,000 in Canadian dollars", "CAD"),
        ("Canadian $5,000,000", "CAD"),
        ("CAD $5,000,000", "CAD"),
        ("Cdn$5,000,000", "CAD"),
        ("C$5 million", "CAD"),
        ("NZ$5,000,000", "NZD"),
        ("MX$5,000,000", "MXN"),
        ("CNY \u00a55,000,000", "CNY"),
        ("U.S. $5,000,000", "USD"),
        ("U.S.$5,000,000", "USD"),
        ("US $5,000,000", "USD"),
        ("$5,000,000 USD", "USD"),
        ("$5,000,000 (USD)", "USD"),
        ("$5,000,000 U.S. dollars", "USD"),
        ("Five Million Dollars ($5,000,000)", "USD"),
        ("Five Million Dollars (C$5,000,000)", "CAD"),
        ("5,000,000 pounds sterling", "GBP"),
        ("XY$5,000,000", None),
        ("JA$5,000,000", None),
        ("$5,000,000 Fijian dollars", None),
        ("US$5,000,000 CAD", None),
        ("\u20ac5,000,000 USD", None),
    ],
)
def test_the_currency_is_the_one_the_document_states(written, currency):
    quote = f"Investment Amount: {written}"
    deal, _, _ = read(f"{quote} at closing\n", {"invested": quoted("5000000", quote)})
    term = deal.terms["invested"]
    assert term.status is (Status.ok if currency else Status.needs_review)
    assert (term.stated and term.stated.currency) == currency


def test_a_currency_just_after_the_quote_counts():
    quote = "Investment Amount: $5,000,000"
    deal, _, _ = read(f"{quote} CAD at closing\n", {"invested": quoted("5000000", quote)})
    assert deal.terms["invested"].stated.currency == "CAD"


@pytest.mark.parametrize(
    ("line", "quote"),
    [
        ("Investment Amount: $5 million to 7 million", None),
        ("Investment Amount: $5,000,000 - 7,000,000", None),
        ("Investment Amount: $5,000,000 or 7,000,000", None),
        ("Investment Amount: $5 million to seven million", None),
        ("Investment Amount: $5,000,000 - 7,000,000", "Investment Amount: $5,000,000"),
        ("Investment Amount: $5,000,000\nto $7,000,000", "Investment Amount: $5,000,000"),
        ("Investment Amount: $3,000,000 to $5,000,000 in financing", "$5,000,000 in financing"),
        ("Investment Amount: 3 to 5 million dollars", None),
        ("Investment Amount: between three and five million dollars", None),
        ("Investment Amount: between $5 million and 7 million", None),
        ("Investment Amount: $5,000,000 or more", None),
        ("Investment Amount: $5,000,000+", None),
        ("Investment Amount: $5,000,000 (maximum)", "Investment Amount: $5,000,000"),
        ("Investment Amount: $5,000,000 (minimum)", None),
        ("Investment Amount: $5,000,000 (target)", "Investment Amount: $5,000,000"),
        ("Investment Amount: approx. $5,000,000", None),
        ("Investment Amount: ~$5,000,000", None),
        ("Investment Amount: circa $5,000,000", None),
        ("Investment Amount: capped at $5,000,000", None),
        ("Investment Amount: limited to $5,000,000", None),
        ("Investment Amount: no greater than $5,000,000", None),
        ("Investment Amount: in excess of $5,000,000", None),
        ("Investment Amount: over $5,000,000", None),
        ("Target Investment Amount: $5,000,000", "Investment Amount: $5,000,000"),
        ("The Investors will invest up to\n$5,000,000 in financing", "$5,000,000 in financing"),
        ("The Investors will invest up\nto $5,000,000 in financing", "$5,000,000 in financing"),
        (
            "The Investors will invest up to\nFive Million Dollars ($5,000,000) in financing",
            "Five Million Dollars ($5,000,000) in financing",
        ),
        ("Invest approx.\nUSD 5,000,000 in financing", "USD 5,000,000 in financing"),
        ("Invest an amount not to exceed\n\n$5,000,000 in financing", "$5,000,000 in financing"),
    ],
)
def test_a_range_a_limit_or_an_estimate_needs_review(line, quote):
    text = f"Terms\n{line}\nClosing: soon\n"
    deal, _, _ = read(text, {"invested": quoted("5000000", quote or line)})
    assert deal.terms["invested"].status is Status.needs_review


@pytest.mark.parametrize(
    ("name", "value", "line", "quote"),
    [
        (
            "post_money",
            "8000000",
            "Pre-Money / Post-Money Valuation: $8,000,000 / $10,000,000",
            "Post-Money Valuation: $8,000,000",
        ),
        (
            "post_money",
            "8000000",
            "Pre-Money and Post-Money Valuation: $8,000,000 and $10,000,000",
            "Post-Money Valuation: $8,000,000",
        ),
        ("pre_money", "8000000", "Pre-Money Valuation cap: $8,000,000", "Pre-Money Valuation"),
        (
            "pre_money",
            "8000000",
            "Pre-Money Valuation: $8,000,000 cap",
            "Pre-Money Valuation: $8,000,000",
        ),
        (
            "share_price",
            "5000000",
            "Aggregate purchase price: $5,000,000",
            "purchase price: $5,000,000",
        ),
        (
            "share_price",
            "5000000",
            "The purchase price is $5,000,000 in the aggregate",
            "purchase price is $5,000,000",
        ),
        ("share_price", "2.5", "The conversion price is $2.50 per share", "$2.50 per share"),
        ("share_price", "1.25", "Liquidation Preference: $1.25 per share", "$1.25 per share"),
        (
            "invested",
            "1.25",
            "The purchase price is $1.25 per share",
            "The purchase price is $1.25",
        ),
        (
            "invested",
            "1.25",
            "The purchase price is $1.25\nper share",
            "The purchase price is $1.25",
        ),
        (
            "invested",
            "2000000",
            "Aggregate proceeds of $5,000,000, of which $2,000,000 is invested at the "
            "first closing",
            "$2,000,000 is invested at the first closing",
        ),
        (
            "invested",
            "2000000",
            "Aggregate proceeds of $5,000,000, of which $2,000,000 is invested at the "
            "first closing",
            "$2,000,000 is invested",
        ),
        (
            "invested",
            "2000000",
            "The Investors will invest $2,000,000 at the initial closing",
            "The Investors will invest $2,000,000",
        ),
        (
            "invested",
            "25000",
            "The Company pays legal fees of $25,000 in aggregate",
            "$25,000 in aggregate",
        ),
        (
            "shares_purchased",
            "1600000",
            "The Company will issue 1,600,000 shares of Common Stock",
            "The Company will issue 1,600,000 shares",
        ),
        (
            "fully_diluted_shares",
            "9000000",
            "Authorized fully diluted shares: 9,000,000",
            "fully diluted shares: 9,000,000",
        ),
        ("round", "Series A", "Round: Series A-1 Preferred", "Series A"),
        ("series", "Series A", "Round: Series A-1 Preferred", "Series A"),
        ("series", "Series A", "Series AA Preferred", "Series A"),
        ("series", "Series A", "The prior Series A Preferred", "Series A Preferred"),
        ("series", "Preferred Stock", "Series A Preferred Stock", "Preferred Stock"),
    ],
)
def test_the_words_beside_the_quote_can_rule_a_field_out(name, value, line, quote):
    deal, _, _ = read(f"Terms\n{line}\nClosing: soon\n", {name: quoted(value, quote)})
    assert deal.terms[name].status is Status.needs_review


@pytest.mark.parametrize(
    ("name", "value", "line", "quote"),
    [
        ("invested", "5000000", "Aggregate Proceeds: $5,000,000 in a single closing", None),
        (
            "invested",
            "5000000",
            "This is agreed between the Company and the Investors: the Investors invest $5,000,000",
            None,
        ),
        (
            "invested",
            "5000000",
            "Agreed between the Company and the Investors: invest $5,000,000",
            "invest $5,000,000",
        ),
        (
            "invested",
            "5000000",
            "Investors buy Series A Convertible Preferred Stock for an aggregate of $5,000,000",
            "an aggregate of $5,000,000",
        ),
        (
            "invested",
            "5000000",
            "Investors will invest $5,000,000 in convertible preferred stock",
            "Investors will invest $5,000,000",
        ),
        (
            "invested",
            "2000000",
            "They invest $2,000,000 at a pre-money valuation of $8,000,000",
            "They invest $2,000,000",
        ),
        ("invested", "2000000", "They invest $2,000,000 - 20% of the Company", None),
        ("invested", "2000000", "They invest $2,000,000 and 3 directors are elected", None),
        (
            "invested",
            "2000000",
            "They invest $2,000,000 and 1,600,000 shares are issued",
            "They invest $2,000,000",
        ),
        (
            "invested",
            "2000000",
            "At $1.25 per share, the aggregate purchase price of $2,000,000 is due",
            "aggregate purchase price of $2,000,000",
        ),
        (
            "invested",
            "2000000",
            "$1.25 per share and an aggregate purchase price of $2,000,000",
            "aggregate purchase price of $2,000,000",
        ),
        (
            "invested",
            "2000000",
            "Including but not limited to fees, they\ninvest $2,000,000",
            "invest $2,000,000",
        ),
        (
            "invested",
            "2000000",
            "Investment Amount $2,000,000 Pre-Money Valuation $8,000,000 Price Per Share $1.25",
            "Investment Amount $2,000,000",
        ),
        (
            "invested",
            "2000000",
            "Option pool: up to 10%\nInvestment Amount: $2,000,000",
            "Investment Amount: $2,000,000",
        ),
        (
            "invested",
            "2000000",
            "The pool is up to 10%. The Investors invest $2,000,000",
            "The Investors invest $2,000,000",
        ),
        ("pre_money", "8000000", "a pre-money valuation of $8,000,000 (fully diluted)", None),
        (
            "pre_money",
            "8000000",
            "a pre-money valuation of $8,000,000 (fully diluted)",
            "pre-money valuation of $8,000,000",
        ),
        (
            "pre_money",
            "8000000",
            "$8,000,000 pre-money and $10,000,000 post-money",
            "$8,000,000 pre-money",
        ),
        (
            "post_money",
            "10000000",
            "$8,000,000 pre-money and $10,000,000 post-money",
            "$10,000,000 post-money",
        ),
        (
            "post_money",
            "10000000",
            "pre-money valuation of $8,000,000 and post-money valuation of $10,000,000",
            "post-money valuation of $10,000,000",
        ),
        (
            "pre_money",
            "8000000",
            "pre-money valuation of $8,000,000 and post-money valuation of $10,000,000",
            "pre-money valuation of $8,000,000",
        ),
        (
            "pre_money",
            "8000000",
            "pre-money valuation\n$8,000,000\npost-money valuation\n$10,000,000",
            "pre-money valuation\n$8,000,000",
        ),
        (
            "share_price",
            "1.25",
            'The original issue price is $1.25 per share (the "Original Issue Price")',
            None,
        ),
        (
            "shares_purchased",
            "1600000",
            "The Company will issue 1,600,000 shares, representing 20% of the Company",
            None,
        ),
        ("round", "Series A-1", "Round: Series A-1 Preferred", "Series A-1"),
        ("series", "Series A", "SERIES A PREFERRED STOCK", "SERIES A"),
        ("series", "Series Seed", "Series Seed Preferred Stock", None),
    ],
)
def test_normal_wording_beside_an_amount_is_accepted(name, value, line, quote):
    text = f"Terms\n{line}\nClosing: soon\n"
    deal, _, requests = read(text, {name: quoted(value, quote or line)})
    assert deal.terms[name].status is Status.ok, deal.terms[name].reason
    assert deal.terms[name].stated.value == value
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("written", "value", "currency"),
    [
        ("The round is priced at an $8,000,000 valuation", "8000000", "USD"),
        ("The round is priced at an $8.5 million company valuation", "8500000", "USD"),
        ("The valuation is U.S. $8,000,000", "8000000", "USD"),
        ("The valuation is $8.5 million", "8500000", "USD"),
        ("The Company is valued at \u20ac8,000,000", "8000000", "EUR"),
        ("Valuation:\n$8,000,000", "8000000", "USD"),
        ("They invest $2,000,000 at a valuation of $8,000,000", "8000000", "USD"),
        ("Investment $2,000,000 Valuation $8,000,000", "8000000", "USD"),
        ("They buy shares at a valuation of $8,000,000", "8000000", "USD"),
    ],
)
def test_a_plain_valuation_needs_review_in_every_word_order(written, value, currency):
    text = f"Terms\n{written}\nClosing: soon\n"
    deal, _, _ = read(text, {})
    for name in VALUATIONS:
        term = deal.terms[name]
        assert term.status is Status.needs_review
        assert "pre-money or post-money" in term.reason
        [candidate] = term.candidates
        assert (candidate.value, candidate.currency) == (value, currency)
        assert candidate.evidence.is_verbatim(text)


def test_a_plain_valuation_that_cannot_be_read_needs_review_without_a_value():
    deal, _, _ = read("Valuation: \u20ac8.000.000\n", {})
    assert {deal.terms[name].status for name in VALUATIONS} == {Status.needs_review}
    assert {deal.terms[name].candidates for name in VALUATIONS} == {()}


def test_two_plain_valuations_are_both_shown():
    deal, _, _ = read("Valuation: $8,000,000\nThe Company is valued at $9,000,000\n", {})
    for name in VALUATIONS:
        assert deal.terms[name].status is Status.needs_review
        assert [c.value for c in deal.terms[name].candidates] == ["8000000", "9000000"]


@pytest.mark.parametrize(
    "written",
    [
        "The valuation will be agreed later. The Investors invest $2,000,000",
        "The Company has an option pool valued at $500,000",
        "The Pre-Money Valuation cap is $8,000,000",
        "The Investors invest $2,000,000 at a valuation to be agreed",
        "The valuation is 5 times the revenue",
    ],
)
def test_text_without_a_plain_valuation_is_reported_as_not_stated(written):
    deal, _, _ = read(f"{written}\n", {})
    assert {deal.terms[name].status for name in VALUATIONS} == {Status.missing_evidence}


TWICE = FULL + "The Investors will purchase an aggregate amount of $3,000,000\n"
TWO_AMOUNTS = [
    quoted("2000000", "Investment Amount: $2,000,000"),
    quoted("3000000", "purchase an aggregate amount of $3,000,000"),
]


def pairs(term):
    return [(c.value, c.evidence.quote) for c in term.candidates]


def test_two_values_in_one_part_are_a_conflict_with_both_quotes():
    text = TWICE + "Post-Money Valuation: $12,000,000\n"
    valuations = [REPLY["post_money"], quoted("12000000", "Post-Money Valuation: $12,000,000")]
    reply = REPLY | {"invested": TWO_AMOUNTS, "post_money": valuations}
    deal, _, requests = read(text, reply)

    assert deal.status is Status.conflict_detected
    assert deal.missing == ("invested", "post_money")
    assert deal.ownership is None
    for name in deal.missing:
        assert deal.terms[name].status is Status.conflict_detected
        assert pairs(deal.terms[name]) == [tuple(entry.values()) for entry in reply[name]]
    assert len(requests) == 1


def test_a_conflict_keeps_every_place_that_states_a_value():
    text = TWICE + "Total amount invested: $2,000,000\n"
    again = quoted("2000000", "Total amount invested: $2,000,000")
    deal, _, _ = read(text, {"invested": [*TWO_AMOUNTS, again, TWO_AMOUNTS[0]]})
    assert pairs(deal.terms["invested"]) == [
        tuple(entry.values()) for entry in (*TWO_AMOUNTS, again)
    ]


def test_the_same_value_twice_is_no_conflict():
    text = FULL + "Total amount invested: $2 million\n"
    again = quoted("2000000", "Total amount invested: $2 million")
    deal, _, _ = read(text, REPLY | {"invested": [REPLY["invested"], again]})
    assert deal.status is Status.ok
    assert deal.terms["invested"].stated.evidence.quote == REPLY["invested"]["quote"]


def test_every_value_of_a_list_is_checked():
    wrong = REPLY | {"invested": [REPLY["invested"], quoted("3000000", "not in the text")]}
    deal, _, requests = read(FULL, wrong)
    assert len(requests) == 2
    assert deal.terms["invested"].status is Status.needs_review
    assert pairs(deal.terms["invested"]) == [("2000000", "Investment Amount: $2,000,000")]


def test_an_amount_about_something_else_does_not_hold_back_the_right_one():
    text = FULL + "The Company pays legal fees of $25,000 in aggregate\n"
    fees = quoted("25000", "legal fees of $25,000 in aggregate")
    deal, _, requests = read(text, REPLY | {"invested": [REPLY["invested"], fees]})
    assert deal.status is Status.ok
    assert len(requests) == 1


def test_an_empty_list_means_that_the_value_is_not_stated():
    deal, _, _ = read(*without(FULL, REPLY, *VALUATIONS)[:1], REPLY | dict.fromkeys(VALUATIONS, []))
    assert deal.missing == VALUATIONS
    assert deal.status is Status.missing_evidence


def test_the_model_is_asked_for_every_value_in_a_schema_that_the_server_accepts():
    _, _, requests = read(FULL, REPLY)
    schema = requests[0]["response_format"]["json_schema"]["schema"]
    assert {field["type"] for field in schema["properties"].values()} == {"array"}
    assert "uniqueItems" not in json.dumps(schema)


def test_both_values_are_shown_when_the_model_changes_its_answer():
    broken = {"round": quoted("x", "y")}
    first, second = (REPLY | {"invested": entry} for entry in TWO_AMOUNTS)
    deal, _, _ = read(TWICE, first | broken, second)
    term = deal.terms["invested"]
    assert term.status is Status.needs_review
    assert pairs(term) == [tuple(entry.values()) for entry in TWO_AMOUNTS]


def test_a_value_given_in_only_one_of_two_replies_needs_review():
    text, second = without(FULL, REPLY, "invested")
    deal, _, _ = read(FULL, REPLY | {"round": quoted("x", "y")}, second)
    term = deal.terms["invested"]
    assert (term.status, term.reason) == (
        Status.needs_review,
        "the model gave this value only once",
    )
    assert pairs(term) == [("2000000", "Investment Amount: $2,000,000")]


def read_parts(parts, *replies, tokens=2000):
    client, requests = model(*replies)
    chunks, start = [], 0
    for part in parts:
        chunks.append(Chunk(part, start))
        start += len(part)
    deal, _ = extract_deal(
        "".join(parts),
        chunks,
        document_id="d",
        client=client,
        count_tokens=lambda _: tokens,
    )
    return deal, [request["messages"][1]["content"] for request in requests]


def test_a_doubt_in_one_part_is_kept_when_another_part_gives_a_value():
    first, second = "Investment Amount: $2,000,000\n", "Investment Amount: up to $3,000,000\n"
    limit = {"invested": quoted("3000000", second.strip())}
    deal, _ = read_parts(
        [first, second], {"invested": quoted("2000000", first.strip())}, limit, limit
    )
    term = deal.terms["invested"]
    assert term.status is Status.needs_review
    assert "a limit" in term.reason
    assert pairs(term) == [("2000000", first.strip())]


def test_a_label_and_its_amount_in_two_parts_are_read_together():
    parts = ["Company: Acme\n", "Investment Amount:\n", "$2,000,000\n", "Closing: soon\n"]
    reply = {"invested": quoted("2000000", "Investment Amount:\n$2,000,000")}
    deal, blocks = read_parts(parts, {}, reply, {}, tokens=1500)
    assert deal.terms["invested"].stated.value == "2000000"
    assert len(blocks) == 3
    assert all(any(part in block for block in blocks) for part in parts)


def test_a_limit_at_the_end_of_the_part_before_is_seen():
    parts = ["Terms. The Investors will invest up to\n", "$5,000,000 in financing\n"]
    reply = {"invested": quoted("5000000", "$5,000,000 in financing")}
    deal, _ = read_parts(parts, {}, reply)
    assert deal.terms["invested"].status is Status.needs_review


@pytest.mark.parametrize(
    ("first", "second", "status"),
    [
        ("Acme Robotics, LLC", "Acme Robotics, Inc.", Status.conflict_detected),
        ("Acme Robotics Ltd.", "Acme Robotics Corp.", Status.conflict_detected),
        ("Acme Robotics, Inc.", "Beta Robotics, Inc.", Status.conflict_detected),
        ("Acme Robotics", "Acme Robotics, Inc.", Status.ok),
        ("Acme Robotics, Inc.", "ACME ROBOTICS INCORPORATED", Status.ok),
        ("Acme Robotics Corp.", "Acme Robotics Corporation", Status.ok),
        ("Acme Robotics Co., Ltd.", "Acme Robotics Limited", Status.ok),
        ("Acme Robotics L.L.C.", "Acme Robotics, LLC", Status.ok),
    ],
)
def test_only_two_different_legal_forms_make_two_companies(first, second, status):
    text = f"Company: {first}\nIssuer: {second}\n"
    names = [quoted(first, f"Company: {first}"), quoted(second, f"Issuer: {second}")]
    deal, _, _ = read(text, {"company_name": names})
    assert deal.terms["company_name"].status is status


def test_a_short_name_does_not_hide_two_legal_forms():
    names = ["Acme Robotics", "Acme Robotics, Inc.", "Acme Robotics, LLC"]
    text = "".join(f"Company: {name}\n" for name in names)
    entries = [quoted(name, f"Company: {name}\n") for name in names]
    deal, _, _ = read(text, {"company_name": entries})
    assert deal.terms["company_name"].status is Status.conflict_detected
    assert {c.value for c in deal.terms["company_name"].candidates} == set(names)


@pytest.mark.parametrize(
    ("line", "entry"),
    [
        (
            "Post-Money Valuation: approximately $40,000,000",
            quoted("40000000", "Post-Money Valuation: approximately $40,000,000"),
        ),
        (
            "Post-Money Valuation: $12,000,000\nPost-Money Valuation: $14,000,000",
            [
                quoted("12000000", "Post-Money Valuation: $12,000,000"),
                quoted("14000000", "Post-Money Valuation: $14,000,000"),
            ],
        ),
    ],
)
def test_ownership_waits_for_a_post_money_that_is_in_doubt(tmp_path, line, entry):
    text, reply = without(FULL, REPLY, "post_money")
    filing = payout_filing(tmp_path, text + line + "\n", reply | {"post_money": entry})
    deal = call(filing.deps, "extract_deal_terms", **RUN).structured_content["deal"]
    assert deal["ownership"] is None
    assert deal["ownership_reason"] == "the post-money valuation is not settled"
    skipped = call(filing.deps, "simulate_payout", **CLAUSE).structured_content
    assert (skipped["status"], skipped["reason"], skipped["result"]) == (
        "missing_evidence",
        "payout skipped: the post-money valuation is not settled",
        None,
    )
    typed = call(filing.deps, "supply_deal_term", **RUN, name="post_money", value="$10,000,000")
    assert typed.structured_content["deal"]["ownership"] == "0.2"
    assert call(filing.deps, "simulate_payout", **CLAUSE).structured_content["status"] == "ok"


def payout_filing(tmp_path, deal_text, reply):
    sections = (ONE_X, "Section 9 Deal. Terms.\n" + deal_text)
    filing = FilingWithFakeModel(tmp_path, {"one times": ONE_X_REPLY}, *sections)
    filing.run()
    filing.deps.llm, _ = model(reply)
    return filing


def test_a_post_money_that_the_two_readers_read_differently_gives_no_ownership():
    page = Page(
        number=1,
        engine=PageEngine.paddleocr_vl,
        span=Span(start=0, end=len(FULL)),
        image="a" * 64 + "-page-1.png",
    )
    again = PageReading(text=FULL.replace("$10,000,000", "$40,000,000"))
    deal, _, _ = read(FULL, REPLY, pages=(page,), read_again=lambda image: again)
    assert deal.missing == ("post_money",)
    assert deal.ownership is None


PLAIN = "Investment Amount: $2,000,000\nValuation: $8,000,000\n"
PLAIN_REPLY = {"invested": REPLY["invested"]}


def choose(deal, *choices):
    named = [(DealTermName(name), value) for name, value in choices]
    return supply(deal, [(name, typed_value(deal, name, value, None)) for name, value in named])


def test_the_user_can_change_which_valuation_a_plain_one_is():
    deal, _, _ = read(PLAIN, PLAIN_REPLY)
    pre = choose(deal, ("pre_money", "8000000"))
    assert pre.terms["post_money"].status is Status.missing_evidence
    assert "post_money" not in pre.missing
    post = choose(deal, ("pre_money", "8000000"), ("post_money", "8000000"))
    assert post.terms["pre_money"].status is Status.missing_evidence
    assert post.conflict is None
    assert post.ownership == Decimal("0.25")


def test_another_value_for_pre_money_does_not_settle_the_plain_valuation():
    deal, _, _ = read(PLAIN, PLAIN_REPLY)
    other = choose(deal, ("pre_money", "7000000"))
    assert other.terms["post_money"].status is Status.needs_review
    assert other.ownership is None


def test_a_value_that_the_user_chose_is_marked_as_confirmed():
    deal, _, _ = read(PLAIN, PLAIN_REPLY)
    named = choose(deal, ("pre_money", "8000000")).terms["pre_money"]
    assert (named.user_confirmed, named.user_supplied) == (True, False)
    typed = choose(deal, ("pre_money", "7000000")).terms["pre_money"]
    assert (typed.user_confirmed, typed.user_supplied) == (False, True)
    assert not any(term.user_confirmed for term in deal.terms.values())


def test_a_confirmed_term_needs_a_quote_from_the_document():
    typed = {"value": "5", "currency": "USD"}
    with pytest.raises(ValidationError, match="confirmed"):
        DealTerm(status="ok", stated=typed, user_supplied=True, user_confirmed=True)
    with pytest.raises(ValidationError, match="confirmed"):
        DealTerm(status="needs_review", user_confirmed=True)


def test_amounts_in_two_currencies_can_be_repaired_by_the_user():
    text, reply = without(FULL, REPLY, "post_money")
    text = text.replace("Amount: $", "Amount: \u20ac")
    reply["invested"] = quoted("2000000", "Investment Amount: \u20ac2,000,000")
    deal, _, _ = read(text, reply)
    assert (deal.status, deal.missing) == (Status.needs_review, ("invested", "pre_money"))
    fixed = choose(deal, ("invested", "$2,000,000"))
    assert (fixed.status, fixed.missing, fixed.ownership) == (Status.ok, (), Decimal("0.2"))


def test_a_term_that_a_typed_value_contradicts_can_be_corrected():
    text, reply = without(FULL, REPLY, "post_money")
    deal, _, _ = read(text.replace("Shares sold", "Sold"), reply)
    assert "invested" not in deal.missing
    first = ("post_money", "11000000")
    in_conflict = choose(deal, first)
    assert in_conflict.missing[:3] == ("invested", "pre_money", "post_money")
    fixed = choose(deal, first, ("invested", "3000000"))
    assert (fixed.conflict, fixed.terms["invested"].user_supplied) == (None, True)
    assert choose(deal, first, ("invested", "3000000"), ("invested", "3000000")) == fixed
    with pytest.raises(DealRejected, match="not in doubt"):
        choose(deal, ("invested", "3000000"))


@pytest.mark.parametrize(
    ("post", "is_conflict"),
    [("$10 million ($10,000,000)", True), ("$10,000,000", True), ("$10 million", False)],
)
def test_the_most_exact_way_an_amount_is_written_sets_the_rounding(post, is_conflict):
    text = f"Pre-Money: $8,000,000\nInvestment: $2,400,000\nPost-Money: {post}\n"
    reply = {
        "pre_money": quoted("8000000", "Pre-Money: $8,000,000"),
        "invested": quoted("2400000", "Investment: $2,400,000"),
        "post_money": quoted("10000000", f"Post-Money: {post}"),
    }
    deal, _, _ = read(text, reply)
    assert (deal.conflict is not None) is is_conflict


@pytest.mark.parametrize(
    ("typed", "stored_value", "is_confirmed"),
    [
        ("Acme Robotics, Inc.", "Acme Robotics, Inc.", False),
        ("Acme Robotics", "Acme Robotics, LLC", True),
        ("ACME ROBOTICS L.L.C.", "Acme Robotics, LLC", True),
        ("Beta, LLC", "Beta, LLC", False),
    ],
)
def test_a_typed_company_name_is_not_replaced_by_another_company(typed, stored_value, is_confirmed):
    names = ["Acme Robotics, LLC", "Other Name, LLC"]
    text = "".join(f"Company: {name}\n" for name in names)
    deal, _, _ = read(text, {"company_name": [quoted(n, f"Company: {n}") for n in names]})
    term = choose(deal, ("company_name", typed)).terms["company_name"]
    assert term.stated.value == stored_value
    assert (term.user_confirmed, term.user_supplied) == (is_confirmed, not is_confirmed)


def test_a_typed_short_name_that_fits_two_companies_stays_as_typed():
    names = ["Acme Robotics, LLC", "Acme Robotics, Inc."]
    text = "".join(f"Company: {name}\n" for name in names)
    deal, _, _ = read(text, {"company_name": [quoted(n, f"Company: {n}") for n in names]})
    term = choose(deal, ("company_name", "Acme Robotics")).terms["company_name"]
    assert (term.stated.value, term.user_supplied) == ("Acme Robotics", True)


def simulated(filing, **changed):
    return call(filing.deps, "simulate_payout", **(CLAUSE | changed)).structured_content


@pytest.mark.parametrize(
    ("series", "status"),
    [
        ("Series B", "missing_evidence"),
        ("Series A-1", "missing_evidence"),
        ("Series A Preferred Stock", "ok"),
        ("Series A Convertible Preferred Stock", "ok"),
        (None, "ok"),
    ],
)
def test_the_deal_numbers_are_only_used_for_their_own_series(tmp_path, series, status):
    reply = {key: value for key, value in REPLY.items() if key not in ("round", "series")}
    text = FULL.replace("Series A Preferred Stock", series or "Venture")
    if series:
        reply["series"] = quoted(series, series)
    filing = payout_filing(tmp_path, text, reply)
    call(filing.deps, "extract_deal_terms", **RUN)
    result = simulated(filing)
    assert result["status"] == status
    if status != "ok":
        assert result["result"] is None
        assert result["reason"] == (
            f"payout skipped: the deal terms are about {series}, and this clause is about Series A"
        )
        given = simulated(filing, invested="2000000", ownership="0.2")
        assert given["status"] == "ok"


@pytest.mark.parametrize(
    ("given", "absent"),
    [({"invested": "5000000"}, "ownership"), ({"ownership": "0.5"}, "invested")],
)
def test_one_of_the_two_deal_numbers_is_not_mixed_with_the_document(tmp_path, given, absent):
    filing = payout_filing(tmp_path, FULL, REPLY)
    call(filing.deps, "extract_deal_terms", **RUN)
    result = simulated(filing, **given)
    assert (result["status"], result["result"]) == ("missing_evidence", None)
    assert result["reason"] == (
        f"payout skipped: {absent} not given: send both invested and ownership, or neither"
    )
    assert simulated(filing)["status"] == "ok"


def test_a_payout_shows_its_currency_and_where_its_inputs_came_from(tmp_path):
    reply = json.loads(json.dumps(REPLY, ensure_ascii=False).replace("$", "\u20ac"))
    filing = payout_filing(tmp_path, FULL.replace("$", "\u20ac"), reply)
    call(filing.deps, "extract_deal_terms", **RUN)
    from_deal = simulated(filing)
    assert (from_deal["status"], from_deal["currency"]) == ("ok", "EUR")
    assert from_deal["sources"] == {
        "exit_value": "caller",
        "invested": "deal_terms",
        "ownership": "deal_terms",
    }
    from_caller = simulated(filing, invested="2000000", ownership="0.2")
    assert (from_caller["status"], from_caller["currency"]) == ("ok", None)
    assert from_caller["sources"] == dict.fromkeys(
        ("exit_value", "invested", "ownership"), "caller"
    )
    assert [r.output for r in traces.read("r1", filing.runs)[-2:]] == [from_deal, from_caller]


def test_a_payout_does_not_use_an_invested_amount_that_is_in_conflict(tmp_path):
    text = FULL.replace("$10,000,000", "$11,000,000")
    reply = REPLY | {"post_money": quoted("11000000", "Post-Money Valuation: $11,000,000")}
    filing = payout_filing(tmp_path, text, reply)
    call(filing.deps, "extract_deal_terms", **RUN)
    result = simulated(filing)
    assert (result["status"], result["result"]) == ("missing_evidence", None)
    assert result["reason"] == "payout skipped: the invested amount is not settled"


def test_a_new_extraction_lists_the_values_that_no_longer_count(tmp_path):
    limit = "Investment Amount: up to $2,000,000"
    text = FULL.replace("Investment Amount: $2,000,000", limit)
    deps = stored(tmp_path, text, REPLY | {"invested": quoted("2000000", limit)})
    first = call(deps, "extract_deal_terms", **RUN).structured_content
    assert first["dropped"] == []
    for value in ("1,000,000", "1,500,000"):
        kept = call(deps, "supply_deal_term", **RUN, name="invested", value=value, currency="USD")
        assert kept.structured_content["dropped"] == []

    again = call(deps, "extract_deal_terms", **RUN).structured_content
    assert again["dropped"] == [{"name": "invested", "value": "1,500,000", "currency": "USD"}]
    assert again["deal"]["terms"]["invested"]["status"] == "needs_review"
    assert traces.read("r1", deps.runs)[-1].output == again
    assert call(deps, "extract_deal_terms", **RUN).structured_content["dropped"] == []


@pytest.mark.parametrize(
    ("before", "after"),
    [('"8,000,000"', '"8.000.000"'), ('"name":"pre_money"', '"name":"invested"')],
)
def test_a_stored_deal_value_that_is_no_longer_valid_names_the_way_out(tmp_path, before, after):
    text, reply = without(FULL, REPLY, *VALUATIONS)
    filing = payout_filing(tmp_path, text, reply)
    call(filing.deps, "extract_deal_terms", **RUN)
    typed = {"name": "pre_money", "value": "8,000,000", "currency": "USD"}
    call(filing.deps, "supply_deal_term", **RUN, **typed)
    path = filing.runs / "r1" / "trace.jsonl"
    assert before in path.read_text()
    path.write_text(path.read_text().replace(before, after))

    message = "no longer valid"
    other = {"name": "post_money", "value": "$1"}
    assert message in refusal(filing.deps, "supply_deal_term", **RUN, **other)
    assert message in refusal(filing.deps, "simulate_payout", **CLAUSE)
    again = call(filing.deps, "extract_deal_terms", **RUN).structured_content
    [dropped] = again["dropped"]
    assert dropped == json.loads(json.dumps(typed, separators=(",", ":")).replace(before, after))


@pytest.mark.parametrize("name", ["shares_purchased", "fully_diluted_shares"])
def test_a_share_count_from_a_scanned_page_is_read_twice(name):
    page = Page(
        number=1,
        engine=PageEngine.paddleocr_vl,
        span=Span(start=0, end=len(FULL)),
        image="a" * 64 + "-page-1.png",
    )
    count = f"{int(REPLY[name]['value']):,}"
    again = PageReading(text=FULL.replace(f" {count} ", " 9,900,000 "))
    deal, _, _ = read(FULL, REPLY, pages=(page,), read_again=lambda image: again)
    assert deal.missing == (name,)
    assert deal.terms[name].reason == "the two OCR readers do not agree on this number"


@pytest.mark.parametrize(
    ("round_name", "status"), [("Series B", "missing_evidence"), ("Bridge", "ok")]
)
def test_the_round_names_the_series_when_the_document_does_not(tmp_path, round_name, status):
    text = FULL.replace("Series A Preferred Stock", round_name)
    reply = {key: value for key, value in REPLY.items() if key != "series"}
    reply["round"] = quoted(round_name, f"Round: {round_name}")
    filing = payout_filing(tmp_path, text, reply)
    call(filing.deps, "extract_deal_terms", **RUN)
    assert simulated(filing)["status"] == status


def test_deleting_the_document_deletes_what_the_user_typed(tmp_path):
    text, reply = without(FULL, REPLY, *VALUATIONS)
    deps = stored(tmp_path, text, reply)
    call(deps, "extract_deal_terms", **RUN)
    call(deps, "supply_deal_term", **RUN, name="post_money", value="$12,345,678")

    def holding(written):
        files = [path for path in tmp_path.rglob("*") if path.is_file()]
        return [path.name for path in files if written.encode() in path.read_bytes()]

    assert holding("12345678") == ["trace.jsonl"]
    assert call(deps, "delete_document", document_id="d").structured_content["status"] == "deleted"
    assert holding("12345678") == holding("12,345,678") == holding("Acme Robotics") == []


@pytest.mark.parametrize("name", VALUATIONS)
def test_a_quote_that_names_both_valuations_settles_neither(name):
    quote = "Pre-Money and Post-Money Valuation: $8,000,000"
    deal, _, _ = read(f"{quote}\n", {name: quoted("8000000", quote)})
    assert deal.terms[name].status is Status.needs_review


def test_a_long_run_of_filler_words_does_not_stall_the_reader():
    quote = "$2,000,000 in aggregate"
    deal, _, _ = read(f"fees {'the a ' * 20}x {quote}\n", {"invested": quoted("2000000", quote)})
    assert deal.terms["invested"].status is Status.ok
    deal, _, _ = read(f"{quote} {'the a ' * 30}end\n", {"invested": quoted("2000000", quote)})
    assert deal.terms["invested"].status is Status.ok


@pytest.mark.parametrize("name", ["round", "series"])
def test_a_name_is_looked_for_in_every_place_that_holds_the_quote(name):
    text = "Prior Series A notes and Series A-1 aside\nRound: Series A Preferred\n"
    deal, _, _ = read(text, {name: quoted("Series A", "Series A")})
    stated = deal.terms[name].stated
    assert stated.evidence.span.start == text.index("Series A Preferred")


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("invested", "the invested amount is not settled"),
        ("pre_money", "the pre-money valuation is not settled"),
    ],
)
def test_a_number_in_doubt_is_not_called_not_stated(name, reason):
    text, reply = without(FULL, REPLY, "post_money")
    unclear = quoted(REPLY[name]["value"], "not in the text")
    deal, _, _ = read(text, reply | {name: unclear})
    assert deal.ownership_reason == reason
    text, reply = without(FULL, REPLY, *VALUATIONS, "invested")
    assert read(text, reply)[0].ownership_reason == "the invested amount is not stated"
