import { Navigate, Outlet, Route, Routes, useLocation } from "react-router-dom";
import AuthGuard from "./components/AuthGuard";
import Layout from "./components/Layout";
import AgentDetailPage from "./pages/AgentDetailPage";
import AgentListPage from "./pages/AgentListPage";
import AgentRegisterPage from "./pages/AgentRegisterPage";
import DataSourceDetailPage from "./pages/DataSourceDetailPage";
import DataSourceListPage from "./pages/DataSourceListPage";
import DataSourceRegisterPage from "./pages/DataSourceRegisterPage";
import KbDetailPage from "./pages/KbDetailPage";
import KbListPage from "./pages/KbListPage";
import KbPreviewPage from "./pages/KbPreviewPage";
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
import SkillAuditPage from "./pages/SkillAuditPage";
import FeaturedManagePage from "./pages/FeaturedManagePage";
import CompanyPresetPage from "./pages/CompanyPresetPage";
import SkillPendingPage from "./pages/SkillPendingPage";
import SkillArchivePage from "./pages/SkillArchivePage";
import SkillAdminPage, { CompanySkillsPage } from "./pages/SkillAdminPage";
import SoftwareFactoryDetailPage from "./pages/SoftwareFactoryDetailPage";
import SoftwareFactoryListPage from "./pages/SoftwareFactoryListPage";
import SoftwareFactoryUploadPage from "./pages/SoftwareFactoryUploadPage";
import SolutionDetailPage from "./pages/SolutionDetailPage";
import SolutionListPage from "./pages/SolutionListPage";
import SolutionUploadPage from "./pages/SolutionUploadPage";
import UploadPage from "./pages/UploadPage";
import RegistryMarketListPage from "./pages/RegistryMarketListPage";
import RegistryDetailPage from "./pages/RegistryDetailPage";
import HookBuilderPage from "./pages/HookBuilderPage";
import { HOOK_KIND, PLUGIN_KIND } from "./registryKinds";

/** 管理页搬进「Skill 管理」之前的老地址：带着查询串跳过去（精选管理靠 ?pool= 记渠道） */
function Moved({ to }: { to: string }) {
  const { search } = useLocation();
  return <Navigate replace to={to + search} />;
}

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
          <Route path="/skills/audit" element={<Moved to="/skill-admin/audit" />} />
          <Route path="/skills/featured-manage" element={<Moved to="/skill-admin/featured" />} />
          <Route path="/skills/company-presets" element={<Moved to="/skill-admin/company-presets" />} />
          <Route path="/skills/pending" element={<Moved to="/skill-admin/pending" />} />
          <Route path="/skills/archived" element={<SkillArchivePage />} />
          <Route path="/skill-admin" element={<SkillAdminPage />}>
            <Route path="company" element={<CompanySkillsPage />} />
            <Route path="pending" element={<SkillPendingPage />} />
            <Route path="company-presets" element={<CompanyPresetPage />} />
            <Route path="audit" element={<SkillAuditPage />} />
            {/* 两个「已删除」是同一个组件换 scope：给不同 key，互相切换时重新加载 */}
            <Route path="company-archived" element={<SkillArchivePage key="company" scope="company" />} />
            <Route path="featured" element={<FeaturedManagePage />} />
            <Route path="pool-archived" element={<SkillArchivePage key="pool" scope="pool" />} />
          </Route>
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
          <Route path="/plugins" element={<RegistryMarketListPage kind={PLUGIN_KIND} />} />
          <Route path="/plugins/:name" element={<RegistryDetailPage kind={PLUGIN_KIND} />} />
          <Route path="/hooks" element={<RegistryMarketListPage kind={HOOK_KIND} />} />
          <Route path="/hooks/new" element={<HookBuilderPage />} />
          <Route path="/hooks/:name" element={<RegistryDetailPage kind={HOOK_KIND} />} />
          <Route path="/tools" element={<ToolListPage />} />
          <Route path="/tools/register" element={<ToolRegisterPage />} />
          <Route path="/tools/:id/edit" element={<StreamToolEditPage />} />
          <Route path="/tools/:id" element={<ToolDetailPage />} />
          <Route path="/kb" element={<KbListPage />} />
          <Route path="/kb/:id" element={<KbDetailPage />} />
          <Route path="/kb/:id/docs/:docId/preview" element={<KbPreviewPage />} />
          <Route path="/agents" element={<AgentListPage />} />
          <Route path="/agents/register" element={<AgentRegisterPage />} />
          <Route path="/agents/:id" element={<AgentDetailPage />} />
        </Route>
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
