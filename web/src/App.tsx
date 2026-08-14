import { Outlet, Route, Routes } from "react-router-dom";
import AuthGuard from "./components/AuthGuard";
import Layout from "./components/Layout";
import AgentDetailPage from "./pages/AgentDetailPage";
import AgentListPage from "./pages/AgentListPage";
import AgentRegisterPage from "./pages/AgentRegisterPage";
import DataSourceDetailPage from "./pages/DataSourceDetailPage";
import DataSourceListPage from "./pages/DataSourceListPage";
import DataSourceRegisterPage from "./pages/DataSourceRegisterPage";
import KnowledgeBaseDetailPage from "./pages/KnowledgeBaseDetailPage";
import KnowledgeBaseListPage from "./pages/KnowledgeBaseListPage";
import KnowledgeBaseRegisterPage from "./pages/KnowledgeBaseRegisterPage";
import HomePage from "./pages/HomePage";
import DashboardPage from "./pages/DashboardPage";
import LoginPage from "./pages/LoginPage";
import ToolDetailPage from "./pages/ToolDetailPage";
import ToolListPage from "./pages/ToolListPage";
import ToolRegisterPage from "./pages/ToolRegisterPage";
import StreamToolEditPage from "./pages/StreamToolEditPage";
import NotFoundPage from "./pages/NotFoundPage";
import OAuthCallbackPage from "./pages/OAuthCallbackPage";
import SkillDetailPage from "./pages/SkillDetailPage";
import SkillListPage from "./pages/SkillListPage";
import SoftwareFactoryDetailPage from "./pages/SoftwareFactoryDetailPage";
import SoftwareFactoryListPage from "./pages/SoftwareFactoryListPage";
import SoftwareFactoryUploadPage from "./pages/SoftwareFactoryUploadPage";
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
          <Route path="/" element={<HomePage />} />
          <Route path="/global-dashboard" element={<DashboardPage />} />
          <Route path="/skills" element={<SkillListPage />} />
          <Route path="/upload" element={<UploadPage />} />
          <Route path="/skills/:org/:name" element={<SkillDetailPage />} />
          <Route path="/solutions" element={<SolutionListPage />} />
          <Route path="/solutions/upload" element={<SolutionUploadPage />} />
          <Route path="/solutions/:org/:name" element={<SolutionDetailPage />} />
          <Route path="/data-sources" element={<DataSourceListPage />} />
          <Route path="/data-sources/register" element={<DataSourceRegisterPage />} />
          <Route path="/data-sources/:id" element={<DataSourceDetailPage />} />
          <Route path="/software-factory" element={<SoftwareFactoryListPage />} />
          <Route path="/software-factory/upload" element={<SoftwareFactoryUploadPage />} />
          <Route path="/software-factory/:owner/:slug" element={<SoftwareFactoryDetailPage />} />
          <Route path="/tools" element={<ToolListPage />} />
          <Route path="/tools/register" element={<ToolRegisterPage />} />
          <Route path="/tools/:id/edit" element={<StreamToolEditPage />} />
          <Route path="/tools/:id" element={<ToolDetailPage />} />
          <Route path="/knowledge-bases" element={<KnowledgeBaseListPage />} />
          <Route path="/knowledge-bases/register" element={<KnowledgeBaseRegisterPage />} />
          <Route path="/knowledge-bases/:id" element={<KnowledgeBaseDetailPage />} />
          <Route path="/agents" element={<AgentListPage />} />
          <Route path="/agents/register" element={<AgentRegisterPage />} />
          <Route path="/agents/:id" element={<AgentDetailPage />} />
        </Route>
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
