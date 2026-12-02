import type { QueryRecordDetail } from "../api/types";

const NEXT_STEP: Record<string, string> = {
  error: "Check the message, fix the query and run it again.",
  timeout: "The query ran longer than 5 seconds and was stopped, so no partial rows are shown. Add filters or aggregate earlier, then run it again.",
  rejected: "Rewrite it as a single read-only SELECT over the four case tables and run it again.",
};

function cell(v: unknown): string {
  return v === null || v === undefined ? "NULL" : String(v);
}

export function AuditPanel({ record }: { record: QueryRecordDetail }) {
  const a = record.audit;
  return (
    <section aria-label="Audit feedback" className="audit">
      <h4>Audit: {a.outcome.replace("_", " ")}</h4>
      {a.unsupported_reason && <p>Not audited: {a.unsupported_reason}.</p>}
      {a.findings.length > 0 && (
        <ul>
          {a.findings.map((f, i) => (
            <li key={i}>
              <strong>{f.rule_id}</strong>: {f.reason} <code>{f.matched_part}</code>
            </li>
          ))}
        </ul>
      )}
      {a.inconclusive_rules.length > 0 && (
        <p>Inconclusive rules (could not be decided): {a.inconclusive_rules.join(", ")}.</p>
      )}
      {a.notice && <p className="notice">{a.notice}</p>}
    </section>
  );
}

export default function QueryRecordView({ record }: { record: QueryRecordDetail }) {
  const o = record.outcome;
  return (
    <section aria-label="Query result" className="result">
      <p className="muted">
        Outcome: {o.replace("_", " ")} · {record.duration_ms} ms
      </p>
      {o === "success" && record.columns && record.rows && (
        <>
          <div className="table-scroll" role="region" tabIndex={0} aria-label="Query result table">
          <table>
            <caption className="sr-only">Query result rows</caption>
            <thead>
              <tr>{record.columns.map((c, i) => <th key={i} scope="col">{c}</th>)}</tr>
            </thead>
            <tbody>
              {record.rows.map((r, i) => (
                <tr key={i}>{r.map((v, j) => <td key={j}>{cell(v)}</td>)}</tr>
              ))}
            </tbody>
          </table>
          </div>
          <p>
            {record.truncated
              ? (record.truncation_message ?? "Showing first 500 rows. Total row count unknown.")
              : `${record.row_count ?? record.rows.length} row(s).`}
          </p>
        </>
      )}
      {o === "error" && (
        <p role="alert" className="notice error">
          The database reported an error: {record.error_message} {NEXT_STEP.error}
        </p>
      )}
      {o === "timeout" && (
        <p role="alert" className="notice error">Timed out. {NEXT_STEP.timeout}</p>
      )}
      {o === "rejected" && (
        <p role="alert" className="notice error">
          Rejected before running
          {record.rejection_category ? ` (category: ${record.rejection_category})` : ""}.{" "}
          {record.error_message} {NEXT_STEP.rejected}
        </p>
      )}
      {o === "rate_limited" && (
        <p role="alert" className="notice error">
          Too many queries in the last minute (limit 30). The query was not run. Try again in{" "}
          {record.retry_after_s ?? 1} second(s).
        </p>
      )}
      <AuditPanel record={record} />
    </section>
  );
}
