import type { components } from "./api-types";

export type ClauseReading = components["schemas"]["ClauseReading"];
export type UploadResult = components["schemas"]["UploadResult"];
type Span = components["schemas"]["Span"];

const STATUS_WORDS: Record<ClauseReading["status"], string> = {
  ok: "ok",
  missing_evidence: "Not found / Needs review",
  conflict_detected: "Conflict",
  needs_review: "Needs manual review",
};

const words = (name: string) => name.replaceAll("_", " ");
const cite = (quote: string, span: Span) => `“${quote}” [${span.start}–${span.end}]`;

function quoteAt(reading: ClauseReading, span: Span) {
  const found = reading.conflict_quotes.find(
    ([at]) => at.start === span.start && at.end === span.end,
  );
  return cite(found?.[1] ?? "", span);
}

function doubt({ clause }: ClauseReading, name: string) {
  // no list on a clause that needs review: the run did not record which, so any can be wrong
  const unlisted = clause.to_review == null && clause.status === "needs_review";
  return unlisted || clause.to_review?.includes(name) ? " (in doubt)" : "";
}

function origin({ clause }: ClauseReading, name: string) {
  if (clause.user_supplied?.includes(name)) return " (supplied by you)";
  if (clause.user_confirmed?.includes(name)) return " (confirmed by you)";
  if (clause.user_left_out?.includes(name)) return " (left out by you)";
  return "";
}

function Terms({ reading }: { reading: ClauseReading }) {
  const conflicting = reading.clause.conflicts.map((conflict) => conflict.attribute);
  const terms = Object.entries(reading.clause.attributes).filter(
    ([name, value]) => !conflicting.includes(name) && (value !== null || doubt(reading, name)),
  );
  return (
    <>
      <ul>
        {terms.map(([name, value]) => (
          <li key={name}>
            {words(name)}: {String(value ?? "not stated")}
            {doubt(reading, name)}
            {origin(reading, name)}
          </li>
        ))}
      </ul>
      {reading.clause.conflicts.map((conflict) => (
        <div key={conflict.attribute}>
          {words(conflict.attribute)}:
          <ul>
            {conflict.pairs.map(([value, span]) => (
              <li key={span.start}>
                {String(value)}: {quoteAt(reading, span)}
              </li>
            ))}
          </ul>
          Which value governs?
        </div>
      ))}
    </>
  );
}

function Row({ reading }: { reading: ClauseReading }) {
  const { clause, sheet, paragraph } = reading;
  const rules = sheet?.rule_result;
  return (
    <tr>
      <th scope="row">
        {words(clause.clause_type)}, series {clause.series ?? "not stated"}
        {doubt(reading, "series")}
        {origin(reading, "series")}
      </th>
      <td>{STATUS_WORDS[reading.status]}</td>
      <td>
        <Terms reading={reading} />
      </td>
      <td>{rules ? `${rules.score} out of 100` : "No score"}</td>
      <td>
        {!rules
          ? "Not compared"
          : (rules.worse_than_benchmark ? "Worse than the benchmark" : "Not worse than the benchmark") +
            (rules.deviations.length ? `: ${rules.deviations.join("; ")}` : "")}
      </td>
      <td>
        <ul>
          {Object.entries(clause.evidence ?? {}).map(([name, { quote, span }]) => (
            <li key={name}>
              {words(name)}: {cite(quote, span)}
            </li>
          ))}
        </ul>
      </td>
      <td>
        {reading.notes.map((note) => (
          <p key={note}>{note}</p>
        ))}
        {paragraph && <p>{paragraph.claims.map((claim) => claim.text).join(" ")}</p>}
        {paragraph?.is_fallback && <p>[Auto-verified template fallback]</p>}
      </td>
    </tr>
  );
}

export function RiskTable({ result }: { result: UploadResult }) {
  if (result.status === "quarantined") {
    const { policy, score, threshold } = result.policy;
    return (
      <p role="alert">
        The upload was quarantined, so there is no risk table. The {words(policy)} screen scored it{" "}
        {score}, and {threshold} is the limit.
      </p>
    );
  }
  const conflicted = result.readings.filter((reading) => reading.clause.conflicts.length > 0);
  return (
    <>
      {conflicted.length > 0 && (
        <div role="alert">
          <strong>Conflict: the document states different values.</strong>
          {conflicted.flatMap(({ clause, conflict_quotes }) =>
            conflict_quotes.map(([span, quote]) => (
              <p key={`${clause.clause_id}-${span.start}`}>{cite(quote, span)}</p>
            )),
          )}
        </div>
      )}
      <table border={1}>
        <caption>Risk table</caption>
        <thead>
          <tr>
            {["Clause", "Status", "Key terms", "Risk score", "Market benchmark", "Source", "Notes"].map(
              (heading) => (
                <th key={heading} scope="col">
                  {heading}
                </th>
              ),
            )}
          </tr>
        </thead>
        <tbody>
          {result.readings.map((reading) => (
            <Row key={reading.clause.clause_id} reading={reading} />
          ))}
        </tbody>
      </table>
    </>
  );
}
