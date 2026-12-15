import React, { lazy } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { DashboardPage } from "./pages/DashboardPage";
const LeadsPage = lazy(() => import("./pages/LeadsPage").then(({ LeadsPage }) => ({ default: LeadsPage })));
const CompanyIntelligencePage = lazy(() => import("./pages/CompanyIntelligencePage").then(({ CompanyIntelligencePage }) => ({ default: CompanyIntelligencePage })));
const ReportsPage = lazy(() => import("./pages/ReportsPage").then(({ ReportsPage }) => ({ default: ReportsPage })));
const EvidenceExplorerPage = lazy(() => import("./pages/EvidenceExplorerPage").then(({ EvidenceExplorerPage }) => ({ default: EvidenceExplorerPage })));

export const App: React.FC = () => {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/leads" element={<LeadsPage />} />
        <Route path="/companies/:companyId" element={<CompanyIntelligencePage />} />
        <Route path="/progress" element={<LeadsPage />} />
        <Route path="/progress/:jobId" element={<LeadsPage />} />
        <Route path="/evidence" element={<EvidenceExplorerPage />} />
        <Route path="/evidence/:jobId" element={<EvidenceExplorerPage />} />
        <Route path="/reports" element={<ReportsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
};

export default App;
