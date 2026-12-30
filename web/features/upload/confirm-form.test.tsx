import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";

import type { components } from "./api-types";
import { ConfirmForm } from "./confirm-form";
import { RiskTable, type ClauseReading, type UploadResult } from "./risk-table";
import { Upload } from "./upload";

type Schemas = components["schemas"];
type DealTerms = Schemas["DealTerms"];
type OcrDoubt = Schemas["OcrDoubt"];

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const policy = { policy: "prompt_injection" as const, score: 0.1, threshold: 0.5 };
const spanA = { start: 0, end: 9 };
const spanB = { start: 20, end: 29 };

function baseClause(overrides: Partial<ClauseReading["clause"]> = {}): ClauseReading["clause"] {
  return {
    document_id: "d1",
    clause_id: "lp-1",
    clause_type: "liquidation_preference",
    series: "Series A",
    status: "ok",
    spans: [{ ...spanA, chunk_id: "c1" }],
    attributes: { multiple: 1, participating: false, seniority: "senior_to_common" },
    evidence: {
      multiple: { quote: "one times", span: { start: 0, end: 9 } },
      participating: { quote: "and no more", span: { start: 10, end: 21 } },
      seniority: { quote: "senior to common stock", span: { start: 22, end: 44 } },
    },
    conflicts: [],
    user_supplied: [],
    user_confirmed: [],
    user_left_out: [],
    ...overrides,
  };
}

function okResult(reading?: ClauseReading, ocr_doubts: OcrDoubt[] = []): UploadResult {
  const clause = baseClause();
  const sheet = {
    clause,
    rule_result: {
      score: 20,
      fired: [["LP-BASE", 20] as [string, number]],
      base_rule_ids: ["LP-BASE"],
      deviations: [],
      worse_than_benchmark: false,
      rules_version: "1",
    },
    card: { suit: "pentacles" as const, rank: 2, orientation: "upright" as const },
    payout: null,
  };
  const fallback: ClauseReading = {
    clause,
    status: "ok",
    conflict_quotes: [],
    sheet,
    notes: [],
  };
  return {
    status: "ok",
    document_id: "d1",
    policy,
    readings: [reading ?? fallback],
    ocr_doubts,
  };
}

function emptyDeal(missing: DealTerms["missing"] = [], overrides: Partial<DealTerms> = {}): DealTerms {
  const names: DealTerms["missing"] = [
    "company_name",
    "round",
    "series",
    "invested",
    "pre_money",
    "post_money",
    "share_price",
    "shares_purchased",
    "fully_diluted_shares",
  ];
  const statedByName: Record<
    DealTerms["missing"][number],
    { value: string; currency: string | null; quote: string }
  > = {
    company_name: { value: "Acme Inc.", currency: null, quote: "Acme Inc." },
    round: { value: "Series A", currency: null, quote: "Series A financing" },
    series: { value: "Series A Preferred", currency: null, quote: "Series A Preferred Stock" },
    invested: { value: "2000000", currency: "USD", quote: "$2,000,000 invested" },
    pre_money: { value: "8000000", currency: "USD", quote: "$8,000,000 pre-money" },
    post_money: { value: "10000000", currency: "USD", quote: "$10,000,000 post-money" },
    share_price: { value: "1.00", currency: "USD", quote: "$1.00 per share" },
    shares_purchased: { value: "2000000", currency: null, quote: "2,000,000 shares purchased" },
    fully_diluted_shares: {
      value: "10000000",
      currency: null,
      quote: "10,000,000 fully diluted shares",
    },
  };
  const terms = Object.fromEntries(
    names.map((name) => {
      const sample = statedByName[name];
      return [
        name,
        missing.includes(name)
          ? {
              status: "missing_evidence",
              stated: null,
              candidates: [],
              user_supplied: false,
              user_confirmed: false,
            }
          : {
              status: "ok",
              stated: {
                value: sample.value,
                currency: sample.currency,
                evidence: { quote: sample.quote, span: { start: 0, end: sample.quote.length } },
              },
              candidates: [],
              user_supplied: false,
              user_confirmed: false,
            },
      ];
    }),
  ) as DealTerms["terms"];
  return {
    document_id: "d1",
    status: missing.length ? "missing_evidence" : "ok",
    terms,
    missing,
    conflict: null,
    ownership: missing.includes("invested") ? null : "0.2",
    ownership_reason: missing.includes("invested") ? "the invested amount is not stated" : null,
    ...overrides,
  };
}

