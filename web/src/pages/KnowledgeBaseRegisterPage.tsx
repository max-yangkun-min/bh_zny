import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, PlugZap, Save, Settings, Tags } from "lucide-react";
import { createResource, fetchTemplates, testResource } from "../api/resourceClient";
import type { TemplateInfo } from "../api/resourceTypes";
import ConfigForm from "../components/ConfigForm";

export default function KnowledgeBaseRegisterPage() {
  const navigate = useNavigate();
  const [template, setTemplate] = useState<TemplateInfo | null>(null);
  const [templatesLoading, setTemplatesLoading] = useState(true);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const tpls = await fetchTemplates();
        // 知识库只有 Dify 一种 subtype——直接取它，无需选类型那一步。
        const dify = Object.values(tpls).find((t) => t.type === "knowledgebase");
        if (!cancelled && dify) {
          setTemplate(dify);
          setConfig({ ...dify.defaults });
        }
      } catch {
        if (!cancelled) setError("无法加载知识库模板，请检查后端服务是否正常");
      } finally {
        if (!cancelled) setTemplatesLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  function requiredOk(): boolean {
    if (!name.trim() || !template) return false;
    for (const f of template.fields) {
      if (!f.required) continue;
      const v = config[f.key];
      if (v === undefined || v === null || (typeof v === "string" && v.trim() === "")) return false;
    }
    return true;
  }

  // 保存 = 创建后跳详情；测试连接 = 创建后立即测一次再跳详情（详情页展示结果）。
  // 测连接需要 resource id，资源未落库前没有 id，所以这里走「先存再测」。
  async function submit(runTest: boolean) {
    if (!template || !requiredOk()) return;
    setSubmitting(true);
    setError(null);
    try {
      const tags = tagsInput.split(",").map((t) => t.trim()).filter(Boolean);
      const created = await createResource({
        type: "knowledgebase",
        subtype: template.subtype,
        name: name.trim(),
        description: description.trim(),
        tags,
        config,
      });
      if (runTest) {
        await testResource({ id: created.id }).catch(() => {});
      }
      navigate(`/knowledge-bases/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
      setSubmitting(false);
    }
  }

  const inputClass =
    "w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2.5 text-sm text-gray-100 placeholder:text-gray-500 focus:border-blue-500 focus:outline-none";
  const ok = requiredOk();

  return (
    <div className="max-w-4xl space-y-5">
      <Link to="/knowledge-bases" className="inline-flex items-center gap-1 text-sm text-gray-500 transition-colors hover:text-gray-300">
        <ArrowLeft className="h-4 w-4" />
        <span>返回知识库列表</span>
      </Link>

      <div>
        <h1 className="text-2xl font-bold text-gray-50">新建知识库</h1>
        <p className="mt-1 text-sm text-gray-400">接入 Dify 知识库，填写连接信息后即可被 Skill 检索引用。</p>
      </div>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">{error}</div>
      )}

      {/* 基本信息 */}
      <section className="space-y-4 rounded-2xl border border-gray-800 bg-gray-900 p-5">
        <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
          <Tags className="h-4 w-4 text-blue-500" />
          <span>基本信息</span>
        </div>
        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-200">
            名称 <span className="text-red-500">*</span>
          </label>
          <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：产品手册知识库" className={inputClass} />
        </div>
        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-200">描述</label>
          <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="一句话说明这个知识库的用途" className={inputClass} />
        </div>
        <div>
          <label className="mb-1.5 block text-sm font-medium text-gray-200">标签</label>
          <input type="text" value={tagsInput} onChange={(e) => setTagsInput(e.target.value)} placeholder="用逗号分隔多个标签" className={inputClass} />
        </div>
      </section>

      {/* Dify 配置 */}
      <section className="space-y-4 rounded-2xl border border-gray-800 bg-gray-900 p-5">
        <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
          <Settings className="h-4 w-4 text-blue-500" />
          <span>Dify 配置</span>
        </div>
        {templatesLoading ? (
          <div className="space-y-3">
            <div className="h-10 animate-pulse rounded-lg bg-gray-800" />
            <div className="h-10 animate-pulse rounded-lg bg-gray-800" />
          </div>
        ) : template ? (
          <ConfigForm fields={template.fields} values={config} onChange={setConfig} />
        ) : (
          <p className="text-sm text-gray-500">未找到 Dify 配置模板</p>
        )}
      </section>

      {/* 测试连接 / 保存 */}
      <div className="flex justify-end gap-2">
        <button
          type="button"
          onClick={() => submit(true)}
          disabled={!ok || submitting}
          className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-4 py-2 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-800 disabled:opacity-50"
        >
          <PlugZap className="h-4 w-4" />
          <span>测试连接</span>
        </button>
        <button
          type="button"
          onClick={() => submit(false)}
          disabled={!ok || submitting}
          className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
        >
          <Save className="h-4 w-4" />
          <span>{submitting ? "保存中..." : "保存"}</span>
        </button>
      </div>
    </div>
  );
}
