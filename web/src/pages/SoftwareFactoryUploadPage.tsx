import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ChevronRight, FileArchive, Loader2, Upload, UploadCloud, X } from "lucide-react";
import { fetchOrgs } from "../api/client";
import { createTemplate } from "../api/softwareFactory";
import { orgOptionsFromResponse } from "../lib/org-display";
import { ORG_MUTATION_EVENT } from "../components/OrgManageDialog";
import type { OrgOption } from "../api/types";

/**
 * 上传软件工厂模板。比上传 skill 少一个「名称」输入——模板的展示信息（title / summary /
 * 分类 / 素材）全部来自 zip 根目录的 manifest.json，后端据此推出 slug，不让用户再填一遍。
 *
 * 归属决定谁能看见：个人空间只有自己可见，选了组织则组织成员可见。模板没有点对点分享，
 * 「给别人用」就是传到组织下。
 */
export default function SoftwareFactoryUploadPage() {
  const navigate = useNavigate();
  const [file, setFile] = useState<File | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [authorOrgs, setAuthorOrgs] = useState<OrgOption[]>([]);
  const [targetOrg, setTargetOrg] = useState("");

  useEffect(() => {
    const load = () => {
      fetchOrgs()
        .then((res) => setAuthorOrgs(orgOptionsFromResponse(res).filter((o) => o.can_author)))
        .catch(() => setAuthorOrgs([]));
    };
    load();
    window.addEventListener(ORG_MUTATION_EVENT, load);
    return () => window.removeEventListener(ORG_MUTATION_EVENT, load);
  }, []);

  function pickFile(f: File | null | undefined) {
    if (f && /\.zip$/i.test(f.name)) {
      setFile(f);
      setError(null);
    } else if (f) {
      setError("请选择 .zip 文件");
    }
  }

  async function handleSubmit() {
    if (!file || saving) return;
    setSaving(true);
    setError(null);
    try {
      const res = await createTemplate(file, targetOrg);
      const [owner, slug] = res.id.split("/");
      navigate(`/software-factory/${encodeURIComponent(owner)}/${encodeURIComponent(slug)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="max-w-4xl">
      <nav className="mb-5 flex items-center gap-1 text-sm text-gray-500">
        <Link to="/software-factory" className="transition-colors hover:text-gray-300">软件工厂</Link>
        <ChevronRight className="h-3.5 w-3.5" />
        <span className="text-gray-300">上传模板</span>
      </nav>

      <h1 className="text-2xl font-bold text-gray-50">上传模板</h1>
      <p className="mt-1 text-sm text-gray-400">
        上传一个 zip 包，根目录须有 manifest.json（模板名、简介、分类、演示素材都从它读）。
      </p>

      <div className="mt-6 space-y-6 rounded-2xl border border-gray-800 bg-gray-900 p-6">
        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-200">归属</label>
          <select
            value={targetOrg}
            onChange={(e) => setTargetOrg(e.target.value)}
            className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2.5 text-sm text-gray-100 focus:border-blue-500 focus:outline-none"
          >
            <option value="">我的（仅自己可见）</option>
            {authorOrgs.filter((o) => !o.is_mine).map((o) => (
              <option key={o.id} value={o.id}>{o.display_name}（组织成员可见）</option>
            ))}
          </select>
        </div>

        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-200">
            模板 zip <span className="text-red-500">*</span>
          </label>
          <input
            ref={fileInputRef}
            type="file"
            accept=".zip,application/zip"
            className="hidden"
            onChange={(e) => pickFile(e.target.files?.[0])}
          />
          {file ? (
            <div className="flex items-center justify-between gap-3 rounded-xl border border-gray-700 bg-gray-950 px-4 py-3">
              <div className="flex min-w-0 items-center gap-2.5">
                <FileArchive className="h-5 w-5 shrink-0 text-blue-500" />
                <span className="truncate text-sm text-gray-200">{file.name}</span>
                <span className="shrink-0 text-xs text-gray-500">{(file.size / 1024).toFixed(0)} KB</span>
              </div>
              <button type="button" onClick={() => setFile(null)} className="shrink-0 rounded p-1 text-gray-400 hover:text-gray-200" aria-label="移除">
                <X className="h-4 w-4" />
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => { e.preventDefault(); setDragging(false); pickFile(e.dataTransfer.files?.[0]); }}
              className={`flex w-full flex-col items-center justify-center gap-3 rounded-xl border border-dashed px-6 py-12 transition-colors ${
                dragging ? "border-blue-500 bg-blue-500/5" : "border-gray-700 bg-gray-950/40 hover:border-gray-600"
              }`}
            >
              <span className="flex h-12 w-12 items-center justify-center rounded-full bg-blue-500/10 text-blue-500">
                <UploadCloud className="h-6 w-6" />
              </span>
              <span className="text-sm font-medium text-gray-300">拖拽 zip 文件到此处，或点击选择</span>
              <span className="text-xs text-gray-500">支持 .zip · 根目录含 manifest.json · 最大 100MB</span>
            </button>
          )}
        </div>

        {error && (
          <div className="rounded-lg border border-red-500/20 bg-red-500/10 p-3 text-sm text-red-400">{error}</div>
        )}
      </div>

      <div className="mt-6 flex justify-end gap-2">
        <Link
          to="/software-factory"
          className="rounded-lg border border-gray-700 px-4 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-800"
        >
          取消
        </Link>
        <button
          onClick={handleSubmit}
          disabled={!file || saving}
          className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
        >
          {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
          {saving ? "上传中..." : "创建"}
        </button>
      </div>
    </div>
  );
}
