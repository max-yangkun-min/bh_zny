import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ChevronRight, Loader2, Upload, UploadCloud, FileArchive, X } from "lucide-react";
import { createSkill, fetchFeaturedPools, fetchOrgs } from "../api/client";
import { orgOptionsFromResponse } from "../lib/org-display";
import { ORG_MUTATION_EVENT } from "../components/OrgManageDialog";
import { useRuntime } from "../RuntimeContext";
import type { OrgOption } from "../api/types";

const INVALID_TARGET = "__invalid_target__";

export default function UploadPage() {
  const navigate = useNavigate();
  const { isLocal } = useRuntime();
  const [displayName, setDisplayName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  // 归属选择："" = 个人空间；否则是某个 org slug
  const [authorOrgs, setAuthorOrgs] = useState<OrgOption[]>([]);
  // 组织用户不选（""）时后端落到本公司 org（create_skill 自动），不是个人空间——这一项要显示公司名
  const [company, setCompany] = useState<OrgOption | null>(null);
  // 归属还没拿到（或拿失败）时不能先显示「我的」：组织用户不选也会落到公司
  const [orgsState, setOrgsState] = useState<"loading" | "ok" | "failed">("loading");
  // ?org= 预选归属（精选管理页「在精选里新建」带过来）；选项里没有它时提交会被后端拒
  const [searchParams] = useSearchParams();
  const wantOrg = searchParams.get("org") ?? "";
  const [targetOrg, setTargetOrg] = useState(wantOrg);

  useEffect(() => {
    if (isLocal) return; // 本地模式无 org/团队概念，不调 /api/skills/orgs
    const load = () => {
      fetchOrgs()
        .then((res) => {
          const options = orgOptionsFromResponse(res);
          const authorable = options.filter((o) => o.can_author || o.can_author_preset_skill);
          setCompany(options.find((o) => o.kind === "company") ?? null);
          // ?org= 指向别的渠道的精选（平台管理员从精选管理页切了渠道再点「在精选里新建」）：
          // 那个渠道不在他的 org 列表里，单独问一次能不能管，能管才加进选项
          const want = wantOrg.toLowerCase();
          if (!want.startsWith("pool-") || authorable.some((o) => o.id.toLowerCase() === want)) {
            setAuthorOrgs(authorable);
            setOrgsState("ok");
            return;
          }
          return fetchFeaturedPools()
            .then((r) => r.pools.find((p) => p.ready && p.pool_org.toLowerCase() === want))
            .catch(() => undefined)
            .then((pool) => {
              if (!pool) {
                setTargetOrg(INVALID_TARGET);
                setError("无法确认所选渠道，请重新选择归属后创建。");
              }
              setAuthorOrgs(
                pool
                  ? [...authorable, { id: pool.pool_org, display_name: pool.display_name, kind: "preset", is_mine: false, can_author: false, can_author_preset_skill: true }]
                  : authorable,
              );
              setOrgsState("ok");
            });
        })
        .catch(() => {
          if (wantOrg.toLowerCase().startsWith("pool-")) {
            setTargetOrg(INVALID_TARGET);
            setError("无法确认所选渠道，请重新选择归属后创建。");
          }
          setAuthorOrgs([]);
          setCompany(null);
          setOrgsState("failed");
        });
    };
    load();
    window.addEventListener(ORG_MUTATION_EVENT, load);
    return () => window.removeEventListener(ORG_MUTATION_EVENT, load);
  }, [isLocal, wantOrg]);

  const canSubmit = displayName.trim() && file && !saving && targetOrg !== INVALID_TARGET
    && (isLocal || orgsState !== "loading");
  const defaultTargetLabel =
    orgsState === "loading" ? "加载中…"
    : company ? `${company.display_name}（公司）`
    : orgsState === "failed" ? "默认位置"
    : "我的";

  function pickFile(f: File | null | undefined) {
    if (f && /\.zip$/i.test(f.name)) {
      setFile(f);
      setError(null);
    } else if (f) {
      setError("请选择 .zip 文件");
    }
  }

  async function handleSubmit() {
    if (!canSubmit || !file || !displayName.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const res = await createSkill(displayName.trim(), file, targetOrg);
      const [org, name] = res.id.split("/");
      navigate(`/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="max-w-4xl">
      <nav className="mb-5 flex items-center gap-1 text-sm text-gray-500">
        <Link to="/skills" className="transition-colors hover:text-gray-300">Skill 商店</Link>
        <ChevronRight className="h-3.5 w-3.5" />
        <span className="text-gray-300">上传 Skill</span>
      </nav>

      <h1 className="text-2xl font-bold text-gray-50">上传 Skill</h1>
      <p className="mt-1 text-sm text-gray-400">
        {isLocal
          ? "上传一个 zip 包（含 SKILL.md 及相关文件）。本地模式直接落到本地目录，没有版本/归属概念。"
          : "上传一个 zip 包（含 SKILL.md 及相关文件），发布即更新到最新内容。"}
      </p>

      <div className="mt-6 space-y-6 rounded-2xl border border-gray-800 bg-gray-900 p-6">
        {/* 名称 */}
        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-200">
            名称（中文）<span className="text-red-500">*</span>
          </label>
          <input
            type="text"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="如：报销助手"
            className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2.5 text-sm text-gray-100 placeholder:text-gray-500 focus:border-blue-500 focus:outline-none"
          />
        </div>

        {/* 归属 */}
        {!isLocal && (
          <div>
            <label className="mb-1.5 block text-sm font-medium text-gray-200">归属</label>
            <select
              value={targetOrg}
              onChange={(e) => { setTargetOrg(e.target.value); setError(null); }}
              className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2.5 text-sm text-gray-100 focus:border-blue-500 focus:outline-none"
            >
              <option value="">{defaultTargetLabel}</option>
              {targetOrg === INVALID_TARGET && (
                <option value={INVALID_TARGET} disabled>所选渠道暂不可用，请重新选择归属</option>
              )}
              {authorOrgs.filter((o) => !o.is_mine).map((o) => (
                <option key={o.id} value={o.id}>{o.display_name}</option>
              ))}
            </select>
            {orgsState === "failed" && targetOrg === "" && (
              <p className="mt-1.5 text-xs text-gray-500">
                归属信息没加载出来：组织用户的 skill 会归公司管理，个人用户的在你自己名下。
              </p>
            )}
            {company && targetOrg === "" && (
              <p className="mt-1.5 text-xs text-gray-500">
                上传后归公司管理，先只有你自己能看到；要给同事用，在详情页「分享」给 Team 或全公司。
              </p>
            )}
          </div>
        )}

        {/* 内容 zip：拖拽区 */}
        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-200">
            内容 zip <span className="text-red-500">*</span>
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
              <span className="text-xs text-gray-500">支持 .zip · 包含 SKILL.md 及相关文件 · 最大 50MB</span>
            </button>
          )}
        </div>

        {error && (
          <div className="rounded-lg border border-red-500/20 bg-red-500/10 p-3 text-sm text-red-400">{error}</div>
        )}
      </div>

      {/* 取消 / 创建（card 外，右下，按 .pen） */}
      <div className="mt-6 flex justify-end gap-2">
        <Link
          to="/skills"
          className="rounded-lg border border-gray-700 px-4 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-800"
        >
          取消
        </Link>
        <button
          onClick={handleSubmit}
          disabled={!canSubmit}
          className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
        >
          {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
          {saving ? "上传中..." : "创建"}
        </button>
      </div>
    </div>
  );
}
