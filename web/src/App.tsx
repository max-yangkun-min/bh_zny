import { Outlet, Route, Routes } from "react-router-dom";
import AuthGuard from "./components/AuthGuard";
import Layout from "./components/Layout";
import LoginPage from "./pages/LoginPage";
import NotFoundPage from "./pages/NotFoundPage";
import OAuthCallbackPage from "./pages/OAuthCallbackPage";
import SkillDetailPage from "./pages/SkillDetailPage";
import SkillListPage from "./pages/SkillListPage";
import SolutionDetailPage from "./pages/SolutionDetailPage";
import SolutionListPage from "./pages/SolutionListPage";
import SolutionUploadPage from "./pages/SolutionUploadPage";
import UploadPage from "./pages/UploadPage";

function AppShell() {
  return (
    <Layout>
      <Outlet />
    </Layout>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/auth/callback/:provider" element={<OAuthCallbackPage />} />
      <Route element={<AuthGuard />}>
        <Route element={<AppShell />}>
          <Route path="/" element={<SkillListPage />} />
          <Route path="/upload" element={<UploadPage />} />
          <Route path="/skills/:org/:name" element={<SkillDetailPage />} />
          <Route path="/solutions" element={<SolutionListPage />} />
          <Route path="/solutions/upload" element={<SolutionUploadPage />} />
          <Route path="/solutions/:org/:name" element={<SolutionDetailPage />} />
        </Route>
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
