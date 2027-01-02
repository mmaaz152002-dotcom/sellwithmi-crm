import React, { Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Routes, Route, Navigate, Link, useNavigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./index.css";
import { AuthProvider, useAuth } from "./lib/auth";
import { api } from "./lib/api";
import { registerPwa } from "./lib/pwa";
import Shell from "./components/Shell";
import NavGuard from "./components/NavGuard";
import { PageSkeleton } from "./components/PageLoading";

const Dashboard = lazy(() => import("./pages/Dashboard"));
const Settings = lazy(() => import("./pages/Settings"));
const Contacts = lazy(() => import("./pages/Contacts"));
const ContactProfile = lazy(() =>
  import("./pages/Contacts").then((m) => ({ default: m.ContactProfile })));
const CompanyProfile = lazy(() =>
  import("./pages/Contacts").then((m) => ({ default: m.CompanyProfile })));
const PipelinePage = lazy(() => import("./pages/Pipeline"));
const ProductsPage = lazy(() =>
  import("./pages/Pipeline").then((m) => ({ default: m.ProductsPage })));
const FinancePage = lazy(() => import("./pages/Finance"));
const EmailPage = lazy(() => import("./pages/Email"));
const InboxPage = lazy(() => import("./pages/Inbox"));
const AutomationsPage = lazy(() => import("./pages/Automations"));
const ProjectsPage = lazy(() => import("./pages/Projects"));
const CalendarPage = lazy(() => import("./pages/Calendar"));
const Chatbot = lazy(() => import("./components/Chatbot"));
const BookingPublicPage = lazy(() => import("./pages/BookingPublic"));
const BookingManagePage = lazy(() =>
  import("./pages/BookingPublic").then((m) => ({ default: m.BookingManagePage })));
const Login = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.Login })));
const Register = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.Register })));
const Forgot = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.Forgot })));
const Reset = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.Reset })));
const AcceptInvite = lazy(() =>
  import("./pages/AuthPages").then((m) => ({ default: m.AcceptInvite })));

function ChatPage() {
  const { businessId, me } = useAuth();
  const membership = me?.memberships?.find((m: any) => m.business_id === businessId);
  return <div className="h-[calc(100vh-140px)] min-h-[560px]">
    <Chatbot businessId={businessId === "all" ? null : businessId}
      businessName={membership?.business_name} /></div>;
}


class ErrorBoundary extends React.Component<
  { children: React.ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  render() {
    if (this.state.error) return (
      <main className="min-h-screen grid place-items-center p-4">
        <section className="card p-6 max-w-md text-center" role="alert">
          <h1 className="text-xl font-semibold">Something went wrong</h1>
          <p className="text-sm text-[#555] mt-2">
            The page crashed, but your data is safe on the server.</p>
          <button className="btn-primary mt-4"
            onClick={() => window.location.reload()}>Reload app</button>
        </section>
      </main>);
    return this.props.children;
  }
}

function NotFound() {
  return <section className="card p-8 text-center">
    <h1 className="text-[26px] font-semibold">404 — Page not found</h1>
    <p className="text-sm text-[#555] mt-2">
      This page does not exist or was moved.</p>
    <Link to="/" className="btn-primary inline-block mt-4">Back to dashboard</Link>
  </section>;
}

/* Reports was removed: Dashboard (with its Insights section) is the
 * single analytics home. Old links/bookmarks land on the anchor. */
function ReportsRedirect() {
  const navigate = useNavigate();
  React.useEffect(() => {
    navigate("/#insights", { replace: true,
      state: { notice: "Reports now lives in Dashboard Insights." } });
  }, [navigate]);
  return <PageSkeleton variant="dashboard" label="Opening Dashboard Insights" />;
}

/* Public (no-Shell) lazy routes get their own Suspense boundary.
 * Protected routes suspend inside the Shell (see Shell.tsx) so the
 * sidebar/header never unmount during navigation. */
function publicPage(element: React.ReactNode) {
  return <Suspense fallback={
    <main className="min-h-screen p-6 max-w-3xl mx-auto w-full">
      <PageSkeleton variant="settings" label="Loading" />
    </main>}>{element}</Suspense>;
}

