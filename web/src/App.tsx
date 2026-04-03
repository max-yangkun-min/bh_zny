import { Routes, Route } from "react-router-dom";
import Layout from "./components/Layout";
import SkillListPage from "./pages/SkillListPage";
import SkillDetailPage from "./pages/SkillDetailPage";
import ToolListPage from "./pages/ToolListPage";
import ToolDetailPage from "./pages/ToolDetailPage";
import ToolRegisterPage from "./pages/ToolRegisterPage";
import DataSourceListPage from "./pages/DataSourceListPage";
import DataSourceRegisterPage from "./pages/DataSourceRegisterPage";
import DataSourceDetailPage from "./pages/DataSourceDetailPage";
import DataSourceEditPage from "./pages/DataSourceEditPage";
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
export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<SkillListPage />} />
        <Route path="/skills/:org/:name" element={<SkillDetailPage />} />
        <Route path="/tools" element={<ToolListPage />} />
        <Route path="/tools/register" element={<ToolRegisterPage />} />
        <Route path="/tools/:id" element={<ToolDetailPage />} />
        <Route path="/data-sources" element={<DataSourceListPage />} />
        <Route path="/data-sources/register" element={<DataSourceRegisterPage />} />
        <Route path="/data-sources/:id" element={<DataSourceDetailPage />} />
        <Route path="/data-sources/:id/edit" element={<DataSourceEditPage />} />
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
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Layout>
  );
}
