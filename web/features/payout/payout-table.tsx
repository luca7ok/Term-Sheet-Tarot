import type { components } from "../upload/api-types";
import { formatAmount } from "./payout-format";

type PayoutResult = components["schemas"]["PayoutResult"];

export function PayoutTable({
  result,
  currency,
}: {
  result: PayoutResult;
  currency: string | null;
}) {
  const holders = Object.keys(result.payouts);
  const exitText = formatAmount(result.exit_value, currency);
  return (
    <table border={1}>
      <caption>{`Payout at ${exitText}`}</caption>
      <thead>
        <tr>
          <th scope="col">Holder</th>
          <th scope="col">This clause</th>
          <th scope="col">Benchmark</th>
          <th scope="col">Difference</th>
        </tr>
      </thead>
      <tbody>
        {holders.map((holder) => (
          <tr key={holder}>
            <th scope="row">{holder}</th>
            <td>{formatAmount(result.payouts[holder] ?? "0", currency)}</td>
            <td>{formatAmount(result.benchmark_payouts[holder] ?? "0", currency)}</td>
            <td>{formatAmount(result.difference[holder] ?? "0", currency)}</td>
          </tr>
        ))}
      </tbody>
      <tfoot>
        <tr>
          <th scope="row">Total</th>
          <td>{exitText}</td>
          <td>{exitText}</td>
          <td>{formatAmount("0", currency)}</td>
        </tr>
      </tfoot>
    </table>
  );
}
