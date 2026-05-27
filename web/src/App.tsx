import { Outlet, Route, Routes } from "react-router-dom";
import AuthGuard from "./components/AuthGuard";
import Layout from "./components/Layout";
import LoginPage from "./pages/LoginPage";
import OAuthCallbackPage from "./pages/OAuthCallbackPage";
import SkillListPage from "./pages/SkillListPage";
import SkillDetailPage from "./pages/SkillDetailPage";
import SolutionListPage from "./pages/SolutionListPage";
import SolutionDetailPage from "./pages/SolutionDetailPage";
import SolutionUploadPage from "./pages/SolutionUploadPage";
import ToolListPage from "./pages/ToolListPage";
import ToolDetailPage from "./pages/ToolDetailPage";
import ToolRegisterPage from "./pages/ToolRegisterPage";
import DataSourceListPage from "./pages/DataSourceListPage";
import DataSourceRegisterPage from "./pages/DataSourceRegisterPage";
import DataSourceDetailPage from "./pages/DataSourceDetailPage";
import KnowledgeBaseListPage from "./pages/KnowledgeBaseListPage";
import KnowledgeBaseRegisterPage from "./pages/KnowledgeBaseRegisterPage";
import KnowledgeBaseDetailPage from "./pages/KnowledgeBaseDetailPage";
import AgentListPage from "./pages/AgentListPage";
import AgentRegisterPage from "./pages/AgentRegisterPage";
import AgentDetailPage from "./pages/AgentDetailPage";
import ScenarioListPage from "./pages/ScenarioListPage";
import ScenarioRegisterPage from "./pages/ScenarioRegisterPage";
import ScenarioDetailPage from "./pages/ScenarioDetailPage";
import UploadPage from "./pages/UploadPage";
import NotFoundPage from "./pages/NotFoundPage";

// #16: 404 route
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
          <Route path="/skills/:org/:name" element={<SkillDetailPage />} />
          <Route path="/solutions" element={<SolutionListPage />} />
          <Route path="/solutions/upload" element={<SolutionUploadPage />} />
          <Route path="/solutions/:org/:name" element={<SolutionDetailPage />} />
          <Route path="/tools" element={<ToolListPage />} />
          <Route path="/tools/register" element={<ToolRegisterPage />} />
          <Route path="/tools/:id" element={<ToolDetailPage />} />
          <Route path="/data-sources" element={<DataSourceListPage />} />
          <Route path="/data-sources/register" element={<DataSourceRegisterPage />} />
          <Route path="/data-sources/:id" element={<DataSourceDetailPage />} />
          <Route path="/knowledge-bases" element={<KnowledgeBaseListPage />} />
          <Route path="/knowledge-bases/register" element={<KnowledgeBaseRegisterPage />} />
          <Route path="/knowledge-bases/:id" element={<KnowledgeBaseDetailPage />} />
          <Route path="/agents" element={<AgentListPage />} />
          <Route path="/agents/register" element={<AgentRegisterPage />} />
          <Route path="/agents/:id" element={<AgentDetailPage />} />
          <Route path="/scenarios" element={<ScenarioListPage />} />
          <Route path="/scenarios/register" element={<ScenarioRegisterPage />} />
          <Route path="/scenarios/:id" element={<ScenarioDetailPage />} />
          <Route path="/upload" element={<UploadPage />} />
        </Route>
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