function conflictResult(): UploadResult {
  const clause = baseClause({
    status: "conflict_detected",
    attributes: { multiple: null, participating: false },
    evidence: { participating: { quote: "and no more", span: { start: 10, end: 21 } } },
    conflicts: [{ attribute: "multiple", pairs: [[1, spanA], [2, spanB]] }],
    to_review: [],
  });
  return okResult({
    clause,
    status: "conflict_detected",
    conflict_quotes: [
      [spanA, "one times"],
      [spanB, "two times"],
    ],
    sheet: null,
    notes: [],
  });
}

test("nothing missing or in doubt: the form does not appear", () => {
  const { container } = render(
    <ConfirmForm
      runId="r1"
      result={okResult()}
      deal={emptyDeal([])}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  expect(container.firstChild).toBeNull();
  expect(screen.queryByRole("form")).toBeNull();
});

test("conflict shows both quotes side by side with neither preselected", () => {
  render(
    <ConfirmForm
      runId="r1"
      result={conflictResult()}
      deal={null}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  const fieldset = screen.getByRole("group", { name: /multiple/i });
  const radios = within(fieldset).getAllByRole("radio") as HTMLInputElement[];
  expect(radios).toHaveLength(2);
  expect(radios[0].checked).toBe(false);
  expect(radios[1].checked).toBe(false);
  expect(fieldset.textContent).toContain("“one times” [0–9]");
  expect(fieldset.textContent).toContain("“two times” [20–29]");
  expect(fieldset.textContent).toContain("If skipped, this clause will not be scored.");
});

test("OCR doubt shows both readings and the page image", () => {
  const doubt: OcrDoubt = {
    scope: "clause",
    clause_id: "lp-1",
    attribute: "multiple",
    page: 1,
    first: "1x",
    second: "2x",
    comparison: "differ",
    reason: null,
    candidates: [],
    image_url: "/api/runs/r1/pages/1",
  };
  const clause = baseClause({
    status: "needs_review",
    attributes: { multiple: 1, participating: false },
    evidence: {
      multiple: { quote: "one times", span: spanA },
      participating: { quote: "and no more", span: { start: 10, end: 21 } },
    },
    to_review: ["multiple"],
  });
  render(
    <ConfirmForm
      runId="r1"
      result={okResult({ clause, status: "needs_review", conflict_quotes: [], sheet: null, notes: [] }, [doubt])}
      deal={null}
      ocrDoubts={[doubt]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  expect(screen.getByText(/First reading: 1x/)).toBeTruthy();
  expect(screen.getByText(/Second reading: 2x/)).toBeTruthy();
  const img = screen.getByRole("img", { name: /page 1/i }) as HTMLImageElement;
  expect(new URL(img.src).pathname).toBe("/api/runs/r1/pages/1");
});

test("no page image: the form still works and says the image is not available", async () => {
  const doubt: OcrDoubt = {
    scope: "clause",
    clause_id: "lp-1",
    attribute: "multiple",
    page: 1,
    first: "1x",
    second: "2x",
    comparison: "differ",
    reason: null,
    candidates: [],
    image_url: null,
  };
  const clause = baseClause({
    status: "needs_review",
    attributes: { multiple: 1, participating: false },
    evidence: {
      multiple: { quote: "one times", span: spanA },
      participating: { quote: "and no more", span: { start: 10, end: 21 } },
    },
    to_review: ["multiple"],
  });
  const onSkip = vi.fn();
  render(
    <ConfirmForm
      runId="r1"
      result={okResult({ clause, status: "needs_review", conflict_quotes: [], sheet: null, notes: [] }, [doubt])}
      deal={null}
      ocrDoubts={[doubt]}
      onSaved={vi.fn()}
      onSkip={onSkip}
    />,
  );

  expect(screen.getByText("Page image is not available.")).toBeTruthy();
  expect(screen.queryByRole("img")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Skip all" }));
  expect(onSkip).toHaveBeenCalledTimes(1);
});

test("image load failure falls back to saying the image is not available", () => {
  const doubt: OcrDoubt = {
    scope: "clause",
    clause_id: "lp-1",
    attribute: "multiple",
    page: 2,
    first: "1x",
    second: "2x",
    comparison: "differ",
    reason: null,
    candidates: [],
    image_url: "/api/runs/r1/pages/2",
  };
  const clause = baseClause({
    status: "needs_review",
    attributes: { multiple: 1, participating: false },
    evidence: {
      multiple: { quote: "one times", span: spanA },
      participating: { quote: "and no more", span: { start: 10, end: 21 } },
    },
    to_review: ["multiple"],
  });
  render(
    <ConfirmForm
      runId="r1"
      result={okResult({ clause, status: "needs_review", conflict_quotes: [], sheet: null, notes: [] }, [doubt])}
      deal={null}
      ocrDoubts={[doubt]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  fireEvent.error(screen.getByRole("img", { name: /page 2/i }));
  expect(screen.getByText("Page image is not available.")).toBeTruthy();
});

test("skipping everything still gives a reading, with the gaps stated", async () => {
  const onSkip = vi.fn();
  render(
    <ConfirmForm
      runId="r1"
      result={conflictResult()}
      deal={emptyDeal(["invested"])}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={onSkip}
    />,
  );

  expect(screen.getByText(/If skipped, ownership and payout simulation will be left out\./)).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Skip all" }));
  expect(onSkip).toHaveBeenCalledTimes(1);
  const gaps = onSkip.mock.calls[0][0] as string[];
  expect(gaps.some((gap) => gap.includes("multiple") && gap.includes("not be scored"))).toBe(true);
  expect(gaps.some((gap) => gap.includes("invested") && gap.includes("ownership"))).toBe(true);
});

test.each([
  ["abc", "Enter a positive number"],
  ["0x10", "Enter a positive number"],
  ["-2", "Enter a positive number"],
  ["0", "Enter a positive number"],
])("wrong clause number %s is refused beside its field and nothing is saved", async (bad, message) => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(
    <ConfirmForm
      runId="r1"
      result={conflictResult()}
      deal={null}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  const input = screen.getByLabelText(/Or enter another value for multiple/i);
  await userEvent.type(input, bad);
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));

  expect(fetch).not.toHaveBeenCalled();
  expect(input.getAttribute("aria-invalid")).toBe("true");
  expect(screen.getByRole("alert").textContent).toContain(message);
});

test.each([
  ["not-a-number"],
  ["-500"],
])("wrong deal amount %s is refused beside its field and nothing is saved", async (bad) => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(
    <ConfirmForm
      runId="r1"
      result={okResult()}
      deal={emptyDeal(["invested"])}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  const input = screen.getByLabelText("Invested amount");
  await userEvent.type(input, bad);
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));

  expect(fetch).not.toHaveBeenCalled();
  expect(input.getAttribute("aria-invalid")).toBe("true");
  expect(screen.getByRole("alert").textContent).toMatch(/amount above zero/i);
});

test("a failed save keeps what the user typed", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => new Response(JSON.stringify({ detail: "Server exploded" }), { status: 500 })),
  );
  render(
    <ConfirmForm
      runId="r1"
      result={conflictResult()}
      deal={emptyDeal(["invested"])}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  const other = screen.getByLabelText(/Or enter another value for multiple/i) as HTMLInputElement;
  const invested = screen.getByLabelText("Invested amount") as HTMLInputElement;
  await userEvent.type(other, "1.5");
  await userEvent.type(invested, "2000000");
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));

  expect((await screen.findByRole("alert")).textContent).toContain("Server exploded");
  expect(other.value).toBe("1.5");
  expect(invested.value).toBe("2000000");
});

