"use client";

import { useState, type FormEvent } from "react";

import { PayoutSimulator } from "../payout/payout-simulator";
import type { components } from "./api-types";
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

// reading a run changes nothing, so it is safe to ask again. An upload is never sent twice
async function poll(runId: string) {
  for (let failures = 1; ; failures++) {
    try {
      return await call<Schemas["RunState"]>(`/api/runs/${runId}`);
    } catch (problem) {
      const isFinal = problem instanceof Refused && problem.status >= 400 && problem.status < 500;
      if (isFinal || failures > RETRIES) throw problem;
      await pause();
    }
  }
}

export function Upload() {
  const [run, setRun] = useState<Schemas["RunState"] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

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
    setError("");
    setRun(null);
    try {
      const { run_id } = await call<Schemas["UploadAccepted"]>("/api/uploads", {
        method: "POST",
        body,
      });
      let state = await poll(run_id);
      setRun(state);
      while (state.state === "running") {
        await pause();
        state = await poll(run_id);
        setRun(state);
      }
      setError(state.error ?? "");
    } catch (problem) {
      // a failed fetch or a reply that is not JSON has no message for the user
      setError(problem instanceof Refused ? problem.message : "The server could not be reached");
    } finally {
      setBusy(false);
    }
  }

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
      <p role="status">{busy ? "Reading the term sheet…" : ""}</p>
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
      {run?.state === "done" &&
        run.result?.status === "ok" &&
        run.result.readings
          .filter(
            (reading) =>
              reading.status === "ok" && reading.clause.clause_type === "liquidation_preference",
          )
          .map((reading) => (
            <PayoutSimulator
              key={reading.clause.clause_id}
              runId={run.run_id}
              clauseId={reading.clause.clause_id}
            />
          ))}
    </>
  );
}
