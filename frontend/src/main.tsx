import React, { Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Routes, Route, Navigate, Link } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./index.css";
import { AuthProvider, useAuth } from "./lib/auth";
import { registerPwa } from "./lib/pwa";
import Shell from "./components/Shell";

const Dashboard = lazy(() => import("./pages/Dashboard"));
const ReportsPage = lazy(() =>
  import("./pages/Dashboard").then((m) => ({ default: m.ReportsPage })));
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
const BookingPublicPage = lazy(() => import("./pages/BookingPublic"));
const BookingManagePage = lazy(() =>
  import("./pages/BookingPublic").then((m) => ({ default: m.BookingManagePage })));
const Login = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.Login })));
const Register = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.Register })));
const Forgot = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.Forgot })));
const Reset = lazy(() => import("./pages/AuthPages").then((m) => ({ default: m.Reset })));
const AcceptInvite = lazy(() =>
  import("./pages/AuthPages").then((m) => ({ default: m.AcceptInvite })));

export function Skeleton({ label = "Loading" }: { label?: string }) {
  return <div aria-label={label} className="space-y-3">
    <div className="h-8 w-56 rounded-xl bg-[#F0F2F1] animate-pulse" />
    <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3">
      {[1, 2, 3, 4].map((i) =>
        <div key={i} className="h-28 rounded-[20px] bg-[#F0F2F1] animate-pulse" />)}
    </div>
    <div className="h-64 rounded-[20px] bg-[#F0F2F1] animate-pulse" />
  </div>;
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

function Protected() {
  const { me, loading } = useAuth();
  if (loading) return <main className="min-h-screen p-6 max-w-5xl mx-auto">
    <Skeleton label="Loading your workspace" /></main>;
  if (!me) return <Navigate to="/login" replace />;
  return <Shell />;
}

const qc = new QueryClient();
registerPwa();
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <QueryClientProvider client={qc}>
        <BrowserRouter>
          <AuthProvider>
            <Suspense fallback={<main className="min-h-screen p-6 max-w-5xl mx-auto">
              <Skeleton /></main>}>
              <Routes>
                <Route path="/login" element={<Login />} />
                <Route path="/register" element={<Register />} />
                <Route path="/forgot-password" element={<Forgot />} />
                <Route path="/reset-password" element={<Reset />} />
                <Route path="/accept-invite" element={<AcceptInvite />} />
                <Route path="/book/:slug" element={<BookingPublicPage />} />
                <Route path="/book/manage/:token" element={<BookingManagePage />} />
                <Route element={<Protected />}>
                  <Route path="/" element={<Dashboard />} />
                  <Route path="/contacts" element={<Contacts />} />
                  <Route path="/contacts/:businessId/:id" element={<ContactProfile />} />
                  <Route path="/companies/:businessId/:id" element={<CompanyProfile />} />
                  <Route path="/pipeline" element={<PipelinePage />} />
                  <Route path="/email" element={<EmailPage />} />
                  <Route path="/inbox" element={<InboxPage />} />
                  <Route path="/calendar" element={<CalendarPage />} />
                  <Route path="/projects" element={<ProjectsPage />} />
                  <Route path="/automations" element={<AutomationsPage />} />
                  <Route path="/finance" element={<FinancePage />} />
                  <Route path="/products" element={<ProductsPage />} />
                  <Route path="/reports" element={<ReportsPage />} />
                  <Route path="/settings" element={<Settings />} />
                  <Route path="*" element={<NotFound />} />
                </Route>
              </Routes>
            </Suspense>
          </AuthProvider>
        </BrowserRouter>
      </QueryClientProvider>
    </ErrorBoundary>
  </React.StrictMode>);
