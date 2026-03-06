import { Routes, Route } from "react-router-dom";
import Layout from "./components/Layout";
import SkillListPage from "./pages/SkillListPage";
import SkillDetailPage from "./pages/SkillDetailPage";
import NotFoundPage from "./pages/NotFoundPage";

// #16: 404 route
export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<SkillListPage />} />
        <Route path="/skills/:org/:name" element={<SkillDetailPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </Layout>
  );
}
