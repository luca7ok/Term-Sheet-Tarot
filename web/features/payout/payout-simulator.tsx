"use client";

import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import type { components } from "../upload/api-types";
import { PayoutChart } from "./payout-chart";
import { formatAmount } from "./payout-format";
import { PayoutTable } from "./payout-table";

type Schemas = components["schemas"];
type PayoutContext = Schemas["PayoutContext"];
type PayoutResponse = Schemas["PayoutResponse"];
type DealState = Schemas["DealState"];

const POLL_MS = 1000;
const RETRIES = 3;

const TERM_LABELS: Record<string, string> = {
  invested: "Invested amount",
  pre_money: "Pre-money valuation",
  post_money: "Post-money valuation",
};

class Refused extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function readJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const body = await response.json().catch(() => null);
  if (!response.ok || body === null) {
    const detail = typeof body?.detail === "string" ? body.detail : "The server could not be reached";
    throw new Refused(detail, response.status);
  }
  return body as T;
}

// reading the state changes nothing, so it is safe to ask again
async function pollDeal(url: string, signal: AbortSignal): Promise<DealState> {
  for (let failures = 1; ; failures++) {
    await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    signal.throwIfAborted();
    try {
      return await readJson<DealState>(url, { signal });
    } catch (problem) {
      const isFinal = problem instanceof Refused && problem.status >= 400 && problem.status < 500;
      if (signal.aborted || isFinal || failures > RETRIES) throw problem;
    }
  }
}

