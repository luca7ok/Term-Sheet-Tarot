"use client";

import Image from "next/image";
import { useState, type FormEvent } from "react";

import type { components } from "./api-types";
import type { ClauseReading, UploadResult } from "./risk-table";

type Schemas = components["schemas"];
type DealTermName = Schemas["DealTermName"];
type DealTerms = Schemas["DealTerms"];
type OcrDoubt = Schemas["OcrDoubt"];
type ConfirmResponse = Schemas["ConfirmResponse"];
type Span = Schemas["Span"];

export interface ColumnMappingSuggestion {
  companyId: string;
  kind: "cap_table" | "kpi";
  suggestedMapping: Record<string, string>;
}

interface ConfirmFormProps {
  runId: string;
  result: UploadResult;
  deal: DealTerms | null;
  ocrDoubts: readonly OcrDoubt[];
  columnMapping?: ColumnMappingSuggestion;
  onConfirmMapping?: (mapping: Record<string, string>) => void;
  onSaved: (response: ConfirmResponse) => void;
  // some answers can be stored although the save failed, so the page has to read the run again
  onSaveFailed?: () => Promise<void>;
  onSkip: (gaps: string[]) => void;
}

interface ConflictOption {
  id: string;
  valueLabel: string;
  quote: string;
  span: Span | null;
  rawValue: boolean | number | string | string[];
  currency: string | null;
}

interface StatedItem {
  valueLabel: string;
  quote: string | null;
  span: Span | null;
  byUser?: boolean;
}

interface FieldItem {
  key: string;
  label: string;
  skipHint: string;
  gapText: string;
  kind: "clause" | "deal";
  clauseId?: string;
  attribute?: string;
  dealName?: DealTermName;
  inputType: "positive" | "int" | "boolean" | "text" | "enum" | "multi" | "money" | "shares";
  options?: readonly string[];
  conflictOptions?: readonly ConflictOption[];
  stated?: StatedItem;
  reason?: string;
  mayBeAbsent?: boolean;
  ocrDoubts: readonly OcrDoubt[];
}

// the id of the "Not stated in the document" choice. The other choices have a number
const ABSENT = "absent";

const CLAUSE_REQUIRED: Record<string, readonly string[]> = {
  liquidation_preference: ["multiple", "participating"],
  anti_dilution: ["method", "pay_to_play"],
  board_composition: ["investor_seats", "common_seats", "independent_seats"],
  drag_along: ["trigger_holders", "founder_carve_outs"],
  protective_provisions: ["veto_matters", "voting_threshold"],
};

const CLAUSE_FIELDS: Record<string, readonly string[]> = {
  liquidation_preference: [
    "multiple",
    "participating",
    "participation_cap_multiple",
    "seniority",
    "dividends_included",
    "original_issue_price",
  ],
  anti_dilution: ["method", "pay_to_play"],
  board_composition: ["investor_seats", "common_seats", "independent_seats"],
  drag_along: ["trigger_holders", "founder_carve_outs"],
  protective_provisions: ["veto_matters", "voting_threshold"],
};

const ENUM_OPTIONS: Record<string, readonly string[]> = {
  seniority: [
    "senior_to_common",
    "senior_to_prior_preferred",
    "pari_passu_with_preferred",
    "junior_to_prior_preferred",
  ],
  dividends_included: ["none", "declared_unpaid_only", "cumulative"],
  method: [
    "broad_based_weighted_average",
    "narrow_based_weighted_average",
    "full_ratchet",
    "none",
  ],
  voting_threshold: ["majority", "supermajority"],
  trigger_holders: ["board", "preferred_majority", "common_majority"],
  veto_matters: [
    "amend_charter",
    "new_senior_security",
    "change_board_size",
    "dividends",
    "liquidation_or_sale",
    "debt_above_threshold",
    "redemption",
  ],
};

