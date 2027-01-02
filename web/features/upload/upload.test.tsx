import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";

import { RiskTable, type ClauseReading, type UploadResult } from "./risk-table";
import { Upload } from "./upload";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const SCRIPT = "<script>window.pwned = true</script>";
const span = { start: 0, end: 9 };
const policy = { policy: "prompt_injection" as const, score: 0.9, threshold: 0.5 };

function reading(status: ClauseReading["status"], extra: Partial<ClauseReading> = {}) {
  const clause = {
    document_id: "d",
    clause_id: "lp-1",
    clause_type: "liquidation_preference" as const,
    series: "Series A",
    status,
    spans: [],
    attributes: {},
    conflicts: [],
    user_supplied: [],
    user_confirmed: [],
    user_left_out: [],
  };
  return { clause, status, conflict_quotes: [], notes: [], ...extra } satisfies ClauseReading;
}

function result(...readings: ClauseReading[]): UploadResult {
  return { status: "ok", document_id: "d", policy, readings, ocr_doubts: [] };
}

function scored(quote: string): ClauseReading {
  const base = reading("ok");
  const clause = {
    ...base.clause,
    attributes: { multiple: 2 },
    evidence: { multiple: { quote, span } },
  };
  const rule_result = {
    score: 70,
    fired: [["LP-BASE", 70] as [string, number]],
    base_rule_ids: ["LP-BASE"],
    deviations: ["2x instead of 1x"],
    worse_than_benchmark: true,
    rules_version: "1",
  };
  const card = { suit: "pentacles" as const, rank: 7, orientation: "reversed" as const };
  return { ...base, clause, sheet: { clause, rule_result, card, payout: null } };
}

test("an ok clause shows its terms, score, benchmark comparison and quote", () => {
  render(<RiskTable result={result(scored("two times"))} />);

  const row = screen.getByRole("row", { name: /liquidation preference/ });
  expect(row.textContent).toContain("multiple: 2");
  expect(within(row).getByRole("cell", { name: "70 out of 100" })).toBeTruthy();
  expect(row.textContent).toContain("Worse than the benchmark: 2x instead of 1x");
  expect(row.textContent).toContain("“two times” [0–9]");
});

test("text from the document is shown as text and never run", () => {
  const { container } = render(<RiskTable result={result(scored(SCRIPT))} />);

  expect(container.textContent).toContain(SCRIPT);
  expect(container.querySelector("script")).toBeNull();
});

test.each([
  ["missing_evidence", "Not found / Needs review"],
  ["needs_review", "Needs manual review"],
] as const)("a %s clause says so and has no score", (status, words) => {
  render(<RiskTable result={result(reading(status))} />);

  const row = screen.getByRole("row", { name: /liquidation preference/ });
  expect(within(row).getByRole("cell", { name: words })).toBeTruthy();
  expect(within(row).getByRole("cell", { name: "No score" })).toBeTruthy();
});

test("a conflict cites both quotes side by side and asks which value governs", () => {
  const other = { start: 20, end: 29 };
  const base = reading("conflict_detected", {
    conflict_quotes: [
      [span, "one times"],
      [other, "two times"],
    ],
  });
  const conflicts = [
    { attribute: "multiple", pairs: [[1, span] as [number, typeof span], [2, other]] as never },
  ];
  render(<RiskTable result={result({ ...base, clause: { ...base.clause, conflicts } })} />);

  const banner = screen.getByRole("alert").textContent;
  expect(banner).toContain("“one times” [0–9]");
  expect(banner).toContain("“two times” [20–29]");
  const row = screen.getByRole("row", { name: /liquidation preference/ });
  expect(within(row).getByRole("cell", { name: "Conflict" })).toBeTruthy();
  const sides = within(row).getAllByRole("listitem").map((item) => item.textContent);
  expect(sides).toEqual(["1: “one times” [0–9]", "2: “two times” [20–29]"]);
  expect(row.textContent).toContain("Which value governs?");
});

test("a quarantined upload shows the reason and no table", () => {
  render(<RiskTable result={{ ...result(), status: "quarantined" }} />);

  expect(screen.getByRole("alert").textContent).toMatch(/quarantined.*prompt injection.*0\.9.*0\.5/);
  expect(screen.queryByRole("table")).toBeNull();
});