test("saving a 422 response shows the server error beside the field and keeps values", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            detail: "Some values could not be saved",
            field_errors: { "deal:invested": "say which currency invested is in" },
          }),
          { status: 422 },
        ),
    ),
  );
  render(
    <ConfirmForm
      runId="r1"
      result={okResult()}
      deal={emptyDeal(["invested"])}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  const invested = screen.getByLabelText("Invested amount") as HTMLInputElement;
  await userEvent.type(invested, "2000000");
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));

  const group = screen.getByRole("group", { name: "Invested amount" });
  expect((await within(group).findByRole("alert")).textContent).toContain(
    "say which currency invested is in",
  );
  expect(invested.getAttribute("aria-invalid")).toBe("true");
  expect(invested.value).toBe("2000000");
});

test("suggested column mapping offers a one-click confirmation", async () => {
  const onConfirmMapping = vi.fn();
  render(
    <ConfirmForm
      runId="r1"
      result={okResult()}
      deal={emptyDeal([])}
      ocrDoubts={[]}
      columnMapping={{
        companyId: "acme",
        kind: "cap_table",
        suggestedMapping: { Shareholder: "holder", Series: "share_class" },
      }}
      onConfirmMapping={onConfirmMapping}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  expect(screen.getByText(/Shareholder.*holder/)).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Confirm column mapping" }));
  expect(onConfirmMapping).toHaveBeenCalledWith({ Shareholder: "holder", Series: "share_class" });
});

test("after saving, Upload shows the new score and which values came from the user", async () => {
  const confirmedClause = baseClause({
    status: "ok",
    attributes: { multiple: 2, participating: false, seniority: "senior_to_common" },
    evidence: {
      multiple: { quote: "two times", span: spanB },
      participating: { quote: "and no more", span: { start: 10, end: 21 } },
      seniority: { quote: "senior to common stock", span: { start: 22, end: 44 } },
    },
    user_confirmed: ["multiple"],
    user_supplied: ["series"],
  });
  const savedResult = okResult({
    clause: confirmedClause,
    status: "ok",
    conflict_quotes: [],
    sheet: {
      clause: confirmedClause,
      rule_result: {
        score: 50,
        fired: [["LP-BASE", 20], ["LP-MULT", 30]],
        base_rule_ids: ["LP-BASE"],
        deviations: ["multiple"],
        worse_than_benchmark: true,
        rules_version: "1",
      },
      card: { suit: "pentacles", rank: 5, orientation: "reversed" },
      payout: null,
    },
    notes: [],
  });
  const fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const path = String(url);
    if (path === "/api/uploads") return new Response(JSON.stringify({ run_id: "r1" }), { status: 202 });
    if (path === "/api/runs/r1") {
      return new Response(
        JSON.stringify({ run_id: "r1", state: "done", steps: [], result: conflictResult() }),
        { status: 200 },
      );
    }
    if (path === "/api/runs/r1/deal-terms") {
      return new Response(JSON.stringify({ deal: emptyDeal([]), ocr_doubts: [] }), { status: 200 });
    }
    if (path === "/api/runs/r1/confirm") {
      const body = JSON.parse(String(init?.body));
      expect(body).toEqual({
        clauses: [{ clause_id: "lp-1", attribute: "multiple", value: 2 }],
        deal_terms: [],
      });
      return new Response(
        JSON.stringify({ result: savedResult, deal: emptyDeal([]), deal_doubts: [], warnings: [] }),
        { status: 200 },
      );
    }
    return new Response("unexpected", { status: 500 });
  });
  vi.stubGlobal("fetch", fetch);

  render(<Upload />);
  await userEvent.upload(screen.getByLabelText("Term sheet file"), new File(["text"], "sheet.txt"));
  await userEvent.click(screen.getByRole("button", { name: "Upload" }));

  const fieldset = await screen.findByRole("group", { name: /multiple/i });
  const radios = within(fieldset).getAllByRole("radio");
  await userEvent.click(radios[1]);
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));

  await waitFor(() => expect(screen.getByText(/50 out of 100/)).toBeTruthy());
  const saved = screen.getByRole("region", { name: "Saved values" });
  expect(saved.textContent).toContain("multiple (confirmed by you)");
  expect(saved.textContent).toContain("series (supplied by you)");
  const table = screen.getByRole("table");
  expect(table.textContent).toContain("multiple: 2 (confirmed by you)");
  expect(table.textContent).toContain("series Series A (supplied by you)");
});

