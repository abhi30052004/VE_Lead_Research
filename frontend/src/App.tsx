import React, { lazy, Suspense, useCallback, useState } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { Layout } from "./components/Layout";
import { AuthFlipCard } from "./components/AuthFlipCard";
import { BrandLoader, DashboardLoader, SIGN_IN_LOADER_MS } from "./components/BrandLoader";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { DashboardPage } from "./pages/DashboardPage";

const LeadsPage = lazy(() => import("./pages/LeadsPage").then(({ LeadsPage }) => ({ default: LeadsPage })));
const LeadHistoryPage = lazy(() =>
  import("./pages/LeadHistoryPage").then(({ LeadHistoryPage }) => ({ default: LeadHistoryPage }))
);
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

const AuthFlipRoute: React.FC<{ initialMode: "login" | "register"; onSignedIn: () => void }> = ({
  initialMode,
  onSignedIn,
}) => {
  const { status } = useAuth();
  const navigate = useNavigate();

  if (status === "authenticated") {
    return <Navigate to="/" replace />;
  }

  return (
    <>
      <AuthFlipCard
        initialMode={initialMode}
        onAuthenticated={() => {
          onSignedIn();
          navigate("/", { replace: true });
        }}
      />
      {status === "loading" && initialMode === "login" && <BrandLoader label="Checking your session…" />}
    </>
  );
};

const PublicAuthRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { status } = useAuth();
  if (status === "authenticated") {
    return <Navigate to="/" replace />;
  }
  return <Suspense fallback={null}>{children}</Suspense>;
};

export const App: React.FC = () => {
  const { pathname } = useLocation();
  // Minimum time the dashboard loader stays up; null hides it. Opening the dashboard directly has no minimum.
  const [loaderMinMs, setLoaderMinMs] = useState<number | null>(() => (pathname === "/" ? 0 : null));
  const showLoader = useCallback(() => setLoaderMinMs(SIGN_IN_LOADER_MS), []);
  const hideLoader = useCallback(() => setLoaderMinMs(null), []);

  return (
    <AuthProvider>
      <div className="contents" inert={loaderMinMs !== null}>
        <Routes>
          <Route path="/login" element={<AuthFlipRoute initialMode="login" onSignedIn={showLoader} />} />
          <Route path="/register" element={<AuthFlipRoute initialMode="register" onSignedIn={showLoader} />} />
          <Route
            path="/verify-email"
            element={
              <Suspense fallback={null}>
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
              <Suspense fallback={null}>
                <ResetPasswordPage />
              </Suspense>
            }
          />
          <Route element={<ProtectedRoute />}>
            <Route element={<Layout />}>
              <Route path="/" element={<DashboardPage />} />
              <Route path="/leads" element={<LeadsPage />} />
              <Route path="/history" element={<LeadHistoryPage />} />
              <Route path="/in-progress" element={<Navigate to="/history" replace />} />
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
      </div>
      {loaderMinMs !== null && <DashboardLoader key={loaderMinMs} minVisibleMs={loaderMinMs} onDone={hideLoader} />}
    </AuthProvider>
  );
};

export default App;