function api(...answers: [number, unknown][]) {
  const fetch = vi.fn(async () => {
    const [status, body] = answers.length > 1 ? answers.shift()! : answers[0];
    if (status === 0) throw new TypeError("fetch failed");
    // a string is sent as it is, the way a proxy sends its own error page
    return new Response(typeof body === "string" ? body : JSON.stringify(body), { status });
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

async function uploadWithTheKeyboard() {
  const user = userEvent.setup({ applyAccept: false });
  render(<Upload />);
  await user.tab();
  const input = screen.getByLabelText("Term sheet file");
  expect(document.activeElement).toBe(input);
  // jsdom has no file dialog: the file is set on the focused input
  await user.upload(input, new File(["text"], "sheet.txt"));
  input.focus();
  await user.tab();
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Upload" }));
  await user.keyboard("{Enter}");
}

const running = { run_id: "r", state: "running", steps: [] };
const step = { step: "ingest_document", clause_id: null, status: "ok" };

test("the keyboard alone uploads, and a failed run ends the progress display", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const fetch = api(
    [202, { run_id: "r" }],
    [200, running],
    [200, { run_id: "r", state: "failed", steps: [step], error: "The model service is down" }],
  );

  await uploadWithTheKeyboard();
  expect((await screen.findByRole("status")).textContent).toContain("Reading");
  await act(() => vi.advanceTimersByTimeAsync(1000));

  expect((await screen.findByRole("alert")).textContent).toBe("The model service is down");
  expect(screen.getByRole("status").textContent).toBe("");
  expect(screen.getByRole("list", { name: "Steps that ran" }).textContent).toContain("Ingest");
  await act(() => vi.advanceTimersByTimeAsync(5000));
  expect(fetch).toHaveBeenCalledTimes(3);
});

test.each([
  ["a refused upload", [[415, { detail: "Not accepted" }]], "Not accepted"],
  ["a lost run", [[202, { run_id: "r" }], [404, { detail: "Unknown run" }]], "Unknown run"],
  ["a server error", [[500, "oops"]], "The server could not be reached"],
] as const)("%s shows an error instead of a progress display", async (_, answers, words) => {
  api(...(answers as unknown as [number, unknown][]));

  await uploadWithTheKeyboard();

  expect((await screen.findByRole("alert")).textContent).toContain(words);
  expect(screen.getByRole("status").textContent).toBe("");
});

test("without a file it says so and calls nothing", async () => {
  const fetch = api([202, { run_id: "r" }]);
  render(<Upload />);

  await userEvent.click(screen.getByRole("button", { name: "Upload" }));

  expect(screen.getByRole("alert").textContent).toBe("Choose a file first");
  expect(fetch).not.toHaveBeenCalled();
});

test.each([
  [20_000_000, 1],
  [20_000_001, 0],
])("a file of %i bytes makes %i upload requests", async (size, requests) => {
  const fetch = api([415, { detail: "stop here" }]);
  render(<Upload />);
  const file = new File(["x"], "sheet.txt");
  Object.defineProperty(file, "size", { value: size });

  await userEvent.upload(screen.getByLabelText("Term sheet file"), file);
  await userEvent.click(screen.getByRole("button", { name: "Upload" }));

  expect(fetch).toHaveBeenCalledTimes(requests);
  expect(screen.getByRole("alert").textContent).toMatch(requests ? "stop here" : "larger than");
});

const done = { run_id: "r", state: "done", steps: [step], result: result(reading("needs_review")) };
const accepted: [number, unknown] = [202, { run_id: "r" }];

test.each([
  ["a network error", [0, null]],
  ["a 5xx answer", [503, "Service Unavailable"]],
] as const)("polling gets over %s", async (_, failure) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const fail = failure as unknown as [number, unknown];
  api(accepted, fail, fail, fail, [200, done]);

  await uploadWithTheKeyboard();
  await act(() => vi.advanceTimersByTimeAsync(5000));

  expect(screen.getByRole("table")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

test.each([
  ["a network error", [0, null], 5, "The server could not be reached"],
  ["a 5xx answer", [500, "oops"], 5, "The server could not be reached"],
  ["a 404", [404, { detail: "Unknown run" }], 2, "Unknown run"],
] as const)("polling that always gets %s ends with an error", async (_, failure, calls, words) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const fetch = api(accepted, failure as unknown as [number, unknown]);

  await uploadWithTheKeyboard();
  await act(() => vi.advanceTimersByTimeAsync(10_000));

  expect(screen.getByRole("alert").textContent).toBe(words);
  expect(screen.getByRole("status").textContent).toBe("");
  expect(fetch).toHaveBeenCalledTimes(calls);
});

function inDoubt(to_review: string[] | undefined) {
  const base = scored("two times");
  const attributes = { multiple: 2, participating: false, seniority: null };
  const clause = { ...base.clause, status: "needs_review" as const, attributes, to_review };
  return result({ ...base, status: "needs_review", sheet: null, clause });
}

test.each([
  [["multiple", "seniority"], ["multiple: 2 (in doubt)", "participating: false", "seniority: not stated (in doubt)"], "series Series A"],
  [["series"], ["multiple: 2", "participating: false"], "series Series A (in doubt)"],
  [undefined, ["multiple: 2 (in doubt)", "participating: false (in doubt)", "seniority: not stated (in doubt)"], "series Series A (in doubt)"],
])("with to_review %j the doubtful terms are marked", (to_review, terms, series) => {
  render(<RiskTable result={inDoubt(to_review)} />);

  const cells = within(screen.getByRole("row", { name: /liquidation preference/ }));
  expect(cells.getByRole("rowheader").textContent).toBe(`liquidation preference, ${series}`);
  const shown = within(cells.getAllByRole("list")[0]).getAllByRole("listitem");
  expect(shown.map((item) => item.textContent)).toEqual(terms);
});

const emptyTerm = { status: "missing_evidence", candidates: [], user_supplied: false, user_confirmed: false };
const investedMissing = {
  deal: { document_id: "d", status: "missing_evidence", terms: { invested: emptyTerm }, missing: ["invested"] },
  ocr_doubts: [],
};
const noPayout = { status: "missing_evidence", has_deal_terms: true, missing: [], conflicts: [] };
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

async function chooseFile() {
  await userEvent.upload(screen.getByLabelText("Term sheet file"), new File(["text"], "sheet.txt"));
  await userEvent.click(screen.getByRole("button", { name: "Upload" }));
}

async function saveInvested() {
  await userEvent.type(await screen.findByLabelText("Invested amount"), "2000000");
  await userEvent.click(screen.getByRole("button", { name: "Save answers" }));
}

test.each([
  ["a saved answer", 200],
  ["a failed save", 500],
])("%s for an earlier upload does not change the newer one", async (_, status) => {
  let answerA: ((answer: Response) => void) | undefined;
  let uploads = 0;
  const fetch = vi.fn(async (url: string) => {
    if (url === "/api/uploads") return reply({ run_id: uploads++ ? "b" : "a" }, 202);
    if (url === "/api/runs/a/confirm") return new Promise<Response>((done) => (answerA = done));
    if (url.endsWith("/deal-terms")) return reply(investedMissing);
    const run_id = url.slice(-1);
    const other = reading("needs_review", { notes: [`notes of ${run_id}`] });
    return reply({ run_id, state: "done", steps: [], result: result(other) });
  });
  vi.stubGlobal("fetch", fetch);
  render(<Upload />);
  await chooseFile();
  await saveInvested();

  await chooseFile();
  await screen.findByText("notes of b");
  await screen.findByLabelText("Invested amount");
  const late = result(reading("ok", { notes: ["late answer of a"] }));
  await act(async () => {
    answerA?.(reply({ result: late, deal: null, deal_doubts: [], warnings: [] }, status));
    await new Promise((resolve) => setTimeout(resolve, 20));
  });

  expect(screen.getByText("notes of b")).toBeTruthy();
  expect(screen.queryByText("late answer of a")).toBeNull();
  expect(screen.queryByText("notes of a")).toBeNull();
  expect(screen.queryByRole("region", { name: "Saved values" })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("the deal numbers are asked for again after a failed answer", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  api(accepted, [200, done], [500, "Internal Server Error"], [0, null], [200, investedMissing]);

  await uploadWithTheKeyboard();
  await act(() => vi.advanceTimersByTimeAsync(5000));

  expect(screen.getByLabelText("Invested amount")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("after a failed save the run is read again, and what was not saved stays typed", async () => {
  const calls: string[] = [];
  const fetch = vi.fn(async (url: string) => {
    calls.push(url);
    const failed = calls.includes("/api/runs/r/confirm");
    if (url === "/api/uploads") return reply({ run_id: "r" }, 202);
    if (url.endsWith("/confirm")) return reply({ detail: "Saved: multiple. Not saved: invested." }, 409);
    if (url.endsWith("/deal-terms")) return reply(investedMissing);
    const notes = [failed ? "stored now" : "stored before"];
    return reply({ ...done, result: result(reading("needs_review", { notes })) });
  });
  vi.stubGlobal("fetch", fetch);
  render(<Upload />);
  await chooseFile();
  await saveInvested();

  expect(await screen.findByText("stored now")).toBeTruthy();
  expect(screen.getByRole("alert").textContent).toBe("Saved: multiple. Not saved: invested.");
  expect((screen.getByLabelText("Invested amount") as HTMLInputElement).value).toBe("2000000");
  // the API answers the deal request after the save has ended, so the run is read last
  expect(calls.slice(-2)).toEqual(["/api/runs/r/deal-terms", "/api/runs/r"]);
});

test("a save whose answer was lost still says so when nothing is left to ask", async () => {
  let isSaved = false;
  const settled = { ...investedMissing, deal: { ...investedMissing.deal, status: "ok", missing: [] } };
  const ready = { ...done, result: result(scored("two times")) };
  const fetch = vi.fn(async (url: string) => {
    if (url === "/api/uploads") return reply({ run_id: "r" }, 202);
    if (url.endsWith("/confirm")) {
      isSaved = true;
      throw new TypeError("fetch failed");
    }
    if (url.endsWith("/deal-terms")) return reply(isSaved ? settled : investedMissing);
    if (url.includes("/payout?")) return reply(noPayout);
    return reply(ready);
  });
  vi.stubGlobal("fetch", fetch);
  render(<Upload />);
  await chooseFile();
  await saveInvested();

  await waitFor(() => expect(screen.queryByLabelText("Invested amount")).toBeNull());
  expect(screen.getByRole("alert").textContent).toContain("The server could not be reached");
});

test.each([
  ["saved", 200],
  ["only partly saved", 409],
])("the payout loads after the deal numbers, and again after answers are %s", async (_, status) => {
  const calls: string[] = [];
  const settled = { ...investedMissing.deal, status: "ok", missing: [] };
  const ready = result(scored("two times"));
  const fetch = vi.fn(async (url: string) => {
    calls.push(url);
    const isSaved = calls.includes("/api/runs/r/confirm");
    if (url === "/api/uploads") return reply({ run_id: "r" }, 202);
    if (url.endsWith("/confirm")) {
      return reply({ result: ready, deal: settled, deal_doubts: [], warnings: [], detail: "Partly" }, status);
    }
    if (url.endsWith("/deal-terms")) {
      return reply(isSaved ? { ...investedMissing, deal: settled } : investedMissing);
    }
    if (url.includes("/payout?")) {
      const reason = isSaved ? "payout after the save" : "payout before the save";
      return reply({ status: "missing_evidence", has_deal_terms: true, reason, missing: [], conflicts: [] });
    }
    return reply({ ...done, result: ready });
  });
  vi.stubGlobal("fetch", fetch);
  render(<Upload />);
  await chooseFile();

  expect(await screen.findByText("payout before the save")).toBeTruthy();
  const payoutAt = calls.findIndex((url) => url.includes("/payout?"));
  expect(payoutAt).toBeGreaterThan(calls.indexOf("/api/runs/r/deal-terms"));

  await saveInvested();

  expect(await screen.findByText("payout after the save")).toBeTruthy();
  expect(screen.queryByText("payout before the save")).toBeNull();
});