test("RiskTable marks user-supplied, user-confirmed, and user-left-out values", () => {
  const clause = baseClause({
    attributes: { multiple: 2, participating: false, seniority: null },
    evidence: { participating: { quote: "and no more", span: { start: 10, end: 21 } } },
    user_supplied: ["multiple"],
    user_confirmed: ["participating"],
    user_left_out: ["seniority"],
  });
  render(
    <RiskTable
      result={okResult({ clause, status: "ok", conflict_quotes: [], sheet: null, notes: [] })}
    />,
  );
  const row = screen.getByRole("row", { name: /liquidation preference/ });
  expect(row.textContent).toContain("multiple: 2 (supplied by you)");
  expect(row.textContent).toContain("participating: false (confirmed by you)");
});

test("list-valued conflict submits string[] and toggling checkboxes clears the radio", async () => {
  const fetch = vi.fn(async () => new Response(JSON.stringify({ result: okResult(), deal: null, deal_doubts: [], warnings: [] }), { status: 200 }));
  vi.stubGlobal("fetch", fetch);
  const dragClause: ClauseReading["clause"] = {
    document_id: "d1",
    clause_id: "da-1",
    clause_type: "drag_along",
    series: "Series A",
    status: "conflict_detected",
    spans: [{ ...spanA, chunk_id: "c1" }],
    attributes: { trigger_holders: null, founder_carve_outs: false },
    evidence: { founder_carve_outs: { quote: "no founder carve-outs", span: { start: 0, end: 21 } } },
    conflicts: [
      {
        attribute: "trigger_holders",
        pairs: [
          [["board"], { start: 22, end: 27 }],
          [["board", "preferred_majority"], { start: 30, end: 60 }],
        ],
      },
    ],
    to_review: [],
    user_supplied: [],
    user_confirmed: [],
    user_left_out: [],
  };
  const dragResult = okResult({
    clause: dragClause,
    status: "conflict_detected",
    conflict_quotes: [
      [{ start: 22, end: 27 }, "board"],
      [{ start: 30, end: 60 }, "board and preferred majority"],
    ],
    sheet: null,
    notes: [],
  });

  render(
    <ConfirmForm
      runId="r1"
      result={dragResult}
      deal={null}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  const group = screen.getByRole("group", { name: /trigger holders/i });
  const radios = within(group).getAllByRole("radio") as HTMLInputElement[];
  await userEvent.click(radios[1]);
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));

  const firstBody = JSON.parse(String((fetch.mock.calls as unknown as [[string, RequestInit]])[0][1].body));
  expect(firstBody.clauses).toEqual([
    { clause_id: "da-1", attribute: "trigger_holders", value: ["board", "preferred_majority"] },
  ]);

  // Toggling a checkbox unchecks the radio selection.
  await userEvent.click(within(group).getByLabelText("common majority"));
  expect(radios[1].checked).toBe(false);
});

