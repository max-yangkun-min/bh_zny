import { Routes, Route } from "react-router-dom";
import Layout from "./components/Layout";
import SkillListPage from "./pages/SkillListPage";
import SkillDetailPage from "./pages/SkillDetailPage";

export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<SkillListPage />} />
        <Route path="/skills/:org/:name" element={<SkillDetailPage />} />
      </Routes>
    </Layout>
  );
}