const POSITIVE_FIELDS = new Set(["multiple", "participation_cap_multiple", "original_issue_price"]);
const INT_FIELDS = new Set(["investor_seats", "common_seats", "independent_seats"]);
const BOOLEAN_FIELDS = new Set(["participating", "pay_to_play", "founder_carve_outs"]);
const MULTI_FIELDS = new Set(["trigger_holders", "veto_matters"]);
const MONEY_TERMS = new Set<DealTermName>(["invested", "pre_money", "post_money", "share_price"]);
const SHARE_TERMS = new Set<DealTermName>(["shares_purchased", "fully_diluted_shares"]);
const OWNERSHIP_TERMS = new Set<DealTermName>(["invested", "pre_money", "post_money"]);

const DEAL_LABELS: Record<DealTermName, string> = {
  company_name: "Company name",
  round: "Round",
  series: "Series",
  invested: "Invested amount",
  pre_money: "Pre-money valuation",
  post_money: "Post-money valuation",
  share_price: "Share price",
  shares_purchased: "Shares purchased",
  fully_diluted_shares: "Fully diluted shares",
};

const words = (name: string) => name.replaceAll("_", " ");
const valueText = (raw: unknown) => (Array.isArray(raw) ? raw.map(words).join(", ") : String(raw));
const moneyText = ({ value, currency }: Schemas["StatedValue"]) =>
  currency ? `${currency} ${value}` : value;
const cite = (quote: string, span: Span | null) =>
  span ? `“${quote}” [${span.start}–${span.end}]` : `“${quote}”`;

const POSITIVE_DECIMAL_RE = /^(?:\d+(?:\.\d+)?|\.\d+)$/;
const DEAL_MONEY_RE = /^(?:[A-Z]{3}\s*|[$€£¥]\s*)?\d[\d,]*(?:\.\d+)?(?:\s*(?:k|m|b|thousand|million|billion))?$/i;
const DEAL_SHARES_RE = /^\d[\d,]*(?:\s*(?:k|m|b|thousand|million|billion))?$/i;

function dealInputType(name: DealTermName): FieldItem["inputType"] {
  if (MONEY_TERMS.has(name)) return "money";
  if (SHARE_TERMS.has(name)) return "shares";
  return "text";
}

function dealSkipCopy(name: DealTermName): { skipHint: string; gapText: string } {
  const affectsOwnership = OWNERSHIP_TERMS.has(name);
  return {
    skipHint: affectsOwnership
      ? "If skipped, ownership and payout simulation will be left out."
      : "If skipped, this value stays marked as not stated.",
    gapText: `${name}: ${affectsOwnership ? "ownership and payout skipped" : "not stated"}`,
  };
}

// one attribute in doubt is enough to stop the score, whether the score needs it or not
function clauseCopy(clause: ClauseReading["clause"] | undefined, attr: string) {
  const label = clause
    ? `${words(attr)} (${words(clause.clause_type)}, ${clause.series ?? "series not stated"})`
    : words(attr);
  return {
    label,
    skipHint: "If skipped, this clause will not be scored.",
    gapText: `${label}: clause will not be scored`,
    mayBeAbsent: clause && !CLAUSE_REQUIRED[clause.clause_type]?.includes(attr),
  };
}

function statedInClause({ clause }: ClauseReading, attr: string): StatedItem | undefined {
  const value =
    attr === "series" ? clause.series : (clause.attributes as Record<string, unknown>)[attr];
  if (value === null || value === undefined) return undefined;
  const evidence = clause.evidence?.[attr];
  return {
    valueLabel: valueText(value),
    quote: evidence?.quote ?? null,
    span: evidence?.span ?? null,
  };
}

function clauseReason(reading: ClauseReading, attr: string): string {
  const about = reading.notes.filter(
    // a note can quote the document after its first quote mark
    (note) => !note.startsWith("not settled yet") && note.split('"')[0].split(/\W+/).includes(attr),
  );
  if (about.length > 0) return about.join(" ");
  if (statedInClause(reading, attr)) return "The check against the document did not settle this value";
  return reading.clause.status === "missing_evidence"
    ? "Not found in the document"
    : "No value could be confirmed in the document";
}