test("clearing a selected conflict radio lets the user skip that field", async () => {
  const onSkip = vi.fn();
  render(
    <ConfirmForm
      runId="r1"
      result={conflictResult()}
      deal={null}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={onSkip}
    />,
  );

  const group = screen.getByRole("group", { name: /multiple/i });
  const radios = within(group).getAllByRole("radio") as HTMLInputElement[];
  await userEvent.click(radios[0]);
  expect(radios[0].checked).toBe(true);
  await userEvent.click(within(group).getByRole("button", { name: "Clear choice (skip)" }));
  expect(radios[0].checked).toBe(false);
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));
  expect(onSkip).toHaveBeenCalledTimes(1);
});

test("deal valuation conflict renders side by side and single-candidate quote is shown", () => {
  const base = emptyDeal(["pre_money", "invested", "post_money"]);
  const deal: DealTerms = {
    ...base,
    conflict: {
      pre_money: "8000000",
      invested: "2000000",
      stated_post_money: "12000000",
      computed_post_money: "10000000",
    },
    terms: {
      ...base.terms,
      invested: {
        status: "needs_review",
        stated: null,
        candidates: [
          {
            value: "2000000",
            currency: "USD",
            evidence: { quote: "invested $2,000,000", span: { start: 0, end: 19 } },
          },
        ],
        user_supplied: false,
        user_confirmed: false,
      },
    },
  };

  render(
    <ConfirmForm
      runId="r1"
      result={okResult()}
      deal={deal}
      ocrDoubts={[]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  const banner = screen.getByRole("alert").textContent;
  expect(banner).toContain("8000000");
  expect(banner).toContain("10000000");
  expect(banner).toContain("12000000");
  expect(screen.getByText(/invested \$2,000,000/)).toBeTruthy();
});

test("orphan deal OCR doubt for shares uses share validation and skip hint", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  const doubt: OcrDoubt = {
    scope: "deal",
    clause_id: null,
    attribute: "shares_purchased",
    page: 1,
    first: "100000",
    second: "1000000",
    comparison: "differ",
    reason: null,
    candidates: [],
    image_url: null,
  };

  render(
    <ConfirmForm
      runId="r1"
      result={okResult()}
      deal={emptyDeal([])}
      ocrDoubts={[doubt]}
      onSaved={vi.fn()}
      onSkip={vi.fn()}
    />,
  );

  expect(screen.getByText("If skipped, this value stays marked as not stated.")).toBeTruthy();
  const input = screen.getByLabelText("Shares purchased");
  await userEvent.type(input, "12.5");
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));

  expect(fetch).not.toHaveBeenCalled();
  expect(screen.getByRole("alert").textContent).toMatch(/whole number of shares above zero/i);
});

