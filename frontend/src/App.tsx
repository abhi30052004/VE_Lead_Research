import React from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { DashboardPage } from "./pages/DashboardPage";
import { LeadsPage } from "./pages/LeadsPage";
import { CompanyIntelligencePage } from "./pages/CompanyIntelligencePage";
import { ResearchProgressPage } from "./pages/ResearchProgressPage";
import { ReviewQueuePage } from "./pages/ReviewQueuePage";
import { ReportsPage } from "./pages/ReportsPage";
import { ProvidersAdminPage } from "./pages/ProvidersAdminPage";

export const App: React.FC = () => {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/leads" element={<LeadsPage />} />
        <Route path="/companies/:companyId" element={<CompanyIntelligencePage />} />
        <Route path="/progress" element={<ResearchProgressPage />} />
        <Route path="/progress/:jobId" element={<ResearchProgressPage />} />
        <Route path="/review-queue" element={<ReviewQueuePage />} />
        <Route path="/reports" element={<ReportsPage />} />
        <Route path="/providers" element={<ProvidersAdminPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
};

export default App;