function clauseInputType(name: string): FieldItem["inputType"] {
  if (POSITIVE_FIELDS.has(name)) return "positive";
  if (INT_FIELDS.has(name)) return "int";
  if (BOOLEAN_FIELDS.has(name)) return "boolean";
  if (MULTI_FIELDS.has(name)) return "multi";
  if (name in ENUM_OPTIONS) return "enum";
  return "text";
}

function quoteFor(reading: ClauseReading, span: Span): string {
  const found = reading.conflict_quotes.find(
    ([at]) => at.start === span.start && at.end === span.end,
  );
  return found?.[1] ?? "";
}

function doubtKey(doubt: OcrDoubt): string {
  return doubt.scope === "clause"
    ? `clause:${doubt.clause_id ?? ""}:${doubt.attribute}`
    : `deal:${doubt.attribute}`;
}

function buildItems(
  result: UploadResult,
  deal: DealTerms | null,
  ocrDoubts: readonly OcrDoubt[],
): FieldItem[] {
  const doubtsByKey = new Map<string, OcrDoubt[]>();
  for (const doubt of ocrDoubts) {
    const key = doubtKey(doubt);
    doubtsByKey.set(key, [...(doubtsByKey.get(key) ?? []), doubt]);
  }
  const usedDoubts = new Set<string>();
  const items: FieldItem[] = [];

  for (const reading of result.readings) {
    const { clause } = reading;
    const conflicting = new Set(clause.conflicts.map((conflict) => conflict.attribute));

    for (const conflict of clause.conflicts) {
      const key = `clause:${clause.clause_id}:${conflict.attribute}`;
      const options: ConflictOption[] = conflict.pairs.map(([raw, span], idx) => ({
        id: `${idx}`,
        valueLabel: valueText(raw),
        quote: quoteFor(reading, span),
        span,
        rawValue: Array.isArray(raw) ? [...raw] : raw,
        currency: null,
      }));
      usedDoubts.add(key);
      items.push({
        key,
        ...clauseCopy(clause, conflict.attribute),
        kind: "clause",
        clauseId: clause.clause_id,
        attribute: conflict.attribute,
        inputType: clauseInputType(conflict.attribute),
        options: ENUM_OPTIONS[conflict.attribute],
        conflictOptions: options,
        ocrDoubts: doubtsByKey.get(key) ?? [],
      });
    }

    let doubtful: string[];
    if (clause.to_review == null && clause.status === "needs_review") {
      doubtful = [...(CLAUSE_FIELDS[clause.clause_type] ?? [])];
    } else if (
      clause.status === "missing_evidence" &&
      (!clause.to_review || clause.to_review.length === 0)
    ) {
      doubtful = [...(CLAUSE_REQUIRED[clause.clause_type] ?? [])];
    } else {
      doubtful = [...(clause.to_review ?? [])];
    }

    for (const attr of doubtful) {
      if (conflicting.has(attr)) continue;
      const key = `clause:${clause.clause_id}:${attr}`;
      usedDoubts.add(key);
      items.push({
        key,
        ...clauseCopy(clause, attr),
        kind: "clause",
        clauseId: clause.clause_id,
        attribute: attr,
        inputType: clauseInputType(attr),
        options: ENUM_OPTIONS[attr],
        stated: statedInClause(reading, attr),
        reason: clauseReason(reading, attr),
        ocrDoubts: doubtsByKey.get(key) ?? [],
      });
    }
  }

  for (const name of deal?.missing ?? []) {
    const term = deal?.terms[name];
    const key = `deal:${name}`;
    const label = DEAL_LABELS[name];
    const { skipHint, gapText } = dealSkipCopy(name);
    const candidates = term?.candidates ?? [];
    const conflictOptions: ConflictOption[] | undefined =
      term && (term.status === "conflict_detected" || candidates.length >= 2)
        ? candidates.map((candidate, idx) => ({
            id: `${idx}`,
            valueLabel: moneyText(candidate),
            quote: candidate.evidence?.quote ?? "",
            span: candidate.evidence?.span ?? null,
            rawValue: candidate.value,
            currency: candidate.currency ?? null,
          }))
        : undefined;
    const single = term?.stated ?? (conflictOptions ? null : candidates[0]);
    const stated: StatedItem | undefined = single
      ? {
          valueLabel: moneyText(single),
          quote: single.evidence?.quote ?? null,
          span: single.evidence?.span ?? null,
          byUser: term?.user_supplied,
        }
      : undefined;
    usedDoubts.add(key);
    items.push({
      key,
      label,
      skipHint,
      gapText,
      kind: "deal",
      dealName: name,
      inputType: dealInputType(name),
      conflictOptions,
      stated,
      // a term that is ok by itself is in doubt because of the reason that stopped the ownership
      reason: term?.reason ?? (term?.stated ? (deal?.ownership_reason ?? undefined) : undefined),
      ocrDoubts: doubtsByKey.get(key) ?? [],
    });
  }

  const clauses = new Map(
    result.readings.map((reading) => [reading.clause.clause_id, reading.clause]),
  );
  for (const [key, doubts] of doubtsByKey) {
    if (usedDoubts.has(key)) continue;
    const [doubt] = doubts;
    if (doubt.scope === "deal") {
      const name = doubt.attribute as DealTermName;
      const { skipHint, gapText } = dealSkipCopy(name);
      items.push({
        key,
        label: DEAL_LABELS[name] ?? words(doubt.attribute),
        skipHint,
        gapText,
        kind: "deal",
        dealName: name,
        inputType: dealInputType(name),
        ocrDoubts: doubts,
      });
    } else {
      items.push({
        key,
        ...clauseCopy(clauses.get(doubt.clause_id ?? ""), doubt.attribute),
        kind: "clause",
        clauseId: doubt.clause_id ?? undefined,
        attribute: doubt.attribute,
        inputType: clauseInputType(doubt.attribute),
        options: ENUM_OPTIONS[doubt.attribute],
        ocrDoubts: doubts,
      });
    }
  }

  return items;
}

