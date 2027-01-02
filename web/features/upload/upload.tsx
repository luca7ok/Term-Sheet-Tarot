"use client";

import { useRef, useState, type FormEvent } from "react";

import { PayoutSimulator } from "../payout/payout-simulator";
import type { components } from "./api-types";
import { ConfirmForm } from "./confirm-form";
import { RiskTable } from "./risk-table";

type Schemas = components["schemas"];

const ACCEPTED = ".docx,.htm,.html,.pdf,.txt";
const POLL_MS = 1000;
// the API's MAX_UPLOAD_BYTES. It refuses a larger file too, but the proxy loses that answer
const MAX_BYTES = 20_000_000;
const RETRIES = 3;
const STEP_WORDS: Record<string, string> = {
  ingest_document: "Ingest the document",
  extract: "Extract the clause",
  ocr_check: "Check the scanned numbers",
  score: "Score the clause",
  payout: "Simulate the payout",
  fact_sheet: "Build the fact sheet",
  compose: "Write and check the paragraph",
};

class Refused extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  // a proxy sends its own error page, which is not JSON
  const body = await response.json().catch(() => null);
  if (!response.ok || body === null) {
    const detail = typeof body?.detail === "string" ? body.detail : "The server could not be reached";
    throw new Refused(detail, response.status);
  }
  return body as T;
}

const pause = () => new Promise((resolve) => setTimeout(resolve, POLL_MS));

// for requests that are safe to repeat: reading a run changes nothing, and the API answers a
// repeated deal-terms request from the trace. An upload or a save is never sent twice
async function callWithRetries<T>(url: string, init?: RequestInit): Promise<T> {
  for (let failures = 1; ; failures++) {
    try {
      return await call<T>(url, init);
    } catch (problem) {
      const isFinal = problem instanceof Refused && problem.status >= 400 && problem.status < 500;
      if (isFinal || failures > RETRIES) throw problem;
      await pause();
    }
  }
}

const poll = (runId: string) => callWithRetries<Schemas["RunState"]>(`/api/runs/${runId}`);
const readDeal = (runId: string) =>
  callWithRetries<Schemas["DealReview"]>(`/api/runs/${runId}/deal-terms`, { method: "POST" });

interface UserEntry {
  key: string;
  text: string;
}

function userEntries(
  result: Schemas["UploadResult"],
  deal: Schemas["DealTerms"] | null,
): UserEntry[] {
  const entries: UserEntry[] = [];
  for (const reading of result.readings) {
    const cid = reading.clause.clause_id;
    const prefix = result.readings.length > 1 ? `${cid}: ` : "";
    for (const name of reading.clause.user_supplied ?? []) {
      entries.push({ key: `${cid}:${name}:supplied`, text: `${prefix}${name.replaceAll("_", " ")} (supplied by you)` });
    }
    for (const name of reading.clause.user_confirmed ?? []) {
      entries.push({ key: `${cid}:${name}:confirmed`, text: `${prefix}${name.replaceAll("_", " ")} (confirmed by you)` });
    }
    for (const name of reading.clause.user_left_out ?? []) {
      entries.push({ key: `${cid}:${name}:left_out`, text: `${prefix}${name.replaceAll("_", " ")} (left out by you)` });
    }
  }
  if (deal) {
    for (const [name, term] of Object.entries(deal.terms)) {
      if (term.user_supplied) {
        entries.push({ key: `deal:${name}:supplied`, text: `${name.replaceAll("_", " ")} (supplied by you)` });
      }
      if (term.user_confirmed) {
        entries.push({ key: `deal:${name}:confirmed`, text: `${name.replaceAll("_", " ")} (confirmed by you)` });
      }
    }
  }
  return entries;
}

