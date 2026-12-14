import React, { lazy } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { DashboardPage } from "./pages/DashboardPage";
const LeadsPage = lazy(() => import("./pages/LeadsPage").then(({ LeadsPage }) => ({ default: LeadsPage })));
const CompanyIntelligencePage = lazy(() => import("./pages/CompanyIntelligencePage").then(({ CompanyIntelligencePage }) => ({ default: CompanyIntelligencePage })));
const ResearchProgressPage = lazy(() => import("./pages/ResearchProgressPage").then(({ ResearchProgressPage }) => ({ default: ResearchProgressPage })));
const ReviewQueuePage = lazy(() => import("./pages/ReviewQueuePage").then(({ ReviewQueuePage }) => ({ default: ReviewQueuePage })));
const ReportsPage = lazy(() => import("./pages/ReportsPage").then(({ ReportsPage }) => ({ default: ReportsPage })));
const ProvidersAdminPage = lazy(() => import("./pages/ProvidersAdminPage").then(({ ProvidersAdminPage }) => ({ default: ProvidersAdminPage })));
const EvidenceExplorerPage = lazy(() => import("./pages/EvidenceExplorerPage").then(({ EvidenceExplorerPage }) => ({ default: EvidenceExplorerPage })));
const ConflictResolutionPage = lazy(() => import("./pages/ConflictResolutionPage").then(({ ConflictResolutionPage }) => ({ default: ConflictResolutionPage })));
const SalesOpportunitiesPage = lazy(() => import("./pages/SalesOpportunitiesPage").then(({ SalesOpportunitiesPage }) => ({ default: SalesOpportunitiesPage })));
const SettingsPage = lazy(() => import("./pages/SettingsPage").then(({ SettingsPage }) => ({ default: SettingsPage })));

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
        <Route path="/evidence" element={<EvidenceExplorerPage />} />
        <Route path="/evidence/:jobId" element={<EvidenceExplorerPage />} />
        <Route path="/conflicts" element={<ConflictResolutionPage />} />
        <Route path="/conflicts/:jobId" element={<ConflictResolutionPage />} />
        <Route path="/opportunities" element={<SalesOpportunitiesPage />} />
        <Route path="/opportunities/:companyId" element={<SalesOpportunitiesPage />} />
        <Route path="/reports" element={<ReportsPage />} />
        <Route path="/providers" element={<ProvidersAdminPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
};

export default App;