function validateAndParseClause(
  item: FieldItem,
  raw: string,
  selectedOption: ConflictOption | undefined,
  multiSelected: readonly string[],
): { ok: true; value: boolean | number | string | string[] } | { ok: false; error: string } {
  if (selectedOption) {
    return { ok: true, value: selectedOption.rawValue };
  }
  if (item.inputType === "multi") {
    return { ok: true, value: [...multiSelected] };
  }
  const trimmed = raw.trim();
  if (item.inputType === "boolean") {
    if (trimmed === "true") return { ok: true, value: true };
    if (trimmed === "false") return { ok: true, value: false };
    return { ok: false, error: "Choose true or false" };
  }
  if (item.inputType === "positive") {
    const parsed = Number(trimmed);
    if (!POSITIVE_DECIMAL_RE.test(trimmed) || !Number.isFinite(parsed) || parsed <= 0) {
      return { ok: false, error: "Enter a positive number" };
    }
    return { ok: true, value: parsed };
  }
  if (item.inputType === "int") {
    if (!/^\d+$/.test(trimmed)) {
      return { ok: false, error: "Enter a whole number that is 0 or more" };
    }
    return { ok: true, value: Number(trimmed) };
  }
  return { ok: true, value: trimmed };
}

function validateDeal(item: FieldItem, raw: string): string | null {
  const trimmed = raw.trim();
  if (item.inputType === "money") {
    if (trimmed.startsWith("-") || !DEAL_MONEY_RE.test(trimmed)) {
      return `${item.label} must be one amount above zero`;
    }
    const numeric = Number(trimmed.replace(/^[A-Z]{3}\s*|^[$€£¥]\s*|,/gi, "").replace(/\s*(k|m|b|thousand|million|billion)$/i, ""));
    if (!Number.isFinite(numeric) || numeric <= 0) {
      return `${item.label} must be one amount above zero`;
    }
  }
  if (item.inputType === "shares") {
    if (trimmed.startsWith("-") || !DEAL_SHARES_RE.test(trimmed)) {
      return `${item.label} must be a whole number of shares above zero`;
    }
    const numeric = Number(trimmed.replace(/,/g, "").replace(/\s*(k|m|b|thousand|million|billion)$/i, ""));
    if (!Number.isFinite(numeric) || numeric <= 0) {
      return `${item.label} must be a whole number of shares above zero`;
    }
  }
  return null;
}

