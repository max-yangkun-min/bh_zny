import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  Database,
  FileText,
  Mail,
  MessageSquare,
  Settings2,
  Tags,
} from "lucide-react";
import { fetchDataSource, updateDataSource } from "../api/resourceClient";
import { getTemplate } from "../api/templates";
import ConfigForm from "../components/ConfigForm";
import type { ResourceItem } from "../api/resourceTypes";

/* ------------------------------------------------------------------ */
/*  Labels                                                             */
/* ------------------------------------------------------------------ */

const subtypeLabels: Record<string, string> = {
  db: "数据库",
  file: "文件存储",
  email: "邮箱",
  mq: "消息队列",
};

const driverLabels: Record<string, string> = {
  mysql: "MySQL",
  postgresql: "PostgreSQL",
  redis: "Redis",
  mongodb: "MongoDB",
  doris: "Doris",
  clickhouse: "ClickHouse",
  hive: "Hive",
  elasticsearch: "Elasticsearch",
  s3: "S3",
  ftp: "FTP",
  hdfs: "HDFS",
  local: "Local",
  imap: "IMAP",
  pop3: "POP3",
  kafka: "Kafka",
  rabbitmq: "RabbitMQ",
  rocketmq: "RocketMQ",
};

const subtypeIcons: Record<string, typeof Database> = {
  db: Database,
  file: FileText,
  email: Mail,
  mq: MessageSquare,
};

const subtypeStyles: Record<string, string> = {
  db: "bg-blue-500/15 text-blue-300 border-blue-500/30",
  file: "bg-orange-500/15 text-orange-300 border-orange-500/30",
  email: "bg-green-500/15 text-green-300 border-green-500/30",
  mq: "bg-purple-500/15 text-purple-300 border-purple-500/30",
};

/* ------------------------------------------------------------------ */
/*  Steps                                                              */
/* ------------------------------------------------------------------ */

const steps = [
  { label: "基本信息", icon: Tags },
  { label: "连接配置", icon: Settings2 },
];

/* ------------------------------------------------------------------ */
/*  Helpers                                                            */
/* ------------------------------------------------------------------ */

/** Convert array config values to comma-separated strings for editing */
function configToEditable(config: Record<string, unknown>): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const [key, val] of Object.entries(config)) {
    if (Array.isArray(val)) {
      result[key] = val.join(", ");
    } else {
      result[key] = val;
    }
  }
  return result;
}

/* ------------------------------------------------------------------ */
/*  Component                                                          */
/* ------------------------------------------------------------------ */

export default function DataSourceEditPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();

  const [dataSource, setDataSource] = useState<ResourceItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // wizard
  const [step, setStep] = useState(0);

  // form
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [config, setConfig] = useState<Record<string, unknown>>({});

  const [saving, setSaving] = useState(false);

  /* ---- Load existing data ---- */

  useEffect(() => {
    let cancelled = false;

    async function load() {
      const dsId = Number(id);
      if (!Number.isInteger(dsId)) {
        setError("无效的数据源 ID");
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);

      try {
        const detail = await fetchDataSource(dsId);
        if (cancelled) return;
        setDataSource(detail);
        setName(detail.name);
        setDescription(detail.description);
        setTagsInput(detail.tags.join(", "));
        setConfig(configToEditable(detail.config));
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载数据源详情失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => { cancelled = true; };
  }, [id]);

  /* ---- Wizard navigation ---- */

  function canNext(): boolean {
    if (step === 0) return name.trim() !== "";
    return true;
  }

  function goNext() {
    if (!canNext()) return;
    setStep((s) => Math.min(s + 1, 1));
  }

  function goBack() {
    setStep((s) => Math.max(s - 1, 0));
  }

  /* ---- Save ---- */

  async function handleSave() {
    if (!dataSource || !name.trim()) return;
    setSaving(true);
    setError(null);

    try {
      const tags = tagsInput
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);

      await updateDataSource(dataSource.id, {
        name: name.trim(),
        description: description.trim(),
        tags,
        config: { ...config },
      });
      navigate(`/data-sources/${dataSource.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
      setSaving(false);
    }
  }

  /* ---- Template fields ---- */

  function getConfigFields() {
    if (!dataSource || !dataSource.driver) return null;
    const tpl = getTemplate(dataSource.subtype, dataSource.driver);
    if (tpl) return tpl.fields;
    return null;
  }

  /* ---- Loading ---- */

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-5 w-28 animate-pulse rounded bg-gray-800" />
        <div className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="h-8 w-52 animate-pulse rounded bg-gray-800" />
          <div className="mt-4 h-5 w-32 animate-pulse rounded bg-gray-800" />
        </div>
      </div>
    );
  }

  /* ---- Error only ---- */

  if (error && !dataSource) {
    return (
      <div className="rounded-3xl border border-red-800 bg-red-950/30 px-6 py-16 text-center">
        <p className="text-lg text-red-200">{error}</p>
        <Link
          to="/data-sources"
          className="mt-5 inline-flex items-center gap-2 rounded-xl bg-gray-800 px-4 py-2 text-sm text-gray-200 transition-colors hover:bg-gray-700"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>返回列表</span>
        </Link>
      </div>
    );
  }

  if (!dataSource) return null;

  const Icon = subtypeIcons[dataSource.subtype] ?? Database;
  const stLabel = subtypeLabels[dataSource.subtype] ?? dataSource.subtype;
  const stClass = subtypeStyles[dataSource.subtype] ?? "bg-gray-500/15 text-gray-300 border-gray-500/30";
  const drLabel = dataSource.driver ? (driverLabels[dataSource.driver] ?? dataSource.driver) : null;
  const configFields = getConfigFields();

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {/* Breadcrumb */}
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link
          to={`/data-sources/${dataSource.id}`}
          className="inline-flex items-center gap-1 transition-colors hover:text-gray-200"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>返回详情</span>
        </Link>
      </div>

      {/* Title + badges */}
      <div>
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-100">
            <Icon className="h-5 w-5" />
          </div>
          <h1 className="text-4xl font-extrabold tracking-tight text-gray-50">
            编辑数据源
          </h1>
          <span className={`rounded-full border px-3 py-1 text-sm font-medium ${stClass}`}>
            {stLabel}
          </span>
          {drLabel && (
            <span className="rounded-full border border-gray-700 bg-gray-950 px-3 py-1 text-sm font-medium text-gray-300">
              {drLabel}
            </span>
          )}
        </div>
        <p className="mt-3 text-base text-gray-400">
          修改数据源的基本信息和连接配置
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

      {/* Error banner */}
      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      {/* Step 1: Basic info */}
      {step === 0 && (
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

          <div className="flex justify-end border-t border-gray-800 pt-5">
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

      {/* Step 2: Connection config */}
      {step === 1 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6 space-y-5">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Settings2 className="h-4 w-4 text-indigo-300" />
            <span>连接配置</span>
          </div>

          {configFields ? (
            <ConfigForm fields={configFields} values={config} onChange={setConfig} />
          ) : (
            /* Fallback: render fields from existing config */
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
              onClick={handleSave}
              disabled={saving}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Check className="h-4 w-4" />
              <span>{saving ? "保存中..." : "保存修改"}</span>
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
