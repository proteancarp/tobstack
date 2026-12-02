import { Link } from "react-router-dom";
import { useQueryHistory } from "../api/hooks";
import HintPanel from "../components/HintPanel";
import ReasoningWorkspace from "../components/ReasoningWorkspace";
import { useReady } from "./useReady";

export default function HypothesisePage() {
  const ready = useReady();
  const history = useQueryHistory(ready);
  return (
    <section>
      <h2>Hypothesise</h2>
      <p>
        State what you think is causing the discrepancy, why, and how confident you are. Test it
        with queries on the <Link to="/investigate">Investigate</Link> page, then link those
        queries as evidence and mark the hypothesis Supported or Falsified.
      </p>
      <ReasoningWorkspace ready={ready} records={history.data?.items ?? []} />
      <HintPanel phase="investigation" stage="hypothesise" ready={ready} />
    </section>
  );
}
