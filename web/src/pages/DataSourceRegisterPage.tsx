import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Database,
  FileText,
  Mail,
  MessageSquare,
  Settings2,
  Sparkles,
  Tags,
} from "lucide-react";
import { createResource, fetchTemplates } from "../api/resourceClient";
import type { TemplateInfo } from "../api/resourceTypes";
import ConfigForm from "../components/ConfigForm";

/* ------------------------------------------------------------------ */
/*  Driver groups (built from templates)                               */
/* ------------------------------------------------------------------ */

interface DriverOption {
  value: string;
  label: string;
  description: string;
  className: string;
  template: TemplateInfo;
}

interface DriverGroup {
  subtype: string;
  label: string;
  icon: typeof Database;
  drivers: DriverOption[];
}

const subtypeLabels: Record<string, string> = {
  db: "数据库",
  file: "文件存储",
  email: "邮箱",
  mq: "消息队列",
};

const subtypeIcons: Record<string, typeof Database> = {
  db: Database,
  file: FileText,
  email: Mail,
  mq: MessageSquare,
};

const subtypeDriverStyles: Record<string, string> = {
  db: "border-blue-500/30 bg-blue-500/10 text-blue-300",
  file: "border-orange-500/30 bg-orange-500/10 text-orange-300",
  email: "border-green-500/30 bg-green-500/10 text-green-300",
  mq: "border-purple-500/30 bg-purple-500/10 text-purple-300",
};

function buildDriverGroups(templates: Record<string, TemplateInfo>): DriverGroup[] {
  const groupMap: Record<string, DriverOption[]> = {};

  for (const tpl of Object.values(templates)) {
    if (tpl.type !== "datasource") continue;
    const st = tpl.subtype;
    if (!groupMap[st]) groupMap[st] = [];
    groupMap[st].push({
      value: tpl.driver ?? st,
      label: tpl.display_name,
      description: tpl.description,
      className: subtypeDriverStyles[st] ?? "border-gray-500/30 bg-gray-500/10 text-gray-300",
      template: tpl,
    });
  }

  const order = ["db", "file", "email", "mq"];
  const groups: DriverGroup[] = [];
  for (const st of order) {
    if (groupMap[st]) {
      groups.push({
        subtype: st,
        label: subtypeLabels[st] ?? st,
        icon: subtypeIcons[st] ?? Database,
        drivers: groupMap[st],
      });
      delete groupMap[st];
    }
  }
  // append any remaining subtypes
  for (const [st, drivers] of Object.entries(groupMap)) {
    groups.push({
      subtype: st,
      label: subtypeLabels[st] ?? st,
      icon: subtypeIcons[st] ?? Database,
      drivers,
    });
  }
  return groups;
}

/* ------------------------------------------------------------------ */
/*  Steps                                                              */
/* ------------------------------------------------------------------ */

const steps = [
  { label: "选择驱动", icon: Sparkles },
  { label: "基本信息", icon: Tags },
  { label: "连接配置", icon: Settings2 },
];

