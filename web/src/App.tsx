import { Routes, Route } from "react-router-dom";
import Layout from "./components/Layout";
import SkillListPage from "./pages/SkillListPage";
import SkillDetailPage from "./pages/SkillDetailPage";
import UploadPage from "./pages/UploadPage";
import McpPage from "./pages/McpPage";
import NotFoundPage from "./pages/NotFoundPage";

// #16: 404 route
export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<SkillListPage />} />
        <Route path="/skills/:org/:name" element={<SkillDetailPage />} />
        <Route path="/upload" element={<UploadPage />} />
        <Route path="/mcp" element={<McpPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Layout>
  );
}
