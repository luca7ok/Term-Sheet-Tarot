import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";

import { PayoutSimulator } from "./payout-simulator";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const OK_CONTEXT = {
  run_id: "r1",
  clause_id: "lp-1",
  status: "ok",
  has_deal_terms: true,
  reason: null,
  missing: [],
  conflicts: [],
  invested: "4000000",
  ownership: "0.2",
  currency: "USD",
  min_exit: "0",
  max_exit: "75000000",
  step: "100000",
  conversion_point: "60000000",
  benchmark_conversion_point: "20000000",
};

function payoutBody(
  exitValue: string,
  seriesPaid: string,
  commonPaid: string,
  benchSeries: string,
  benchCommon: string,
  diffSeries: string,
  diffCommon: string,
  currency: string | null = "USD",
) {
  return {
    run_id: "r1",
    clause_id: "lp-1",
    status: "ok",
    reason: null,
    currency,
    result: {
      exit_value: exitValue,
      payouts: { "Series A": seriesPaid, common: commonPaid },
      benchmark_payouts: { "Series A": benchSeries, common: benchCommon },
      difference: { "Series A": diffSeries, common: diffCommon },
    },
  };
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

test("missing deal terms shows what is missing instead of the slider and chart, and can extract deal numbers", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(
      jsonResponse({
        ...OK_CONTEXT,
        status: "missing_evidence",
        has_deal_terms: false,
        missing: ["invested", "pre_money", "post_money"],
        reason: "deal terms have not been read yet",
        invested: null,
        ownership: null,
        min_exit: null,
        max_exit: null,
        step: null,
        conversion_point: null,
        benchmark_conversion_point: null,
      }),
    )
    .mockResolvedValueOnce(jsonResponse({ run_id: "r1", state: "running", error: null }, 202))
    .mockResolvedValueOnce(jsonResponse({ run_id: "r1", state: "done", error: null }))
    .mockResolvedValueOnce(jsonResponse(OK_CONTEXT));
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);

  expect(await screen.findByText(/deal terms have not been read yet/i)).toBeTruthy();
  expect(screen.getByText(/invested amount/i)).toBeTruthy();
  expect(screen.getByText(/pre-money valuation/i)).toBeTruthy();
  expect(screen.getByText(/post-money valuation/i)).toBeTruthy();
  expect(screen.queryByRole("slider")).toBeNull();
  expect(screen.queryByRole("img")).toBeNull();

  await userEvent.click(screen.getByRole("button", { name: /read deal numbers/i }));

  expect(screen.getByRole("button", { name: /reading deal numbers/i })).toBeTruthy();
  const slider = await screen.findByLabelText(/choose an exit value/i, {}, { timeout: 5000 });
  expect(slider).toBeTruthy();
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/runs/r1/deal",
    expect.objectContaining({ method: "POST" }),
  );
  expect(fetchMock).toHaveBeenCalledTimes(4);
});

test("missing valuation shows what is missing instead of the chart and does not offer extraction again", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValueOnce(
      jsonResponse({
        ...OK_CONTEXT,
        status: "missing_evidence",
        has_deal_terms: true,
        missing: ["pre_money", "post_money"],
        reason: "the valuation is not stated",
        ownership: null,
        min_exit: null,
        max_exit: null,
        step: null,
        conversion_point: null,
        benchmark_conversion_point: null,
      }),
    ),
  );

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);

  expect(await screen.findByText(/the valuation is not stated/i)).toBeTruthy();
  expect(screen.queryByRole("slider")).toBeNull();
  expect(screen.queryByRole("button", { name: /read deal numbers/i })).toBeNull();
});