export function PayoutSimulator({ runId, clauseId }: { runId: string; clauseId: string }) {
  const sliderId = useId();
  const [context, setContext] = useState<PayoutContext | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadCount, setLoadCount] = useState(0);
  const [readingDeal, setReadingDeal] = useState(false);
  const [selectedExit, setSelectedExit] = useState<string | null>(null);
  const [payout, setPayout] = useState<PayoutResponse | null>(null);
  const [error, setError] = useState("");
  const requestSeq = useRef(0);
  const activeRequest = useRef<AbortController | null>(null);
  const dealRequest = useRef<AbortController | null>(null);

  const fetchContext = useCallback(
    (signal: AbortSignal) =>
      readJson<PayoutContext>(
        `/api/runs/${runId}/payout?clause_id=${encodeURIComponent(clauseId)}`,
        { signal },
      ),
    [runId, clauseId],
  );

  useEffect(() => {
    const controller = new AbortController();
    fetchContext(controller.signal).then(
      (next) => {
        if (controller.signal.aborted) return;
        setContext(next);
        setLoading(false);
      },
      (problem: unknown) => {
        if (controller.signal.aborted) return;
        setError(problem instanceof Error ? problem.message : "The server could not be reached");
        setLoading(false);
      },
    );
    return () => {
      controller.abort();
      activeRequest.current?.abort();
      dealRequest.current?.abort();
    };
  }, [fetchContext, loadCount]);

  function reloadContext() {
    setContext(null);
    setError("");
    setLoading(true);
    setLoadCount((count) => count + 1);
  }

  const requestPayout = useCallback(
    async (nextExit: string) => {
      setSelectedExit(nextExit);
      setError("");
      const seq = ++requestSeq.current;
      activeRequest.current?.abort();
      const controller = new AbortController();
      activeRequest.current = controller;
      try {
        const body = await readJson<PayoutResponse>(`/api/runs/${runId}/payout`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ clause_id: clauseId, exit_value: nextExit }),
          signal: controller.signal,
        });
        if (seq !== requestSeq.current || controller.signal.aborted) return;
        if (body.status !== "ok" || !body.result) {
          setPayout(null);
          setError(body.reason ?? "The payout could not be calculated");
          return;
        }
        setPayout(body);
      } catch (problem) {
        if (seq !== requestSeq.current || controller.signal.aborted) return;
        setPayout(null);
        setError(problem instanceof Error ? problem.message : "The server could not be reached");
      }
    },
    [runId, clauseId],
  );

  async function readDealNumbers() {
    if (readingDeal) return;
    setReadingDeal(true);
    setError("");
    const { signal } = (dealRequest.current = new AbortController());
    const url = `/api/runs/${runId}/deal`;
    try {
      let deal = await readJson<DealState>(url, { method: "POST", signal });
      while (deal.state === "running") deal = await pollDeal(url, signal);
      if (deal.state === "failed") {
        throw new Error(deal.error ?? "The deal numbers could not be read");
      }
      reloadContext();
    } catch (problem) {
      if (signal.aborted) return;
      setError(problem instanceof Error ? problem.message : "The server could not be reached");
    } finally {
      setReadingDeal(false);
    }
  }

  function onSliderKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (selectedExit === null && event.key === "Home" && context?.min_exit != null) {
      event.preventDefault();
      void requestPayout(context.min_exit);
    }
  }

  if (loading && !context) {
    return (
      <section aria-label={`Payout simulator for ${clauseId}`}>
        <h2>Payout simulator</h2>
        <p role="status">Checking deal numbers…</p>
      </section>
    );
  }

  if (!context || context.status !== "ok") {
    return (
      <section aria-label={`Payout simulator for ${clauseId}`}>
        <h2>Payout simulator</h2>
        {error && <p role="alert">{error}</p>}
        {!context && (
          <button type="button" onClick={reloadContext}>
            Try again
          </button>
        )}
        {context && (
          <>
            <p>{context.reason ?? "Payout cannot be shown until deal numbers are settled."}</p>
            {context.conflicts.length > 0 && (
              <>
                <p>These amounts conflict:</p>
                <ul aria-label="Conflicting amounts">
                  {context.conflicts.map(({ name, stated }, index) => (
                    <li key={index}>
                      {TERM_LABELS[name] ?? name.replaceAll("_", " ")}:{" "}
                      {formatAmount(stated.value, stated.currency ?? null)}{" "}
                      {stated.evidence ? `(“${stated.evidence.quote}”)` : "(entered by you)"}
                    </li>
                  ))}
                </ul>
              </>
            )}
            {context.missing.length > 0 && (
              <ul>
                {context.missing.map((name) => (
                  <li key={name}>{TERM_LABELS[name] ?? name.replaceAll("_", " ")}</li>
                ))}
              </ul>
            )}
            {!context.has_deal_terms && context.status === "missing_evidence" && (
              <button type="button" onClick={readDealNumbers} aria-disabled={readingDeal}>
                {readingDeal ? "Reading deal numbers…" : "Read deal numbers"}
              </button>
            )}
          </>
        )}
      </section>
    );
  }

  const currency = context.currency ?? null;
  const minExit = context.min_exit ?? "0";
  const maxExit = context.max_exit ?? "0";
  const step = context.step ?? "1";
  const conversionPoint = context.conversion_point ?? null;
  const sliderText =
    selectedExit === null ? "No exit value chosen" : formatAmount(selectedExit, currency);

  return (
    <section aria-label={`Payout simulator for ${clauseId}`}>
      <h2>Payout simulator</h2>
      <p>No exit value is predicted. Choose an exit value to compare payouts.</p>
      <div>
        <label htmlFor={sliderId}>Choose an exit value</label>{" "}
        <input
          id={sliderId}
          type="range"
          min={minExit}
          max={maxExit}
          step={step}
          value={selectedExit ?? minExit}
          aria-valuetext={sliderText}
          onChange={(event) => void requestPayout(event.target.value)}
          onClick={(event) => {
            if (requestSeq.current === 0) void requestPayout(event.currentTarget.value);
          }}
          onKeyDown={onSliderKeyDown}
        />{" "}
        <span>{sliderText}</span>
      </div>
      {conversionPoint !== null && (
        <p>
          Conversion point: {formatAmount(conversionPoint, currency)}{" "}
          <button type="button" onClick={() => void requestPayout(conversionPoint)}>
            Jump to conversion point
          </button>
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {error && selectedExit !== null && (
        <button type="button" onClick={() => void requestPayout(selectedExit)}>
          Try again
        </button>
      )}
      {payout?.result ? (
        <>
          <PayoutChart result={payout.result} currency={payout.currency ?? currency} />
          <PayoutTable result={payout.result} currency={payout.currency ?? currency} />
        </>
      ) : (
        selectedExit === null && <p>Choose an exit value to see the payout comparison.</p>
      )}
    </section>
  );
}
