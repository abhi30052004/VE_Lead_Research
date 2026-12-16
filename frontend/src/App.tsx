import React, { lazy, Suspense } from "react";
import { Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { Layout } from "./components/Layout";
import { AuthFlipCard } from "./components/AuthFlipCard";
import { PageLoader } from "./components/PageLoader";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { DashboardPage } from "./pages/DashboardPage";

const LeadsPage = lazy(() => import("./pages/LeadsPage").then(({ LeadsPage }) => ({ default: LeadsPage })));
const CompanyIntelligencePage = lazy(() =>
  import("./pages/CompanyIntelligencePage").then(({ CompanyIntelligencePage }) => ({ default: CompanyIntelligencePage }))
);
const ReportsPage = lazy(() => import("./pages/ReportsPage").then(({ ReportsPage }) => ({ default: ReportsPage })));
const EvidenceExplorerPage = lazy(() =>
  import("./pages/EvidenceExplorerPage").then(({ EvidenceExplorerPage }) => ({ default: EvidenceExplorerPage }))
);
const VerifyEmailPage = lazy(() =>
  import("./pages/VerifyEmailPage").then(({ VerifyEmailPage }) => ({ default: VerifyEmailPage }))
);
const ForgotPasswordPage = lazy(() =>
  import("./pages/ForgotPasswordPage").then(({ ForgotPasswordPage }) => ({ default: ForgotPasswordPage }))
);
const ResetPasswordPage = lazy(() =>
  import("./pages/ResetPasswordPage").then(({ ResetPasswordPage }) => ({ default: ResetPasswordPage }))
);
const ProfilePage = lazy(() => import("./pages/ProfilePage").then(({ ProfilePage }) => ({ default: ProfilePage })));
const AdminUsersPage = lazy(() =>
  import("./pages/AdminUsersPage").then(({ AdminUsersPage }) => ({ default: AdminUsersPage }))
);

const AuthFlipRoute: React.FC<{ initialMode: "login" | "register" }> = ({ initialMode }) => {
  const { status } = useAuth();
  const navigate = useNavigate();

  if (status === "loading" && initialMode === "login") {
    return <div className="min-h-screen bg-slate-50" aria-busy="true" />;
  }

  if (status === "authenticated") {
    return <Navigate to="/" replace />;
  }

  return <AuthFlipCard initialMode={initialMode} onAuthenticated={() => navigate("/", { replace: true })} />;
};

const PublicAuthRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { status } = useAuth();
  if (status === "authenticated") {
    return <Navigate to="/" replace />;
  }
  return <Suspense fallback={<PageLoader label="Loading..." />}>{children}</Suspense>;
};

export const App: React.FC = () => {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/login" element={<AuthFlipRoute initialMode="login" />} />
        <Route path="/register" element={<AuthFlipRoute initialMode="register" />} />
        <Route
          path="/verify-email"
          element={
            <Suspense fallback={<PageLoader label="Loading..." />}>
              <VerifyEmailPage />
            </Suspense>
          }
        />
        <Route
          path="/forgot-password"
          element={
            <PublicAuthRoute>
              <ForgotPasswordPage />
            </PublicAuthRoute>
          }
        />
        <Route
          path="/reset-password"
          element={
            <Suspense fallback={<PageLoader label="Loading..." />}>
              <ResetPasswordPage />
            </Suspense>
          }
        />
        <Route element={<ProtectedRoute />}>
          <Route element={<Layout />}>
            <Route path="/" element={<DashboardPage />} />
            <Route path="/leads" element={<LeadsPage />} />
            <Route path="/companies/:companyId" element={<CompanyIntelligencePage />} />
            <Route path="/progress" element={<LeadsPage />} />
            <Route path="/progress/:jobId" element={<LeadsPage />} />
            <Route path="/evidence" element={<EvidenceExplorerPage />} />
            <Route path="/evidence/:jobId" element={<EvidenceExplorerPage />} />
            <Route path="/reports" element={<ReportsPage />} />
            <Route path="/profile" element={<ProfilePage />} />
            <Route path="/admin/users" element={<AdminUsersPage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Route>
      </Routes>
    </AuthProvider>
  );
};

export default App;
