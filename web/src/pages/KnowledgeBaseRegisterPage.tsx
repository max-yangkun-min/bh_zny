import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  Brain,
  Check,
  Send,
  Settings2,
  Sparkles,
  Tags,
} from "lucide-react";
import { createResource, fetchTemplates } from "../api/resourceClient";
import type { TemplateInfo } from "../api/resourceTypes";
import ConfigForm from "../components/ConfigForm";

/* ------------------------------------------------------------------ */
/*  Subtype options (built from templates)                             */
/* ------------------------------------------------------------------ */

interface SubtypeOption {
  subtype: string;
  label: string;
  description: string;
  className: string;
  icon: typeof Brain;
  template: TemplateInfo;
}

const subtypeStyles: Record<string, { className: string; icon: typeof Brain }> = {
  dify: {
    className: "border-purple-500/30 bg-purple-500/10 text-purple-300",
    icon: Brain,
  },
};

function buildSubtypeOptions(templates: Record<string, TemplateInfo>): SubtypeOption[] {
  const options: SubtypeOption[] = [];
  for (const tpl of Object.values(templates)) {
    if (tpl.type !== "knowledgebase") continue;
    const style = subtypeStyles[tpl.subtype] ?? {
      className: "border-gray-500/30 bg-gray-500/10 text-gray-300",
      icon: Brain,
    };
    options.push({
      subtype: tpl.subtype,
      label: tpl.display_name,
      description: tpl.description,
      className: style.className,
      icon: style.icon,
      template: tpl,
    });
  }
  return options;
}

/* ------------------------------------------------------------------ */
/*  Steps                                                              */
/* ------------------------------------------------------------------ */

const steps = [
  { label: "选择类型", icon: Sparkles },
  { label: "基本信息", icon: Tags },
  { label: "连接配置", icon: Settings2 },
];

