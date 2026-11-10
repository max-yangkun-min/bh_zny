import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, ArrowRight, Bot, Check, Network, PlugZap, Save, Settings, Tags } from "lucide-react";
import { createResource, testResource } from "../api/resourceClient";
import ConfigForm from "../components/ConfigForm";
import { RESOURCE_TEMPLATES } from "../data/resourceTemplates";

const options = [
  { subtype: "dify", label: "Dify 应用", description: "用 API 地址和密钥接入已发布的 Dify 应用。", icon: Bot },
  { subtype: "a2a", label: "A2A 智能体", description: RESOURCE_TEMPLATES["agent:a2a"].description, icon: Network },
] as const;

export default function AgentRegisterPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState(1);
  const [option, setOption] = useState<(typeof options)[number]>(options[0]);
  const template = RESOURCE_TEMPLATES[`agent:${option.subtype}`];
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [config, setConfig] = useState<Record<string, unknown>>(template.defaults);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function requiredOk(): boolean {
    if (!name.trim()) return false;
    for (const f of template.fields) {
      if (!f.required) continue;
      const v = config[f.key];
      if (v === undefined || v === null || (typeof v === "string" && v.trim() === "")) return false;
    }
    return true;
  }

  async function submit(runTest: boolean) {
    if (!requiredOk()) return;
    setSubmitting(true);
    setError(null);
    try {
      const tags = tagsInput.split(",").map((t) => t.trim()).filter(Boolean);
      const created = await createResource({
        type: "agent",
        subtype: template.subtype,
        name: name.trim(),
        description: description.trim(),
        tags,
        config,
      });
      if (runTest) {
        await testResource({ id: created.id }).catch(() => {});
      }
      navigate(`/agents/${created.id}`);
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
      <Link to="/agents" className="inline-flex items-center gap-1 text-sm text-gray-500 transition-colors hover:text-gray-300">
        <ArrowLeft className="h-4 w-4" />
        <span>返回智能体列表</span>
      </Link>

      <div>
        <h1 className="text-2xl font-bold text-gray-50">新建智能体</h1>
        <p className="mt-1 text-sm text-gray-400">选择接入方式，填写并保存智能体的连接信息。</p>
      </div>

      <ol className="flex items-center gap-3" aria-label="新建步骤">
        {["选择接入方式", "填写配置"].map((label, index) => (
          <li key={label} aria-current={step === index + 1 ? "step" : undefined} className="flex items-center gap-3">
            {index > 0 && <span className="h-px w-8 bg-gray-700" />}
            <span className={`flex h-7 w-7 items-center justify-center rounded-full text-sm font-semibold ${
              step === index + 1 ? "bg-blue-600 text-white" : "bg-gray-800 text-gray-500"
            }`}>{index + 1}</span>
            <span className={`text-sm font-medium ${step === index + 1 ? "text-gray-100" : "text-gray-500"}`}>{label}</span>
          </li>
        ))}
      </ol>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">{error}</div>
      )}

      {step === 1 ? (
        <>
          <section className="rounded-2xl border border-gray-800 bg-gray-900 p-6">
            <h2 className="mb-4 text-sm font-medium text-gray-200">接入方式</h2>
            <div className="grid gap-4 md:grid-cols-2">
              {options.map((entry) => {
                const selected = entry === option;
                const Icon = entry.icon;
                return (
                  <button
                    key={entry.subtype}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => {
                      if (selected) return;
                      setOption(entry);
                      setConfig(RESOURCE_TEMPLATES[`agent:${entry.subtype}`].defaults);
                    }}
                    className={`relative flex items-center gap-3 rounded-2xl border p-5 pr-10 text-left transition-colors ${
                      selected ? "border-blue-500 bg-blue-500/10" : "border-gray-800 bg-gray-950 hover:border-gray-700"
                    }`}
                  >
                    <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${
                      selected ? "bg-blue-500/20 text-blue-300" : "bg-gray-900 text-gray-400"
                    }`}><Icon className="h-5 w-5" /></span>
                    <span>
                      <span className="block font-semibold text-gray-50">{entry.label}</span>
                      <span className="mt-1 block text-sm text-gray-400">{entry.description}</span>
                    </span>
                    {selected && <Check className="absolute right-4 top-4 h-5 w-5 text-blue-400" />}
                  </button>
                );
              })}
            </div>
          </section>
          <div className="flex justify-end">
            <button type="button" onClick={() => setStep(2)} className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-blue-700">
              下一步 <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </>
      ) : (
        <div className="space-y-5">
          <section className="space-y-4 rounded-2xl border border-gray-800 bg-gray-900 p-5">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Tags className="h-4 w-4 text-blue-500" />
              <span>基本信息</span>
            </div>
            <div>
              <label className="mb-1.5 block text-sm font-medium text-gray-200">
                名称 <span className="text-red-500">*</span>
              </label>
              <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：客服助手" className={inputClass} />
            </div>
            <div>
              <label className="mb-1.5 block text-sm font-medium text-gray-200">描述</label>
              <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="一句话说明这个智能体的用途" className={inputClass} />
            </div>
            <div>
              <label className="mb-1.5 block text-sm font-medium text-gray-200">标签</label>
              <input type="text" value={tagsInput} onChange={(e) => setTagsInput(e.target.value)} placeholder="用逗号分隔多个标签" className={inputClass} />
            </div>
          </section>

          <section className="space-y-4 rounded-2xl border border-gray-800 bg-gray-900 p-5">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Settings className="h-4 w-4 text-blue-500" />
              <span>{option.label}连接配置</span>
            </div>
            <ConfigForm fields={template.fields} values={config} onChange={setConfig} />
            {option.subtype === "a2a" && (
              <p className="text-xs text-gray-500">支持 A2A 0.3 / 1.0 的 JSON-RPC 接口，调用地址需与 Agent Card 同源。保存后可在详情页测试。</p>
            )}
          </section>

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => { setStep(1); setError(null); }}
              disabled={submitting}
              className="mr-auto rounded-lg border border-gray-700 px-4 py-2 text-sm font-medium text-gray-300 hover:bg-gray-800 disabled:opacity-50"
            >
              上一步
            </button>
            {option.subtype === "dify" && <button
              type="button"
              onClick={() => submit(true)}
              disabled={!ok || submitting}
              className="inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-4 py-2 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-800 disabled:opacity-50"
            >
              <PlugZap className="h-4 w-4" />
              <span>保存并测试</span>
            </button>}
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
      )}
    </div>
  );
}
