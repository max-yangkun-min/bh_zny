import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ChevronRight, Loader2, Upload } from "lucide-react";
import { createSkill, fetchOrgs } from "../api/client";
import { orgOptionsFromResponse } from "../lib/org-display";
import { ORG_MUTATION_EVENT } from "../components/OrgManageDialog";
import { useRuntime } from "../RuntimeContext";
import type { OrgOption } from "../api/types";

export default function UploadPage() {
  const navigate = useNavigate();
  const { isLocal } = useRuntime();
  const [displayName, setDisplayName] = useState("");
  const [version, setVersion] = useState("v1");
  const [file, setFile] = useState<File | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 归属选择："" = 个人空间；否则是某个 org slug
  const [authorOrgs, setAuthorOrgs] = useState<OrgOption[]>([]);
  const [targetOrg, setTargetOrg] = useState("");

  useEffect(() => {
    if (isLocal) return; // 本地模式无 org/团队概念，不调 /api/skills/orgs
    const load = () => {
      fetchOrgs()
        .then((res) => {
          // 只列「能在其中新建」的空间：个人 + 已加入的非 preset org
          setAuthorOrgs(orgOptionsFromResponse(res).filter((o) => o.can_author));
        })
        .catch(() => setAuthorOrgs([]));
    };
    load();
    // 别处建/删 org 后刷新归属选项（org 管理弹窗会广播该事件）
    window.addEventListener(ORG_MUTATION_EVENT, load);
    return () => window.removeEventListener(ORG_MUTATION_EVENT, load);
  }, [isLocal]);

  // 本地模式：版本/org 都被后端忽略，不要求填。
  const canSubmit = displayName.trim() && file && !saving && (isLocal || version.trim());

  async function handleSubmit() {
    if (!file || !displayName.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const res = await createSkill(displayName.trim(), version.trim() || "v1", file, targetOrg);
      const [org, name] = res.id.split("/");
      navigate(`/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "新建失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="max-w-2xl mx-auto">
      <nav className="flex items-center gap-1 text-sm text-gray-400 mb-6">
        <Link to="/" className="hover:text-gray-50 transition-colors">Skill 列表</Link>
        <ChevronRight className="w-3.5 h-3.5" />
        <span className="text-gray-50">新建 Skill</span>
      </nav>

      <h1 className="text-2xl font-bold text-gray-50 mb-2">新建 Skill</h1>
      <p className="text-sm text-gray-400 mb-6">
        {isLocal
          ? "上传一个 zip 包（包含 SKILL.md 及相关文件）。本地模式直接落到本地目录，没有版本/归属概念。"
          : "上传一个 zip 包（包含 SKILL.md 及相关文件）。默认建在你的个人空间，也可选归属到你所在的组织（组织维护者可共同更新）；仓库名按中文名自动转拼音。后续可在详情页上传新版本、设为正式版。"}
      </p>

      <div className="space-y-5 bg-gray-900 rounded-xl border border-gray-800 p-6">
        <div>
          <label className="block text-sm text-gray-300 mb-1">名称（中文）</label>
          <input
            type="text"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="如：报销助手"
            className="w-full px-3 py-2 bg-gray-800 border border-gray-700 text-gray-100 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
        {!isLocal && authorOrgs.length > 1 && (
          <div>
            <label className="block text-sm text-gray-300 mb-1">归属</label>
            <select
              value={targetOrg}
              onChange={(e) => setTargetOrg(e.target.value)}
              className="w-full px-3 py-2 bg-gray-800 border border-gray-700 text-gray-100 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {authorOrgs.map((o) => (
                <option key={o.id} value={o.is_mine ? "" : o.id}>
                  {o.is_mine ? "我的个人空间" : o.display_name}
                </option>
              ))}
            </select>
            <p className="text-xs text-gray-500 mt-1">
              建在组织下后，该组织的维护者都能更新它。
            </p>
          </div>
        )}
        {!isLocal && (
          <div>
            <label className="block text-sm text-gray-300 mb-1">初始版本号</label>
            <input
              type="text"
              value={version}
              onChange={(e) => setVersion(e.target.value)}
              placeholder="v1"
              className="w-40 px-3 py-2 bg-gray-800 border border-gray-700 text-gray-100 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>
        )}
        <div>
          <label className="block text-sm text-gray-300 mb-1">内容 zip</label>
          <input
            type="file"
            accept=".zip,application/zip"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="block w-full text-sm text-gray-400 file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:bg-indigo-600 file:text-white file:text-sm hover:file:bg-indigo-500"
          />
        </div>

        {error && (
          <div className="p-2 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
            {error}
          </div>
        )}

        <div className="flex justify-end gap-2">
          <Link to="/" className="px-4 py-2 text-sm text-gray-300 bg-gray-800 hover:bg-gray-700 rounded-lg transition-colors">
            取消
          </Link>
          <button
            onClick={handleSubmit}
            disabled={!canSubmit}
            className="flex items-center gap-2 px-4 py-2 text-sm text-white bg-indigo-600 hover:bg-indigo-500 rounded-lg transition-colors disabled:opacity-50"
          >
            {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Upload className="w-4 h-4" />}
            {saving ? "上传中..." : "创建"}
          </button>
        </div>
      </div>
    </div>
  );
}