export function Upload() {
  const [run, setRun] = useState<Schemas["RunState"] | null>(null);
  const [deal, setDeal] = useState<Schemas["DealTerms"] | null>(null);
  const [dealDoubts, setDealDoubts] = useState<Schemas["OcrDoubt"][]>([]);
  const [dealLoading, setDealLoading] = useState(false);
  // a payout read before a save is out of date, so each change loads the simulators again
  const [dealVersion, setDealVersion] = useState(0);
  const [savedNotice, setSavedNotice] = useState<Schemas["ConfirmResponse"] | null>(null);
  const [skippedGaps, setSkippedGaps] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // the run on the page, for replies that arrive after a newer upload
  const currentRun = useRef<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const input = event.currentTarget.elements.namedItem("file") as HTMLInputElement;
    const file = input.files?.[0];
    if (!file || file.size > MAX_BYTES) {
      setError(file ? `The file is larger than the limit of ${MAX_BYTES} bytes` : "Choose a file first");
      return;
    }
    const body = new FormData(event.currentTarget);
    setBusy(true);
    currentRun.current = null;
    setError("");
    setRun(null);
    setDeal(null);
    setDealDoubts([]);
    setDealLoading(false);
    setSavedNotice(null);
    setSkippedGaps(null);
    try {
      const { run_id } = await call<Schemas["UploadAccepted"]>("/api/uploads", {
        method: "POST",
        body,
      });
      currentRun.current = run_id;
      let state = await poll(run_id);
      setRun(state);
      while (state.state === "running") {
        await pause();
        state = await poll(run_id);
        setRun(state);
      }
      setError(state.error ?? "");
      if (state.state === "done" && state.result?.status === "ok") {
        setDealLoading(true);
        try {
          const review = await readDeal(run_id);
          if (review && typeof review === "object" && "deal" in review && review.deal) {
            setDeal(review.deal);
            setDealDoubts(review.ocr_doubts ?? []);
          }
        } catch (problem) {
          setError(problem instanceof Refused ? problem.message : "The server could not be reached");
        } finally {
          setDealLoading(false);
        }
      }
    } catch (problem) {
      // a failed fetch or a reply that is not JSON has no message for the user
      setError(problem instanceof Refused ? problem.message : "The server could not be reached");
    } finally {
      setBusy(false);
    }
  }

  function handleSaved(runId: string, response: Schemas["ConfirmResponse"]) {
    if (currentRun.current !== runId) return;
    setRun((prev) => (prev ? { ...prev, result: response.result } : prev));
    if (response.deal) setDeal(response.deal);
    setDealDoubts(response.deal_doubts ?? []);
    setSavedNotice(response);
    setDealVersion((version) => version + 1);
    setSkippedGaps(null);
  }

  async function readAgain(runId: string) {
    if (currentRun.current !== runId) return;
    try {
      // first the deal: the API answers it after a save that is still running
      const review = await readDeal(runId);
      const state = await poll(runId);
      if (currentRun.current !== runId) return;
      setDeal(review.deal);
      setDealDoubts(review.ocr_doubts ?? []);
      setRun(state);
      setDealVersion((version) => version + 1);
    } catch (problem) {
      if (currentRun.current !== runId) return;
      const reason = problem instanceof Refused ? problem.message : "The server could not be reached";
      setError(`The saved values could not be read again: ${reason}`);
    }
  }

  const allDoubts = [...(run?.result?.ocr_doubts ?? []), ...dealDoubts];
  const savedEntries = savedNotice ? userEntries(savedNotice.result, savedNotice.deal ?? deal) : [];

  return (
    <>
      <form onSubmit={submit}>
        <label htmlFor="file">Term sheet file</label>{" "}
        <input id="file" name="file" type="file" accept={ACCEPTED} />{" "}
        {/* not disabled while busy, which would drop the keyboard focus */}
        <button type="submit" aria-disabled={busy}>
          Upload
        </button>
      </form>
      <p role="status">
        {busy ? (dealLoading ? "Checking missing deal numbers…" : "Reading the term sheet…") : ""}
      </p>
      {error && <p role="alert">{error}</p>}
      {run && run.steps.length > 0 && (
        <ol aria-label="Steps that ran">
          {run.steps.map((step, index) => (
            <li key={index}>
              {STEP_WORDS[step.step] ?? step.step}
              {step.clause_id && ` (${step.clause_id})`}: {step.status.replaceAll("_", " ")}
            </li>
          ))}
        </ol>
      )}
      {run?.result && <RiskTable result={run.result} />}
      {savedNotice && (
        <section aria-label="Saved values">
          <p role="status">Answers saved.</p>
          {savedEntries.length > 0 && (
            <ul>
              {savedEntries.map((entry) => (
                <li key={entry.key}>{entry.text}</li>
              ))}
            </ul>
          )}
          {savedNotice.warnings.length > 0 && (
            <div role="alert">
              <strong>Warnings:</strong>
              <ul>
                {savedNotice.warnings.map((warning) => (
                  <li key={warning}>{warning}</li>
                ))}
              </ul>
            </div>
          )}
          {savedNotice.deal?.ownership && (
            <p>Computed ownership: {savedNotice.deal.ownership}</p>
          )}
        </section>
      )}
      {skippedGaps && skippedGaps.length > 0 && (
        <section aria-label="Gaps left open">
          <p>Reading shown with gaps left open:</p>
          <ul>
            {skippedGaps.map((gap) => (
              <li key={gap}>{gap}</li>
            ))}
          </ul>
        </section>
      )}
      {run?.state === "done" && run.result?.status === "ok" && !dealLoading && !skippedGaps && (
        <ConfirmForm
          runId={run.run_id}
          result={run.result}
          deal={deal}
          ocrDoubts={allDoubts}
          onSaved={(response) => handleSaved(run.run_id, response)}
          onSaveFailed={() => readAgain(run.run_id)}
          onSkip={setSkippedGaps}
        />
      )}
      {run?.state === "done" &&
        run.result?.status === "ok" &&
        !dealLoading &&
        run.result.readings
          .filter(
            (reading) =>
              reading.status === "ok" && reading.clause.clause_type === "liquidation_preference",
          )
          .map((reading) => (
            <PayoutSimulator
              key={`${reading.clause.clause_id}:${dealVersion}`}
              runId={run.run_id}
              clauseId={reading.clause.clause_id}
            />
          ))}
    </>
  );
}