export default function KnowledgeBaseRegisterPage() {
  const navigate = useNavigate();

  const [subtypeOptions, setSubtypeOptions] = useState<SubtypeOption[]>([]);
  const [templatesLoading, setTemplatesLoading] = useState(true);

  const [step, setStep] = useState(0);
  const [selected, setSelected] = useState<SubtypeOption | null>(null);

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
        if (!cancelled) {
          const opts = buildSubtypeOptions(tpls);
          setSubtypeOptions(opts);
          if (opts.length === 1) {
            setSelected(opts[0]);
            setConfig({ ...opts[0].template.defaults });
          }
        }
      } catch {
        if (!cancelled) setError("无法加载知识库类型，请检查后端服务是否正常");
      } finally {
        if (!cancelled) setTemplatesLoading(false);
      }
    }
    void load();
    return () => { cancelled = true; };
  }, []);

  function selectSubtype(opt: SubtypeOption) {
    setSelected(opt);
    setConfig({ ...opt.template.defaults });
  }

  function canNext(): boolean {
    if (step === 0) return !!selected;
    if (step === 1) return name.trim() !== "";
    if (step === 2) {
      // 连接配置：所有 required 字段都必须有非空值，避免空 config 提交
      if (!selected) return false;
      for (const field of selected.template.fields) {
        if (!field.required) continue;
        const v = config[field.key];
        if (v === undefined || v === null || (typeof v === "string" && v.trim() === "")) {
          return false;
        }
      }
      return true;
    }
    return true;
  }

  function goNext() {
    if (!canNext()) return;
    setStep((s) => Math.min(s + 1, 2));
  }

  function goBack() {
    setStep((s) => Math.max(s - 1, 0));
  }

  async function handleSubmit() {
    if (!selected || !name.trim()) return;
    if (!canNext()) return; // 双保险：disabled 之外再 guard 一次防绕过
    setSubmitting(true);
    setError(null);

    try {
      const tags = tagsInput.split(",").map((t) => t.trim()).filter(Boolean);
      const created = await createResource({
        type: "knowledgebase",
        subtype: selected.subtype,
        name: name.trim(),
        description: description.trim(),
        tags,
        config,
      });
      navigate(`/knowledge-bases/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  const inputClass =
    "w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none";

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link to="/knowledge-bases" className="inline-flex items-center gap-1 transition-colors hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" />
          <span>返回知识库列表</span>
        </Link>
      </div>

      <div>
        <div className="inline-flex items-center gap-2 rounded-full border border-purple-500/20 bg-purple-500/10 px-3 py-1 text-sm text-purple-300">
          <Brain className="h-4 w-4" />
          <span>注册知识库</span>
        </div>
        <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50">
          注册知识库
        </h1>
        <p className="mt-3 text-base text-gray-400">
          选择知识库类型并填写连接信息
        </p>
      </div>

      {/* Step indicator */}
      <div className="flex items-center gap-3">
        {steps.map((s, i) => {
          const StepIcon = s.icon;
          const isActive = i === step;
          const isDone = i < step;
          return (
            <div key={i} className="flex items-center gap-3">
              {i > 0 && (
                <div className={`h-px w-8 ${isDone ? "bg-indigo-500" : "bg-gray-800"}`} />
              )}
              <button
                type="button"
                onClick={() => { if (i <= step) setStep(i); }}
                className={`flex items-center gap-2 rounded-full px-4 py-2 text-sm font-medium transition-colors ${
                  isActive
                    ? "bg-indigo-600 text-white"
                    : isDone
                      ? "bg-indigo-500/20 text-indigo-300"
                      : "bg-gray-900 text-gray-500 border border-gray-800"
                }`}
              >
                {isDone ? <Check className="h-4 w-4" /> : <StepIcon className="h-4 w-4" />}
                <span>{s.label}</span>
              </button>
            </div>
          );
        })}
      </div>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      {/* Step 1: Choose subtype */}
      {step === 0 && templatesLoading && (
        <div className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="grid gap-4 md:grid-cols-2">
            {[1, 2].map((i) => (
              <div key={i} className="rounded-2xl border border-gray-800 bg-gray-950 p-5">
                <div className="h-5 w-24 animate-pulse rounded bg-gray-800" />
                <div className="mt-2 h-3 w-40 animate-pulse rounded bg-gray-800" />
              </div>
            ))}
          </div>
        </div>
      )}
      {step === 0 && !templatesLoading && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Sparkles className="h-4 w-4 text-indigo-300" />
            <span>知识库类型</span>
          </div>
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            {subtypeOptions.map((opt) => {
              const Icon = opt.icon;
              const isSelected = selected?.subtype === opt.subtype;
              return (
                <button
                  key={opt.subtype}
                  type="button"
                  onClick={() => selectSubtype(opt)}
                  className={`rounded-2xl border p-5 text-left transition-colors ${
                    isSelected
                      ? opt.className
                      : "border-gray-800 bg-gray-950 text-gray-300 hover:border-gray-700"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className={`flex h-11 w-11 items-center justify-center rounded-xl border ${isSelected ? "border-current/40 bg-black/10" : "border-gray-800 bg-gray-900"}`}>
                      <Icon className="h-5 w-5" />
                    </div>
                    <div>
                      <p className="text-lg font-semibold">{opt.label}</p>
                      <p className={`mt-1 text-sm ${isSelected ? "opacity-80" : "text-gray-500"}`}>
                        {opt.description}
                      </p>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
          <div className="mt-6 flex justify-end">
            <button
              type="button"
              onClick={goNext}
              disabled={!canNext()}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <span>下一步</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </section>
      )}

      {/* Step 2: Basic info */}
      {step === 1 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6 space-y-5">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Tags className="h-4 w-4 text-indigo-300" />
            <span>基本信息</span>
          </div>

          <div className="grid gap-5 md:grid-cols-2">
            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">
                名称 <span className="text-red-400">*</span>
              </label>
              <input type="text" value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：产品文档知识库" className={inputClass} />
            </div>
            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">描述</label>
              <textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={3} placeholder="说明该知识库的用途和覆盖范围" className={inputClass} />
            </div>
            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">标签</label>
              <input type="text" value={tagsInput} onChange={(e) => setTagsInput(e.target.value)} placeholder="knowledge, dify, product" className={inputClass} />
              <p className="mt-2 text-xs text-gray-500">使用逗号分隔多个标签</p>
            </div>
          </div>

          <div className="flex items-center justify-between border-t border-gray-800 pt-5">
            <button type="button" onClick={goBack} className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-900">
              <ArrowLeft className="h-4 w-4" />
              <span>上一步</span>
            </button>
            <button type="button" onClick={goNext} disabled={!canNext()} className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60">
              <span>下一步</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </section>
      )}

      {/* Step 3: Connection config */}
      {step === 2 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6 space-y-5">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Settings2 className="h-4 w-4 text-indigo-300" />
            <span>连接配置 — {selected?.label}</span>
          </div>

          {selected?.template.fields ? (
            <ConfigForm fields={selected.template.fields} values={config} onChange={setConfig} />
          ) : (
            <p className="text-sm text-gray-500">未找到配置模板</p>
          )}

          <div className="flex items-center justify-between border-t border-gray-800 pt-5">
            <button type="button" onClick={goBack} className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-900">
              <ArrowLeft className="h-4 w-4" />
              <span>上一步</span>
            </button>
            <button type="button" onClick={handleSubmit} disabled={submitting || !canNext()} className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60">
              <Send className="h-4 w-4" />
              <span>{submitting ? "注册中..." : "注册知识库"}</span>
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
