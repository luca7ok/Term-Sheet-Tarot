import type { components } from "../upload/api-types";
import { formatAmount, sharePercent } from "./payout-format";

type PayoutResult = components["schemas"]["PayoutResult"];

const PALETTE = ["#1f4e79", "#c76f2a", "#3d7a5a", "#6f4e99", "#9b3b48", "#5f6b7a"];

function segments(values: Record<string, string>, total: string, holders: string[]) {
  let cursor = 0;
  return holders.map((holder, index) => {
    const raw = values[holder] ?? "0";
    const width = sharePercent(raw, total);
    const segment = {
      holder,
      raw,
      x: cursor,
      width,
      color: PALETTE[index % PALETTE.length],
    };
    cursor += width;
    return segment;
  });
}

export function PayoutChart({
  result,
  currency,
}: {
  result: PayoutResult;
  currency: string | null;
}) {
  const holders = Object.keys(result.payouts);
  const rows = [
    { label: "This clause", y: 20, parts: segments(result.payouts, result.exit_value, holders) },
    {
      label: "Benchmark (1x non-participating)",
      y: 78,
      parts: segments(result.benchmark_payouts, result.exit_value, holders),
    },
  ];
  const exitText = formatAmount(result.exit_value, currency);

  return (
    <figure>
      <svg
        role="img"
        aria-label={`Payout comparison at ${exitText}`}
        viewBox="0 0 600 124"
        width="600"
        height="124"
      >
        <title>{`Payout comparison at ${exitText}`}</title>
        {rows.map((row) => (
          <g key={row.label}>
            <text x="0" y={row.y - 6} fontSize="13" fill="#222">
              {row.label}
            </text>
            <rect x="0" y={row.y} width="600" height="28" fill="#eceef1" />
            {row.parts.map((part) => (
              <rect
                key={part.holder}
                x={part.x * 6}
                y={row.y}
                width={part.width * 6}
                height="28"
                fill={part.color}
              >
                <title>{`${part.holder}: ${formatAmount(part.raw, currency)}`}</title>
              </rect>
            ))}
          </g>
        ))}
      </svg>
      <figcaption>
        Bars represent 100% of {exitText}.{" "}
        {holders.map((holder, index) => (
          <span key={holder}>
            <span
              aria-hidden="true"
              style={{
                display: "inline-block",
                width: "0.75em",
                height: "0.75em",
                backgroundColor: PALETTE[index % PALETTE.length],
                marginRight: "0.25em",
                marginLeft: index === 0 ? "0.25em" : "0.75em",
              }}
            />
            {holder}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}
