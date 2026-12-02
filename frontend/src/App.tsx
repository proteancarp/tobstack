import { Navigate, Route, Routes } from "react-router-dom";
import Layout from "./Layout";
import BriefPage from "./pages/BriefPage";
import ChallengePage from "./pages/ChallengePage";
import HypothesisePage from "./pages/HypothesisePage";
import InvestigatePage from "./pages/InvestigatePage";
import SchemaPage from "./pages/SchemaPage";
import ReportPage from "./pages/ReportPage";
import TransferPage from "./pages/TransferPage";
import SummaryPage from "./pages/SummaryPage";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Navigate to="/brief" replace />} />
        <Route path="brief" element={<BriefPage />} />
        <Route path="schema" element={<SchemaPage />} />
        <Route path="hypothesise" element={<HypothesisePage />} />
        <Route path="investigate" element={<InvestigatePage />} />
        <Route path="challenge" element={<ChallengePage />} />
        <Route path="report" element={<ReportPage />} />
        <Route path="transfer" element={<TransferPage />} />
        <Route path="summary" element={<SummaryPage />} />
        <Route path="*" element={<Navigate to="/brief" replace />} />
      </Route>
    </Routes>
  );
}
