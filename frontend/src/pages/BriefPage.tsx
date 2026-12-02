import { useBrief } from "../api/hooks";
import HintPanel from "../components/HintPanel";
import { useReady } from "./useReady";

export default function BriefPage() {
  const ready = useReady();
  const brief = useBrief(ready);

  if (!brief.data) {
    return (
      <article>
        <h2>Incident brief</h2>
        {brief.isError ? (
          <p role="alert">The incident brief could not be loaded. Reload the page to try again.</p>
        ) : (
          <p role="status">Loading the incident brief…</p>
        )}
      </article>
    );
  }
  const b = brief.data;

  return (
    <article>
      <h2>{b.title}</h2>
      <p>{b.summary}</p>
      <section aria-labelledby="dash-fig">
        <h3 id="dash-fig">Dashboard figure</h3>
        <p className="figure">{b.dashboard_figure_display}</p>
        <p className="muted">
          {b.dashboard_figure_minor_units.toLocaleString("en-US")} cents (USD minor units)
        </p>
      </section>
      <section aria-labelledby="dispute">
        <h3 id="dispute">Finance dispute</h3>
        <p>{b.finance_dispute}</p>
      </section>
      <section aria-labelledby="rules">
        <h3 id="rules">Business rules</h3>
        <ul>
          {b.business_rules.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      </section>
      <section aria-labelledby="currency">
        <h3 id="currency">Currency</h3>
        <p>{b.currency_note}</p>
      </section>
      <HintPanel phase="investigation" stage="brief" ready={ready} />
    </article>
  );
}
