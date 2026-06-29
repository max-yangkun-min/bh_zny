import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Upload, ArrowLeft, HardDriveUpload } from "lucide-react";
import { fetchSolutionOrgs, fetchSolutionIntegrations, uploadSolution } from "../api/solutionClient";
import type { SolutionOrg } from "../api/solutionTypes";

export default function SolutionUploadPage() {
  const navigate = useNavigate();
  const fileRef = useRef<HTMLInputElement>(null);
  const [orgs, setOrgs] = useState<SolutionOrg[]>([]);
  const [org, setOrg] = useState("");
  const [name, setName] = useState("");
  const [overwrite, setOverwrite] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [bladeOsUrl, setBladeOsUrl] = useState<string | null>(null);

  useEffect(() => {
    fetchSolutionOrgs()
      .then((resp) => {
        const opts = resp.org_options ?? resp.orgs.map((o) => ({ id: o, display_name: o }));
        setOrgs(opts);
        // 默认选第一个可写项(个人 namespace / 加入的 org),避免默认落到只读 preset org
        // 导致首次上传 403;无 writable 标记时回退到最后一项(个人 namespace 排在末尾)。
        const writable = opts.find((o) => o.writable) ?? opts[opts.length - 1];
        if (writable) setOrg(writable.id);
      })
      .catch(() => setOrgs([]));
    fetchSolutionIntegrations()
      .then((r) => setBladeOsUrl(r.blade_os_url))
      .catch(() => setBladeOsUrl(null));
  }, []);

  function openImageManager() {
    if (!bladeOsUrl) return;
    // 跳到 blade-os 的「镜像管理」app（docker load 依赖镜像 tar）。
    window.open(`${bladeOsUrl.replace(/\/$/, "")}/#open-app?id=image-manager`, "_blank", "noopener");
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!file) {
      setError("请选择 zip 文件");
      return;
    }
    if (!org || !name) {
      setError("请填写完整");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const res = await uploadSolution(org, name, file, overwrite);
      const [forg, fname] = res.id.split("/");
      navigate(`/solutions/${encodeURIComponent(forg)}/${encodeURIComponent(fname)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setSubmitting(false);
    }
  }

  return (
    <div className="max-w-3xl">
      <Link
        to="/solutions"
        className="mb-6 inline-flex items-center gap-1 text-sm text-gray-400 hover:text-gray-100"
      >
        <ArrowLeft className="h-4 w-4" /> 返回列表
      </Link>

      <div className="mb-6 flex items-center gap-3">
        <div className="rounded-lg bg-blue-500/20 p-2.5">
          <Upload className="h-6 w-6 text-blue-300" />
        </div>
        <h1 className="text-2xl font-bold text-gray-50">上传 Solution</h1>
      </div>

      <form onSubmit={handleSubmit} className="space-y-5 rounded-xl border border-gray-800 bg-gray-900 p-6">
        <Field label="组织 (org)">
          <select
            value={org}
            onChange={(e) => setOrg(e.target.value)}
            className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100 focus:border-blue-500 focus:outline-none"
          >
            {orgs.length === 0 && <option value="">（无可用 org）</option>}
            {orgs.map((o) => (
              <option key={o.id} value={o.id}>
                {o.display_name}
              </option>
            ))}
          </select>
        </Field>

        <Field label="Solution ID (英文+下划线)">
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. meeting_minutes"
            className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm font-mono text-gray-100 focus:border-blue-500 focus:outline-none"
          />
        </Field>

        <Field label="zip 文件（根需含 solution.yaml）">
          <input
            ref={fileRef}
            type="file"
            accept=".zip"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="block w-full text-sm text-gray-300 file:mr-3 file:rounded-md file:border-0 file:bg-blue-500 file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-white hover:file:bg-blue-400"
          />
          {file && (
            <p className="mt-1 text-xs text-gray-500">
              {file.name} · {(file.size / 1024).toFixed(1)} KB
            </p>
          )}
        </Field>

        {bladeOsUrl && (
          <Field label="依赖镜像">
            <button
              type="button"
              onClick={openImageManager}
              className="inline-flex items-center gap-2 rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-200 hover:border-blue-500"
            >
              <HardDriveUpload className="h-4 w-4" /> 上传镜像（docker load）
            </button>
            <p className="mt-1.5 text-xs text-gray-500">
              方案依赖的私有镜像需先在 blade-os 导入。点此跳转「镜像管理」上传镜像 tar 包。
            </p>
          </Field>
        )}

        <label className="flex items-center gap-2 text-sm text-gray-300">
          <input
            type="checkbox"
            checked={overwrite}
            onChange={(e) => setOverwrite(e.target.checked)}
            className="h-4 w-4 rounded border-gray-700 bg-gray-950 text-blue-500 focus:ring-blue-500"
          />
          覆盖同名 solution（如果已存在）
        </label>

        {error && (
          <div className="rounded-lg border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">{error}</div>
        )}

        <button
          type="submit"
          disabled={submitting}
          className="inline-flex items-center gap-2 rounded-lg bg-blue-500 px-4 py-2 text-sm font-medium text-white hover:bg-blue-400 disabled:opacity-50"
        >
          <Upload className="h-4 w-4" />
          {submitting ? "上传中..." : "上传"}
        </button>
      </form>
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="mb-1.5 block text-sm font-medium text-gray-300">{label}</label>
      {children}
    </div>
  );
}
