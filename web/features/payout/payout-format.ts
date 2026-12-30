/** Exact decimal text formatter: never parses into float or converts currencies. */
export function formatAmount(raw: string, currency: string | null): string {
  const negative = raw.startsWith("-");
  const unsigned = negative ? raw.slice(1) : raw;
  const [wholePart = "0", fracPart = ""] = unsigned.split(".");
  const grouped = wholePart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const trimmedFrac = fracPart.replace(/0+$/, "");
  const numeric = trimmedFrac ? `${grouped}.${trimmedFrac}` : grouped;
  const isZero = /^0+$/.test(wholePart) && trimmedFrac === "";
  const sign = negative && !isZero ? "-" : "";
  if (currency === "USD") return `${sign}$${numeric}`;
  if (currency) return `${sign}${currency} ${numeric}`;
  return `${sign}${numeric}`;
}

/** Percent ratio purely for SVG bar geometry, never used for payout arithmetic. */
export function sharePercent(part: string, total: string): number {
  const denom = Number(total);
  if (!Number.isFinite(denom) || denom <= 0) return 0;
  const num = Number(part);
  if (!Number.isFinite(num) || num <= 0) return 0;
  return Math.max(0, Math.min(100, (num / denom) * 100));
}