export default function DataSourceRegisterPage() {
  const navigate = useNavigate();

  // templates
  const [driverGroups, setDriverGroups] = useState<DriverGroup[]>([]);
  const [templatesLoading, setTemplatesLoading] = useState(true);

  // wizard
  const [step, setStep] = useState(0);

  // step 1
  const [selectedGroup, setSelectedGroup] = useState<DriverGroup | null>(null);
  const [selectedDriverOption, setSelectedDriverOption] = useState<DriverOption | null>(null);
  const [driver, setDriver] = useState("");

  // step 2
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");

  // step 3
  const [config, setConfig] = useState<Record<string, unknown>>({});

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const tpls = await fetchTemplates();
        if (!cancelled) setDriverGroups(buildDriverGroups(tpls));
      } catch {
        // silently fall back to empty groups
      } finally {
        if (!cancelled) setTemplatesLoading(false);
      }
    }
    void load();
    return () => { cancelled = true; };
  }, []);

  /* ---- helpers ---- */

  function selectDriver(group: DriverGroup, driverValue: string) {
    setSelectedGroup(group);
    setDriver(driverValue);

    const opt = group.drivers.find((d) => d.value === driverValue) ?? null;
    setSelectedDriverOption(opt);

    // load template defaults
    if (opt?.template) {
      setConfig({ ...opt.template.defaults });
    } else {
      setConfig({});
    }
  }

  function canNext(): boolean {
    if (step === 0) return !!driver && !!selectedGroup;
    if (step === 1) return name.trim() !== "";
    if (step === 2) {
      // 连接配置：所有 required 字段都必须有非空值，避免提交空 config
      // 让 backend 持久化一个不可用的资源（codex P2）。
      const tmpl = selectedGroup?.drivers.find((d) => d.value === driver)?.template;
      if (!tmpl) return false;
      for (const field of tmpl.fields) {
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
    if (!selectedGroup || !driver || !name.trim()) return;
    if (!canNext()) return; // 双保险：disabled 之外再 guard 一次防绕过
    setSubmitting(true);
    setError(null);

    try {
      const tags = tagsInput
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);

      // convert array-like string fields to arrays for API
      const finalConfig = { ...config };

      const created = await createResource({
        type: "datasource",
        subtype: selectedGroup.subtype,
        driver,
        name: name.trim(),
        description: description.trim(),
        tags,
        config: finalConfig,
      });
      navigate(`/data-sources/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  /* ---- get template fields ---- */

  const configFields = selectedDriverOption?.template?.fields ?? null;

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {/* Breadcrumb */}
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link to="/data-sources" className="inline-flex items-center gap-1 transition-colors hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" />
          <span>返回数据源列表</span>
        </Link>
      </div>

      {/* Title */}
      <div>
        <h1 className="text-4xl font-extrabold tracking-tight text-gray-50">
          新建数据源
        </h1>
        <p className="mt-3 text-base text-gray-400">
          通过向导完成数据源的注册与配置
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
              <div className={`flex items-center gap-2 rounded-full px-4 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? "bg-indigo-600 text-white"
                  : isDone
                    ? "bg-indigo-500/20 text-indigo-300"
                    : "bg-gray-900 text-gray-500 border border-gray-800"
              }`}>
                {isDone ? <Check className="h-4 w-4" /> : <StepIcon className="h-4 w-4" />}
                <span>{s.label}</span>
              </div>
            </div>
          );
        })}
      </div>

      {/* Error */}
      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      {/* Step 1: Choose driver */}
      {step === 0 && templatesLoading && (
        <div className="space-y-6">
          {[1, 2].map((i) => (
            <div key={i} className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
              <div className="h-5 w-20 animate-pulse rounded bg-gray-800" />
              <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {[1, 2, 3, 4].map((j) => (
                  <div key={j} className="rounded-2xl border border-gray-800 bg-gray-950 p-4">
                    <div className="h-4 w-24 animate-pulse rounded bg-gray-800" />
                    <div className="mt-2 h-3 w-32 animate-pulse rounded bg-gray-800" />
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
      {step === 0 && !templatesLoading && (
        <section className="space-y-6">
          {driverGroups.map((group) => {
            const GroupIcon = group.icon;
            return (
              <div key={group.subtype} className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
                <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                  <GroupIcon className="h-4 w-4 text-indigo-300" />
                  <span>{group.label}</span>
                </div>
                <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  {group.drivers.map((d) => {
                    const selected = driver === d.value && selectedGroup?.subtype === group.subtype;
                    return (
                      <button
                        key={d.value}
                        type="button"
                        onClick={() => selectDriver(group, d.value)}
                        className={`rounded-2xl border p-4 text-left transition-colors ${
                          selected
                            ? d.className
                            : "border-gray-800 bg-gray-950 text-gray-300 hover:border-gray-700"
                        }`}
                      >
                        <p className="text-sm font-semibold">{d.label}</p>
                        <p className={`mt-1 text-xs ${selected ? "opacity-80" : "text-gray-500"}`}>
                          {d.description}
                        </p>
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}

          <div className="flex justify-end">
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
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：生产环境 MySQL"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">描述</label>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={4}
                placeholder="说明该数据源的用途和范围"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">标签</label>
              <input
                type="text"
                value={tagsInput}
                onChange={(e) => setTagsInput(e.target.value)}
                placeholder="production, mysql, orders"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
              <p className="mt-2 text-xs text-gray-500">使用逗号分隔多个标签</p>
            </div>
          </div>

          <div className="flex items-center justify-between border-t border-gray-800 pt-5">
            <button
              type="button"
              onClick={goBack}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-900"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>上一步</span>
            </button>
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

      {/* Step 3: Connection config */}
      {step === 2 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6 space-y-5">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Settings2 className="h-4 w-4 text-indigo-300" />
            <span>连接配置 — {selectedGroup?.label} / {driverGroups.flatMap((g) => g.drivers).find((d) => d.value === driver)?.label ?? driver}</span>
          </div>

          {configFields ? (
            <ConfigForm fields={configFields} values={config} onChange={setConfig} />
          ) : (
            /* Fallback: render fields from fallbackDefaults */
            <div className="grid gap-5 md:grid-cols-2">
              {Object.entries(config).map(([key, val]) => {
                if (typeof val === "boolean") {
                  return (
                    <label key={key} className="flex items-center gap-3 md:col-span-1">
                      <input
                        type="checkbox"
                        checked={val}
                        onChange={(e) => setConfig({ ...config, [key]: e.target.checked })}
                        className="h-4 w-4 accent-indigo-500"
                      />
                      <span className="text-sm text-gray-300">{key}</span>
                    </label>
                  );
                }
                const isSecret = /password|secret|token|api_key/i.test(key);
                return (
                  <div key={key} className="md:col-span-1">
                    <label className="mb-2 block text-sm font-medium text-gray-300">{key}</label>
                    <input
                      type={isSecret ? "password" : typeof val === "number" ? "number" : "text"}
                      value={String(val ?? "")}
                      onChange={(e) =>
                        setConfig({
                          ...config,
                          [key]: typeof val === "number" ? Number(e.target.value) || 0 : e.target.value,
                        })
                      }
                      className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                    />
                  </div>
                );
              })}
            </div>
          )}

          <div className="flex items-center justify-between border-t border-gray-800 pt-5">
            <button
              type="button"
              onClick={goBack}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-900"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>上一步</span>
            </button>
            <button
              type="button"
              onClick={handleSubmit}
              disabled={submitting || !canNext()}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Check className="h-4 w-4" />
              <span>{submitting ? "注册中..." : "注册数据源"}</span>
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