test("slider is labeled choose an exit value with no starting prediction and no probability", async () => {
  const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(OK_CONTEXT));
  vi.stubGlobal("fetch", fetchMock);

  const { container } = render(<PayoutSimulator runId="r1" clauseId="lp-1" />);

  const slider = await screen.findByLabelText(/choose an exit value/i);
  expect(slider.getAttribute("type")).toBe("range");
  expect(slider.getAttribute("aria-valuetext")).toMatch(/no exit value chosen/i);
  expect(screen.queryByRole("table")).toBeNull();
  expect(container.textContent).not.toMatch(/probability|likely|chance|expected exit/i);
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

test("payouts add up to exit value at both ends and at the conversion point, with chart and table", async () => {
  const answers: Record<string, unknown> = {
    "0": payoutBody("0", "0.000000", "0.000000", "0.000000", "0.000000", "0.000000", "0.000000"),
    "60000000": payoutBody(
      "60000000",
      "12000000.000000",
      "48000000.000000",
      "12000000.000000",
      "48000000.000000",
      "0.000000",
      "0.000000",
    ),
    "75000000": payoutBody(
      "75000000",
      "15000000.000000",
      "60000000.000000",
      "15000000.000000",
      "60000000.000000",
      "0.000000",
      "0.000000",
    ),
  };
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (!init || init.method !== "POST") return jsonResponse(OK_CONTEXT);
    const { exit_value } = JSON.parse(String(init.body)) as { exit_value: string };
    return jsonResponse(answers[exit_value]);
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  const slider = await screen.findByLabelText(/choose an exit value/i);

  const rowTexts = (table: HTMLElement) =>
    within(table)
      .getAllByRole("row")
      .slice(1)
      .map((row) => Array.from(row.querySelectorAll("th, td")).map((cell) => cell.textContent));

  // Move to max end first so moving back to 0 fires onChange cleanly
  fireEvent.change(slider, { target: { value: "75000000" } });
  const maxTable = await screen.findByRole("table", { name: /payout at \$75,000,000/i });
  expect(rowTexts(maxTable)).toEqual([
    ["Series A", "$15,000,000", "$15,000,000", "$0"],
    ["common", "$60,000,000", "$60,000,000", "$0"],
    ["Total", "$75,000,000", "$75,000,000", "$0"],
  ]);
  expect(screen.getByRole("img", { name: /payout comparison/i })).toBeTruthy();

  // Conversion point button jumps straight to 60,000,000
  await userEvent.click(screen.getByRole("button", { name: /jump to conversion point/i }));
  const convTable = await screen.findByRole("table", { name: /payout at \$60,000,000/i });
  expect(rowTexts(convTable)).toEqual([
    ["Series A", "$12,000,000", "$12,000,000", "$0"],
    ["common", "$48,000,000", "$48,000,000", "$0"],
    ["Total", "$60,000,000", "$60,000,000", "$0"],
  ]);

  // Low end: exit value 0 works
  fireEvent.change(slider, { target: { value: "0" } });
  const zeroTable = await screen.findByRole("table", { name: /payout at \$0/i });
  expect(rowTexts(zeroTable)).toEqual([
    ["Series A", "$0", "$0", "$0"],
    ["common", "$0", "$0", "$0"],
    ["Total", "$0", "$0", "$0"],
  ]);
});

test("API error on payout clears stale numbers and shows an alert", async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (!init || init.method !== "POST") return jsonResponse(OK_CONTEXT);
    const { exit_value } = JSON.parse(String(init.body)) as { exit_value: string };
    if (exit_value === "10000000") {
      return jsonResponse(
        payoutBody("10000000", "6800000", "3200000", "4000000", "6000000", "2800000", "-2800000"),
      );
    }
    return jsonResponse({ detail: "exit_value: invalid" }, 422);
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  const slider = await screen.findByLabelText(/choose an exit value/i);
  fireEvent.change(slider, { target: { value: "10000000" } });
  expect(await screen.findByRole("table", { name: /payout at \$10,000,000/i })).toBeTruthy();

  fireEvent.change(slider, { target: { value: "20000000" } });
  expect((await screen.findByRole("alert")).textContent).toContain("exit_value: invalid");
  expect(screen.queryByRole("table")).toBeNull();
});