function OcrPanel({
  doubt,
  broken,
  onBreak,
}: {
  doubt: OcrDoubt;
  broken: boolean;
  onBreak: () => void;
}) {
  return (
    <div>
      <p>
        First reading: {doubt.first}
        {doubt.second !== null ? ` · Second reading: ${doubt.second}` : ""}
      </p>
      {doubt.reason && <p>{doubt.reason}</p>}
      {doubt.candidates.length > 0 && <p>Candidates: {doubt.candidates.join(", ")}</p>}
      {doubt.image_url && !broken ? (
        <Image
          src={doubt.image_url}
          alt={`Scanned page ${doubt.page} for ${words(doubt.attribute)}`}
          width={600}
          height={800}
          unoptimized
          onError={onBreak}
        />
      ) : (
        <p>Page image is not available.</p>
      )}
    </div>
  );
}

export function ConfirmForm({
  runId,
  result,
  deal,
  ocrDoubts,
  columnMapping,
  onConfirmMapping,
  onSaved,
  onSaveFailed,
  onSkip,
}: ConfirmFormProps) {
  const [selected, setSelected] = useState<Record<string, string>>({});
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [currency, setCurrency] = useState<Record<string, string>>({});
  const [multi, setMulti] = useState<Record<string, string[]>>({});
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const [brokenImages, setBrokenImages] = useState<Record<string, boolean>>({});

  const items = buildItems(result, deal, ocrDoubts);
  if (items.length === 0 && !deal?.conflict && !columnMapping) {
    // the last answers can be stored although the reply to the save was lost
    return formError ? <p role="alert">{formError}</p> : null;
  }

  const gaps = items.map((item) => item.gapText);

  function setTypedValue(key: string, value: string) {
    setTyped((prev) => ({ ...prev, [key]: value }));
    if (value !== "") {
      setSelected((prev) => ({ ...prev, [key]: "" }));
    }
  }

  function setRadioValue(key: string, optionId: string) {
    setSelected((prev) => ({ ...prev, [key]: optionId }));
    setTyped((prev) => ({ ...prev, [key]: "" }));
    setMulti((prev) => ({ ...prev, [key]: [] }));
  }

  function clearChoice(key: string) {
    setSelected((prev) => ({ ...prev, [key]: "" }));
    setTyped((prev) => ({ ...prev, [key]: "" }));
    setMulti((prev) => ({ ...prev, [key]: [] }));
  }

  function toggleMulti(key: string, option: string) {
    setSelected((prev) => ({ ...prev, [key]: "" }));
    setMulti((prev) => {
      const current = prev[key] ?? [];
      const next = current.includes(option)
        ? current.filter((item) => item !== option)
        : [...current, option];
      return { ...prev, [key]: next };
    });
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;

    const nextErrors: Record<string, string> = {};
    const clauses: Schemas["ClauseChoiceInput"][] = [];
    const dealTerms: Schemas["DealChoiceInput"][] = [];

    for (const item of items) {
      const chosenId = selected[item.key] ?? "";
      const chosenOption = item.conflictOptions?.find((opt) => opt.id === chosenId);
      const raw = typed[item.key] ?? "";
      const chosenMulti = multi[item.key] ?? [];

      const isAbsent = chosenId === ABSENT;
      const hasInput =
        isAbsent || Boolean(chosenOption) || raw.trim() !== "" || (item.inputType === "multi" && chosenMulti.length > 0);
      if (!hasInput) continue;

      if (item.kind === "clause" && item.clauseId && item.attribute) {
        const parsed = isAbsent
          ? { ok: true as const, value: null }
          : validateAndParseClause(item, raw, chosenOption, chosenMulti);
        if (!parsed.ok) {
          nextErrors[item.key] = parsed.error;
        } else {
          clauses.push({
            clause_id: item.clauseId,
            attribute: item.attribute,
            value: parsed.value,
          });
        }
      } else if (item.kind === "deal" && item.dealName) {
        const value = chosenOption ? String(chosenOption.rawValue) : raw.trim();
        if (!chosenOption) {
          const problem = validateDeal(item, value);
          if (problem) {
            nextErrors[item.key] = problem;
            continue;
          }
        }
        const curr = chosenOption?.currency ?? (currency[item.key]?.trim().toUpperCase() || null);
        dealTerms.push({ name: item.dealName, value, currency: curr });
      }
    }

    if (Object.keys(nextErrors).length > 0) {
      setFieldErrors(nextErrors);
      setFormError("");
      return;
    }

    if (clauses.length === 0 && dealTerms.length === 0) {
      setFieldErrors({});
      setFormError("");
      onSkip(gaps);
      return;
    }

    setSaving(true);
    setFieldErrors({});
    setFormError("");
    try {
      const response = await fetch(`/api/runs/${runId}/confirm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clauses, deal_terms: dealTerms }),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok || body === null) {
        if (response.status === 422 && body?.field_errors && typeof body.field_errors === "object") {
          setFieldErrors(body.field_errors as Record<string, string>);
          setFormError(typeof body.detail === "string" ? body.detail : "Some values could not be saved");
        } else {
          setFormError(
            typeof body?.detail === "string" ? body.detail : "The answers could not be saved",
          );
          await onSaveFailed?.();
        }
        return;
      }
      onSaved(body as ConfirmResponse);
    } catch {
      setFormError("The server could not be reached. Your answers were kept.");
      await onSaveFailed?.();
    } finally {
      setSaving(false);
    }
  }

  return (
    <form aria-label="Missing and doubtful values" onSubmit={handleSubmit} noValidate>
      <h2>Confirm missing and doubtful values</h2>
      {formError && <p role="alert">{formError}</p>}
      {deal?.conflict && (
        <div role="alert">
          <strong>Valuation mismatch:</strong>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
              gap: "0.75rem",
            }}
          >
            <p>
              Pre-money ({deal.conflict.pre_money}) + invested ({deal.conflict.invested}) ={" "}
              {deal.conflict.computed_post_money}
            </p>
            <p>Stated post-money: {deal.conflict.stated_post_money}</p>
          </div>
          <ul>
            {(["pre_money", "invested", "post_money"] as const).map((name) => {
              const stated = deal.terms[name]?.stated;
              return (
                stated && (
                  <li key={name}>
                    {DEAL_LABELS[name]}: {moneyText(stated)},{" "}
                    {stated.evidence
                      ? cite(stated.evidence.quote, stated.evidence.span)
                      : "supplied by you"}
                  </li>
                )
              );
            })}
          </ul>
        </div>
      )}

      {items.map((item) => {
        const error = fieldErrors[item.key];
        const errorId = `${item.key}-error`;
        const hintId = `${item.key}-hint`;
        const describedBy = error ? `${errorId} ${hintId}` : hintId;
        const hasChoices =
          Boolean(item.conflictOptions) || item.inputType === "multi" || item.mayBeAbsent;

        return (
          <fieldset key={item.key} aria-describedby={hasChoices ? describedBy : undefined}>
            <legend>{item.label}</legend>
            {item.ocrDoubts.map((doubt, index) => {
              const imageKey = `${item.key}:${index}`;
              return (
                <OcrPanel
                  key={imageKey}
                  doubt={doubt}
                  broken={Boolean(brokenImages[imageKey])}
                  onBreak={() => setBrokenImages((prev) => ({ ...prev, [imageKey]: true }))}
                />
              );
            })}
            {item.stated && (
              <p>
                {item.stated.byUser ? "You entered" : "Document states"}{" "}
                <strong>{item.stated.valueLabel}</strong>
                {item.stated.quote && `: ${cite(item.stated.quote, item.stated.span)}`}
              </p>
            )}
            {item.reason && <p>Reason: {item.reason}</p>}

            {item.conflictOptions && (
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
                  gap: "0.75rem",
                }}
              >
                {item.conflictOptions.map((option) => (
                  <label key={option.id}>
                    <input
                      type="radio"
                      name={item.key}
                      value={option.id}
                      checked={(selected[item.key] ?? "") === option.id}
                      onChange={() => setRadioValue(item.key, option.id)}
                    />{" "}
                    <span>
                      <strong>{option.valueLabel}</strong>
                      {option.quote && `: ${cite(option.quote, option.span)}`}
                    </span>
                  </label>
                ))}
              </div>
            )}

            {item.inputType === "boolean" && !item.conflictOptions && (
              <select
                aria-label={item.label}
                aria-invalid={Boolean(error)}
                aria-describedby={describedBy}
                value={typed[item.key] ?? ""}
                onChange={(event) => setTypedValue(item.key, event.target.value)}
              >
                <option value="">Skip</option>
                <option value="true">Yes (true)</option>
                <option value="false">No (false)</option>
              </select>
            )}

            {item.inputType === "enum" && !item.conflictOptions && (
              <select
                aria-label={item.label}
                aria-invalid={Boolean(error)}
                aria-describedby={describedBy}
                value={typed[item.key] ?? ""}
                onChange={(event) => setTypedValue(item.key, event.target.value)}
              >
                <option value="">Skip</option>
                {(item.options ?? []).map((opt) => (
                  <option key={opt} value={opt}>
                    {words(opt)}
                  </option>
                ))}
              </select>
            )}

            {item.inputType === "multi" && (
              <div>
                {(item.options ?? []).map((opt) => (
                  <label key={opt}>
                    <input
                      type="checkbox"
                      checked={(multi[item.key] ?? []).includes(opt)}
                      onChange={() => toggleMulti(item.key, opt)}
                    />{" "}
                    {words(opt)}
                  </label>
                ))}
              </div>
            )}

            {item.inputType !== "boolean" &&
              item.inputType !== "enum" &&
              item.inputType !== "multi" && (
                <div>
                  <label htmlFor={item.key}>
                    {item.conflictOptions ? `Or enter another value for ${item.label}` : item.label}
                  </label>{" "}
                  <input
                    id={item.key}
                    type="text"
                    aria-invalid={Boolean(error)}
                    aria-describedby={describedBy}
                    value={typed[item.key] ?? ""}
                    onChange={(event) => setTypedValue(item.key, event.target.value)}
                  />
                  {item.inputType === "money" && (
                    <>
                      {" "}
                      <label htmlFor={`${item.key}-currency`}>Currency</label>{" "}
                      <input
                        id={`${item.key}-currency`}
                        type="text"
                        placeholder="USD"
                        maxLength={3}
                        value={currency[item.key] ?? ""}
                        onChange={(event) =>
                          setCurrency((prev) => ({ ...prev, [item.key]: event.target.value }))
                        }
                      />
                    </>
                  )}
                </div>
              )}

            {item.mayBeAbsent && (
              <label>
                <input
                  type="radio"
                  name={item.key}
                  value={ABSENT}
                  checked={selected[item.key] === ABSENT}
                  onChange={() => setRadioValue(item.key, ABSENT)}
                />{" "}
                Not stated in the document
              </label>
            )}
            {(selected[item.key] ?? "") !== "" && (
              <button type="button" onClick={() => clearChoice(item.key)}>
                Clear choice (skip)
              </button>
            )}

            <p id={hintId}>{item.skipHint}</p>
            {error && (
              <p id={errorId} role="alert">
                {error}
              </p>
            )}
          </fieldset>
        );
      })}

      {columnMapping && (
        <fieldset>
          <legend>Suggested column mapping ({words(columnMapping.kind)})</legend>
          <ul>
            {Object.entries(columnMapping.suggestedMapping).map(([source, target]) => (
              <li key={source}>
                {source} → {target}
              </li>
            ))}
          </ul>
          <button
            type="button"
            onClick={() => onConfirmMapping?.(columnMapping.suggestedMapping)}
          >
            Confirm column mapping
          </button>
        </fieldset>
      )}

      <div>
        <button type="submit" aria-disabled={saving}>
          Save answers
        </button>{" "}
        <button type="button" onClick={() => onSkip(gaps)}>
          Skip all
        </button>
      </div>
      <p role="status">{saving ? "Saving answers…" : ""}</p>
    </form>
  );
}
