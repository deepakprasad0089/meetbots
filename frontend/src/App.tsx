import { Navigate, Outlet, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth";
import Shell from "./components/Shell";
import AgentPage from "./pages/AgentPage";
import AuthPage from "./pages/AuthPage";
import MeetingDetailPage from "./pages/MeetingDetailPage";
import MeetingsPage from "./pages/MeetingsPage";
import DashboardPage from "./pages/DashboardPage";

function Protected() {
  const { user, loading } = useAuth();
  if (loading) return <div className="boot">Loading…</div>;
  if (!user) return <Navigate to="/login" replace />;
  return (
    <Shell>
      <Outlet />
    </Shell>
  );
}

export default function App() {
  const { user, loading } = useAuth();
  return (
    <Routes>
      <Route path="/login" element={!loading && user ? <Navigate to="/" replace /> : <AuthPage mode="login" />} />
      <Route path="/signup" element={!loading && user ? <Navigate to="/" replace /> : <AuthPage mode="signup" />} />
      <Route element={<Protected />}>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/agents/:id" element={<AgentPage />} />
        <Route path="/meetings" element={<MeetingsPage />} />
        <Route path="/meetings/:id" element={<MeetingDetailPage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