test("fast movement: last slider position wins even when API replies arrive out of order", async () => {
  const first = deferred<Response>();
  const second = deferred<Response>();
  const third = deferred<Response>();
  const pending: Record<string, ReturnType<typeof deferred<Response>>> = {
    "10000000": first,
    "20000000": second,
    "30000000": third,
  };
  const fetchMock = vi.fn((url: string, init?: RequestInit) => {
    if (!init || init.method !== "POST") return Promise.resolve(jsonResponse(OK_CONTEXT));
    const { exit_value } = JSON.parse(String(init.body)) as { exit_value: string };
    // Intentionally ignore AbortSignal to verify sequence guard too
    return pending[exit_value].promise;
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  const slider = await screen.findByLabelText(/choose an exit value/i);

  fireEvent.change(slider, { target: { value: "10000000" } });
  fireEvent.change(slider, { target: { value: "20000000" } });
  fireEvent.change(slider, { target: { value: "30000000" } });

  // Resolve last first, then stale replies afterwards
  third.resolve(
    jsonResponse(
      payoutBody("30000000", "10800000", "19200000", "6000000", "24000000", "4800000", "-4800000"),
    ),
  );
  await screen.findByRole("table", { name: /payout at \$30,000,000/i });

  second.resolve(
    jsonResponse(
      payoutBody("20000000", "8800000", "11200000", "4000000", "16000000", "4800000", "-4800000"),
    ),
  );
  first.resolve(
    jsonResponse(
      payoutBody("10000000", "6800000", "3200000", "4000000", "6000000", "2800000", "-2800000"),
    ),
  );

  await waitFor(() => {
    const table = screen.getByRole("table", { name: /payout at \$30,000,000/i });
    expect(within(table).getByText("$10,800,000")).toBeTruthy();
    expect(within(table).getByText("-$4,800,000")).toBeTruthy();
  });
});

test("keyboard Home requests exit value 0 even from the initial unselected state", async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (!init || init.method !== "POST") return jsonResponse(OK_CONTEXT);
    return jsonResponse(payoutBody("0", "0", "0", "0", "0", "0", "0"));
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  const slider = await screen.findByLabelText(/choose an exit value/i);
  slider.focus();
  await userEvent.keyboard("{Home}");

  expect(await screen.findByRole("table", { name: /payout at \$0/i })).toBeTruthy();
  expect(fetchMock).toHaveBeenLastCalledWith(
    "/api/runs/r1/payout",
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ clause_id: "lp-1", exit_value: "0" }),
    }),
  );
});

test("clicking the slider at 0 from the initial unselected state requests exit value 0", async () => {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (!init || init.method !== "POST") return jsonResponse(OK_CONTEXT);
    return jsonResponse(payoutBody("0", "0", "0", "0", "0", "0", "0"));
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  const slider = await screen.findByLabelText(/choose an exit value/i);
  await userEvent.click(slider);

  expect(await screen.findByRole("table", { name: /payout at \$0/i })).toBeTruthy();
  expect(fetchMock).toHaveBeenLastCalledWith(
    "/api/runs/r1/payout",
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ clause_id: "lp-1", exit_value: "0" }),
    }),
  );
});

test("renders dynamic holder rows for multi-holder responses", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      if (!init || init.method !== "POST") return jsonResponse(OK_CONTEXT);
      return jsonResponse({
        run_id: "r1",
        clause_id: "lp-1",
        status: "ok",
        reason: null,
        currency: "EUR",
        result: {
          exit_value: "10000000",
          payouts: { "Series B": "4000000", "Series A": "4000000", common: "2000000" },
          benchmark_payouts: { "Series B": "3000000", "Series A": "3000000", common: "4000000" },
          difference: { "Series B": "1000000", "Series A": "1000000", common: "-2000000" },
        },
      });
    }),
  );

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  const slider = await screen.findByLabelText(/choose an exit value/i);
  fireEvent.change(slider, { target: { value: "10000000" } });

  const table = await screen.findByRole("table", { name: /payout at EUR 10,000,000/i });
  expect(within(table).getByRole("rowheader", { name: "Series B" })).toBeTruthy();
  expect(within(table).getByRole("rowheader", { name: "Series A" })).toBeTruthy();
  expect(within(table).getByRole("rowheader", { name: "common" })).toBeTruthy();
  expect(within(table).getByText("-EUR 2,000,000")).toBeTruthy();
});

const NO_DEAL_CONTEXT = {
  ...OK_CONTEXT,
  status: "missing_evidence",
  has_deal_terms: false,
  reason: "deal terms have not been read yet",
};

