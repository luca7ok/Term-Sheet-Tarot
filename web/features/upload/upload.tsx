"use client";

import { useState, type FormEvent } from "react";

import type { components } from "./api-types";
import { RiskTable } from "./risk-table";

type Schemas = components["schemas"];

const ACCEPTED = ".docx,.htm,.html,.pdf,.txt";
const POLL_MS = 1000;
// the API's MAX_UPLOAD_BYTES. It refuses a larger file too, but the proxy loses that answer
const MAX_BYTES = 20_000_000;
const STEP_WORDS: Record<string, string> = {
  ingest_document: "Ingest the document",
  extract: "Extract the clause",
  ocr_check: "Check the scanned numbers",
  score: "Score the clause",
  payout: "Simulate the payout",
  fact_sheet: "Build the fact sheet",
  compose: "Write and check the paragraph",
};

async function call<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const body = await response.json();
  if (!response.ok) {
    throw new Error(typeof body.detail === "string" ? body.detail : "The request was refused");
  }
  return body as T;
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
      let state = await call<Schemas["RunState"]>(`/api/runs/${run_id}`);
      setRun(state);
      while (state.state === "running") {
        await new Promise((resolve) => setTimeout(resolve, POLL_MS));
        state = await call<Schemas["RunState"]>(`/api/runs/${run_id}`);
        setRun(state);
      }
      setError(state.error ?? "");
    } catch (problem) {
      // a failed fetch or a reply that is not JSON has no message for the user
      setError(
        problem instanceof Error && !(problem instanceof TypeError || problem instanceof SyntaxError)
          ? problem.message
          : "The server could not be reached",
      );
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
    </>
  );
}