test("Upload clears resolved deal OCR doubts, hides form, and displays warnings", async () => {
  const dealDoubt: OcrDoubt = {
    scope: "deal",
    clause_id: null,
    attribute: "invested",
    page: 1,
    first: "2000000",
    second: "3000000",
    comparison: "differ",
    reason: null,
    candidates: [],
    image_url: null,
  };
  const fetch = vi.fn(async (url: RequestInfo | URL) => {
    const path = String(url);
    if (path === "/api/uploads") return new Response(JSON.stringify({ run_id: "r1" }), { status: 202 });
    if (path === "/api/runs/r1") {
      return new Response(
        JSON.stringify({ run_id: "r1", state: "done", steps: [], result: okResult() }),
        { status: 200 },
      );
    }
    if (path === "/api/runs/r1/deal-terms") {
      return new Response(
        JSON.stringify({ deal: emptyDeal(["invested"]), ocr_doubts: [dealDoubt] }),
        { status: 200 },
      );
    }
    if (path === "/api/runs/r1/confirm") {
      return new Response(
        JSON.stringify({
          result: okResult(),
          deal: emptyDeal([]),
          deal_doubts: [],
          warnings: ["multiple contradicts clause 'lp-2'"],
        }),
        { status: 200 },
      );
    }
    return new Response("unexpected", { status: 500 });
  });
  vi.stubGlobal("fetch", fetch);

  render(<Upload />);
  await userEvent.upload(screen.getByLabelText("Term sheet file"), new File(["text"], "sheet.txt"));
  await userEvent.click(screen.getByRole("button", { name: "Upload" }));

  const input = await screen.findByLabelText("Invested amount");
  await userEvent.type(input, "2000000");
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));

  await waitFor(() => expect(screen.queryByRole("form", { name: /Missing and doubtful/ })).toBeNull());
  expect(screen.getByRole("alert").textContent).toContain("multiple contradicts clause 'lp-2'");
});