test("a failed extraction is shown, and a lost poll is asked again", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(jsonResponse(NO_DEAL_CONTEXT))
    .mockResolvedValueOnce(jsonResponse({ run_id: "r1", state: "running", error: null }, 202))
    .mockRejectedValueOnce(new TypeError("fetch failed"))
    .mockResolvedValueOnce(
      jsonResponse({ run_id: "r1", state: "failed", error: "the language model is unavailable" }),
    );
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  await userEvent.click(await screen.findByRole("button", { name: /read deal numbers/i }));

  const alert = await screen.findByRole("alert", {}, { timeout: 5000 });
  expect(alert.textContent).toBe("the language model is unavailable");
  const button = screen.getByRole("button", { name: /^read deal numbers$/i });
  expect(button.getAttribute("aria-disabled")).toBe("false");
}, 10_000);

test("polling stops when the simulator is removed", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const fetchMock = vi
    .fn()
    .mockResolvedValueOnce(jsonResponse(NO_DEAL_CONTEXT))
    .mockImplementation(async () => jsonResponse({ run_id: "r1", state: "running", error: null }));
  vi.stubGlobal("fetch", fetchMock);

  const { unmount } = render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  fireEvent.click(await screen.findByRole("button", { name: /read deal numbers/i }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  unmount();
  await vi.advanceTimersByTimeAsync(5000);

  expect(fetchMock).toHaveBeenCalledTimes(2);
});

test("a failed first load can be tried again", async () => {
  const fetchMock = vi
    .fn()
    .mockRejectedValueOnce(new TypeError("fetch failed"))
    .mockResolvedValueOnce(jsonResponse(OK_CONTEXT));
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  expect(await screen.findByRole("alert")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: /try again/i }));

  expect(await screen.findByLabelText(/choose an exit value/i)).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("a failed payout request can be tried again at exit value 0", async () => {
  let posts = 0;
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (!init || init.method !== "POST") return jsonResponse(OK_CONTEXT);
    posts += 1;
    if (posts === 1) return jsonResponse({ detail: "The database is unavailable" }, 502);
    return jsonResponse(payoutBody("0", "0", "0", "0", "0", "0", "0"));
  });
  vi.stubGlobal("fetch", fetchMock);

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);
  await userEvent.click(await screen.findByLabelText(/choose an exit value/i));
  expect((await screen.findByRole("alert")).textContent).toBe("The database is unavailable");
  await userEvent.click(screen.getByRole("button", { name: /try again/i }));

  expect(await screen.findByRole("table", { name: /payout at \$0/i })).toBeTruthy();
  expect(screen.queryByRole("button", { name: /try again/i })).toBeNull();
  expect(fetchMock).toHaveBeenLastCalledWith(
    "/api/runs/r1/payout",
    expect.objectContaining({ body: JSON.stringify({ clause_id: "lp-1", exit_value: "0" }) }),
  );
});

test("conflicting amounts are shown as a conflict and not as missing", async () => {
  const stated = (value: string, currency: string, quote: string) => ({
    value,
    currency,
    evidence: { quote, span: { start: 0, end: quote.length } },
  });
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValueOnce(
      jsonResponse({
        ...OK_CONTEXT,
        status: "conflict_detected",
        reason: "pre-money plus invested is not the stated post-money",
        conflicts: [
          { name: "invested", stated: stated("4000000", "USD", "Investment: $4,000,000") },
          { name: "pre_money", stated: stated("16000000", "EUR", "Pre-Money: EUR 16,000,000") },
          { name: "post_money", stated: { value: "30000000", currency: "USD", evidence: null } },
        ],
      }),
    ),
  );

  render(<PayoutSimulator runId="r1" clauseId="lp-1" />);

  expect(await screen.findByText(/is not the stated post-money/i)).toBeTruthy();
  const list = screen.getByRole("list", { name: /conflicting amounts/i });
  expect(within(list).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
    "Invested amount: $4,000,000 (“Investment: $4,000,000”)",
    "Pre-money valuation: EUR 16,000,000 (“Pre-Money: EUR 16,000,000”)",
    "Post-money valuation: $30,000,000 (entered by you)",
  ]);
  expect(screen.getAllByRole("list")).toHaveLength(1);
  expect(screen.queryByRole("slider")).toBeNull();
});