function ForcePasswordChange() {
  const { setMe } = useAuth();
  const [current, setCurrent] = React.useState("");
  const [next, setNext] = React.useState("");
  const [err, setErr] = React.useState("");
  return <main className="min-h-screen grid place-items-center p-4">
    <form className="card p-6 max-w-md w-full space-y-3"
      onSubmit={(e) => { e.preventDefault();
        api.changePassword(current, next)
          .then(() => api.me()).then(setMe)
          .catch((x: any) => setErr(x.message)); }}>
      <h1 className="text-xl font-semibold">Set a new password</h1>
      <p className="text-sm text-[#555]">An admin set a temporary password
        for you. Choose your own password to continue.</p>
      {err && <p className="text-sm text-[#DC2626]">{err}</p>}
      <input className="input" type="password" required
        placeholder="Temporary password" value={current}
        onChange={(e) => setCurrent(e.target.value)} />
      <input className="input" type="password" required minLength={8}
        placeholder="New password (min 8 characters)" value={next}
        onChange={(e) => setNext(e.target.value)} />
      <button className="btn-primary w-full">Save new password</button>
    </form></main>;
}

function Protected() {
  const { me, loading } = useAuth();
  if (loading) return <main className="min-h-screen p-6 max-w-5xl mx-auto">
    <PageSkeleton variant="dashboard" label="Loading your workspace" /></main>;
  if (!me) return <Navigate to="/login" replace />;
  if (me.user.must_change_password) return <ForcePasswordChange />;
  return <Shell />;
}

/* staleTime: revisiting a page within 30s renders cached content
 * instantly (no loading flash); mutations still invalidate, and
 * explicit refetch/polling is unaffected. Previous content stays
 * visible during background refetches (pages key skeletons on
 * isLoading, which is false once data exists). */
const qc = new QueryClient({
  defaultOptions: { queries: {
    staleTime: 30_000, gcTime: 10 * 60_000, retry: 1,
    refetchOnWindowFocus: false,
  } },
});
registerPwa();
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <QueryClientProvider client={qc}>
        <BrowserRouter>
          <AuthProvider>
            <Routes>
                <Route path="/login" element={publicPage(<Login />)} />
                <Route path="/register" element={publicPage(<Register />)} />
                <Route path="/forgot-password" element={publicPage(<Forgot />)} />
                <Route path="/reset-password" element={publicPage(<Reset />)} />
                <Route path="/accept-invite" element={publicPage(<AcceptInvite />)} />
                <Route path="/book/:slug" element={publicPage(<BookingPublicPage />)} />
                <Route path="/book/manage/:token" element={publicPage(<BookingManagePage />)} />
                <Route element={<Protected />}>
                  {/* NavGuard: hidden-in-this-context nav routes get a
                      friendly select-business / no-permission state on
                      direct URL; record pages pass through untouched. */}
                  <Route path="/" element={<NavGuard><Dashboard /></NavGuard>} />
                  <Route path="/contacts" element={<NavGuard><Contacts /></NavGuard>} />
                  <Route path="/contacts/:businessId/:id" element={<ContactProfile />} />
                  <Route path="/companies/:businessId/:id" element={<CompanyProfile />} />
                  <Route path="/pipeline" element={<NavGuard><PipelinePage /></NavGuard>} />
                  <Route path="/email" element={<NavGuard><EmailPage /></NavGuard>} />
                  <Route path="/inbox" element={<NavGuard><InboxPage /></NavGuard>} />
                  <Route path="/calendar" element={<NavGuard><CalendarPage /></NavGuard>} />
                  <Route path="/projects" element={<NavGuard><ProjectsPage /></NavGuard>} />
                  <Route path="/automations" element={<NavGuard><AutomationsPage /></NavGuard>} />
                  <Route path="/finance" element={<NavGuard><FinancePage /></NavGuard>} />
                  <Route path="/products" element={<NavGuard><ProductsPage /></NavGuard>} />
                  <Route path="/reports" element={<ReportsRedirect />} />
                  <Route path="/chat" element={<NavGuard><ChatPage /></NavGuard>} />
                  <Route path="/settings" element={<NavGuard><Settings /></NavGuard>} />
                  <Route path="*" element={<NotFound />} />
                </Route>
            </Routes>
          </AuthProvider>
        </BrowserRouter>
      </QueryClientProvider>
    </ErrorBoundary>
  </React.StrictMode>);
