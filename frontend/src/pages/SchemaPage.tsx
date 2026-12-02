import { useSchema } from "../api/hooks";
import { useReady } from "./useReady";

export default function SchemaPage() {
  const ready = useReady();
  const schema = useSchema(ready);

  if (!schema.data) {
    return (
      <section>
        <h2>Case data schema</h2>
        {schema.isError ? (
          <p role="alert">The schema could not be loaded. Reload the page to try again.</p>
        ) : (
          <p role="status">Loading the schema…</p>
        )}
      </section>
    );
  }

  return (
    <section>
      <h2>Case data schema</h2>
      {schema.data.tables.map((t) => (
        <section key={t.name} aria-labelledby={`t-${t.name}`}>
          <h3 id={`t-${t.name}`}>{t.name}</h3>
          <p>{t.description}</p>
          <div className="table-scroll" role="region" tabIndex={0} aria-label={`Columns of ${t.name} table`}>
          <table>
            <caption className="sr-only">Columns of {t.name}</caption>
            <thead>
              <tr>
                <th scope="col">Column</th>
                <th scope="col">Type</th>
                <th scope="col">Nullable</th>
                <th scope="col">Key</th>
                <th scope="col">Description</th>
              </tr>
            </thead>
            <tbody>
              {t.columns.map((c) => (
                <tr key={c.name}>
                  <th scope="row">{c.name}</th>
                  <td>{c.data_type}</td>
                  <td>{c.nullable ? "Yes (may be NULL)" : "No"}</td>
                  <td>
                    {c.is_primary_key ? "Primary key" : c.references ? `References ${c.references}` : "—"}
                  </td>
                  <td>{c.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </section>
      ))}
    </section>
  );
}
