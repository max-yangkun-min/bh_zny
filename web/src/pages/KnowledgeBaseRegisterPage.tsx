import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, Brain, Send } from "lucide-react";
import { createResource, fetchTemplate } from "../api/resourceClient";
import type { TemplateInfo } from "../api/resourceTypes";
import ConfigForm from "../components/ConfigForm";

export default function KnowledgeBaseRegisterPage() {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [template, setTemplate] = useState<TemplateInfo | null>(null);
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function loadTemplate() {
      try {
        const tmpl = await fetchTemplate("knowledgebase", "dify");
        if (!cancelled) {
          setTemplate(tmpl);
          setConfig({ ...tmpl.defaults });
        }
      } catch {
        // template not available — fallback to raw JSON
      }
    }
    void loadTemplate();
    return () => { cancelled = true; };
  }, []);

  const isValid = name.trim() !== "";

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isValid || submitting) return;

    setSubmitting(true);
    setError(null);

    try {
      const tags = tagsInput
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);

      const result = await createResource({
        type: "knowledgebase",
        subtype: "dify",
        name: name.trim(),
        description: description.trim(),
        tags,
        config,
      });
      navigate(`/knowledge-bases/${result.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <Link
        to="/knowledge-bases"
        className="flex items-center gap-2 text-sm text-gray-500 transition-colors hover:text-gray-200"
      >
        <ArrowLeft className="h-4 w-4" />
        <span>返回知识库列表</span>
      </Link>

      <div>
        <div className="inline-flex items-center gap-2 rounded-full border border-purple-500/20 bg-purple-500/10 px-3 py-1 text-sm text-purple-300">
          <Brain className="h-4 w-4" />
          <span>注册知识库</span>
        </div>
        <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50">
          注册知识库
        </h1>
        <p className="mt-3 text-base text-gray-400">
          填写知识库连接信息，当前支持 Dify 知识库。
        </p>
      </div>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-6">
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Send className="h-4 w-4 text-indigo-300" />
            <span>基本信息</span>
          </div>

          <div className="mt-5 grid gap-5 md:grid-cols-2">
            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">
                名称 <span className="ml-1 text-red-400">*</span>
              </label>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：产品文档知识库"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">标签</label>
              <input
                type="text"
                value={tagsInput}
                onChange={(e) => setTagsInput(e.target.value)}
                placeholder="knowledge, dify, product"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
              <p className="mt-2 text-xs text-gray-500">使用逗号分隔多个标签</p>
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">描述</label>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={3}
                placeholder="说明该知识库的用途和覆盖范围"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>
        </section>

        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Brain className="h-4 w-4 text-purple-300" />
            <span>Dify 连接配置</span>
          </div>

          <div className="mt-5">
            {template ? (
              <ConfigForm
                fields={template.fields}
                values={config}
                onChange={setConfig}
              />
            ) : (
              <p className="text-sm text-gray-500">未找到 Dify 配置模板</p>
            )}
          </div>
        </section>

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-end">
          <button
            type="submit"
            disabled={!isValid || submitting}
            className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <Send className="h-4 w-4" />
            <span>{submitting ? "注册中..." : "注册知识库"}</span>
          </button>
        </div>
      </form>
    </div>
  );
}
