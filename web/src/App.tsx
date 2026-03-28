import { Routes, Route } from "react-router-dom";
import Layout from "./components/Layout";
import SkillListPage from "./pages/SkillListPage";
import SkillDetailPage from "./pages/SkillDetailPage";
import ToolListPage from "./pages/ToolListPage";
import ToolDetailPage from "./pages/ToolDetailPage";
import ToolRegisterPage from "./pages/ToolRegisterPage";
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
        <Route path="/upload" element={<UploadPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Layout>
  );
}
