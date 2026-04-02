import { useState } from "react";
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
import { createDataSource } from "../api/resourceClient";
import { getTemplate } from "../api/templates";
import ConfigForm from "../components/ConfigForm";

/* ------------------------------------------------------------------ */
/*  Driver groups                                                      */
/* ------------------------------------------------------------------ */

interface DriverOption {
  value: string;
  label: string;
  description: string;
  className: string;
}

interface DriverGroup {
  subtype: string;
  label: string;
  icon: typeof Database;
  drivers: DriverOption[];
}

const driverGroups: DriverGroup[] = [
  {
    subtype: "db",
    label: "数据库",
    icon: Database,
    drivers: [
      { value: "mysql", label: "MySQL", description: "流行的开源关系型数据库", className: "border-blue-500/30 bg-blue-500/10 text-blue-300" },
      { value: "postgresql", label: "PostgreSQL", description: "功能强大的开源关系型数据库", className: "border-blue-500/30 bg-blue-500/10 text-blue-300" },
      { value: "redis", label: "Redis", description: "高性能键值存储", className: "border-red-500/30 bg-red-500/10 text-red-300" },
      { value: "mongodb", label: "MongoDB", description: "面向文档的 NoSQL 数据库", className: "border-green-500/30 bg-green-500/10 text-green-300" },
      { value: "doris", label: "Doris", description: "高性能实时分析数据库", className: "border-cyan-500/30 bg-cyan-500/10 text-cyan-300" },
      { value: "clickhouse", label: "ClickHouse", description: "列式 OLAP 数据库", className: "border-yellow-500/30 bg-yellow-500/10 text-yellow-300" },
      { value: "hive", label: "Hive", description: "基于 Hadoop 的数据仓库", className: "border-amber-500/30 bg-amber-500/10 text-amber-300" },
      { value: "elasticsearch", label: "Elasticsearch", description: "分布式搜索与分析引擎", className: "border-teal-500/30 bg-teal-500/10 text-teal-300" },
    ],
  },
  {
    subtype: "file",
    label: "文件存储",
    icon: FileText,
    drivers: [
      { value: "s3", label: "S3", description: "对象存储服务", className: "border-orange-500/30 bg-orange-500/10 text-orange-300" },
      { value: "ftp", label: "FTP", description: "文件传输协议", className: "border-orange-500/30 bg-orange-500/10 text-orange-300" },
      { value: "hdfs", label: "HDFS", description: "Hadoop 分布式文件系统", className: "border-orange-500/30 bg-orange-500/10 text-orange-300" },
      { value: "local", label: "Local", description: "本地文件系统", className: "border-orange-500/30 bg-orange-500/10 text-orange-300" },
    ],
  },
  {
    subtype: "email",
    label: "邮箱",
    icon: Mail,
    drivers: [
      { value: "imap", label: "IMAP", description: "交互式邮件访问协议", className: "border-green-500/30 bg-green-500/10 text-green-300" },
      { value: "pop3", label: "POP3", description: "邮局协议第三版", className: "border-green-500/30 bg-green-500/10 text-green-300" },
    ],
  },
  {
    subtype: "mq",
    label: "消息队列",
    icon: MessageSquare,
    drivers: [
      { value: "kafka", label: "Kafka", description: "分布式事件流平台", className: "border-purple-500/30 bg-purple-500/10 text-purple-300" },
      { value: "rabbitmq", label: "RabbitMQ", description: "开源消息代理", className: "border-purple-500/30 bg-purple-500/10 text-purple-300" },
      { value: "rocketmq", label: "RocketMQ", description: "分布式消息中间件", className: "border-purple-500/30 bg-purple-500/10 text-purple-300" },
    ],
  },
];

/* ------------------------------------------------------------------ */
/*  Driver-specific config field defaults (for drivers without         */
/*  templates in templates.ts)                                         */
/* ------------------------------------------------------------------ */

const fallbackDefaults: Record<string, Record<string, unknown>> = {
  redis: { host: "", port: 6379, password: "", database: 0, ssl: false },
  mongodb: { hosts: "", port: 27017, user: "", password: "", database: "", auth_source: "admin", replica_set: "", ssl: false },
  doris: { host: "", port: 9030, user: "", password: "", database: "", charset: "utf8mb4" },
  clickhouse: { host: "", port: 8123, user: "default", password: "", database: "default", ssl: false },
  hive: { host: "", port: 10000, user: "", password: "", database: "default", auth: "NONE" },
  elasticsearch: { hosts: "", user: "", password: "", index_pattern: "*", ssl: true },
  ftp: { host: "", port: 21, user: "", password: "", root_path: "/", passive: true, ssl: false },
  kafka: { bootstrap_servers: "", group_id: "", security_protocol: "PLAINTEXT", sasl_mechanism: "", sasl_username: "", sasl_password: "" },
  rabbitmq: { host: "", port: 5672, user: "guest", password: "guest", vhost: "/", ssl: false },
  rocketmq: { namesrv_addr: "", group: "", access_key: "", secret_key: "" },
};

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

  // wizard
  const [step, setStep] = useState(0);

  // step 1
  const [selectedGroup, setSelectedGroup] = useState<DriverGroup | null>(null);
  const [driver, setDriver] = useState("");

  // step 2
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");

  // step 3
  const [config, setConfig] = useState<Record<string, unknown>>({});

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  /* ---- helpers ---- */

  function selectDriver(group: DriverGroup, driverValue: string) {
    setSelectedGroup(group);
    setDriver(driverValue);

    // load template defaults
    const tpl = getTemplate(group.subtype, driverValue);
    if (tpl) {
      setConfig({ ...tpl.defaults });
    } else {
      setConfig({ ...(fallbackDefaults[driverValue] ?? {}) });
    }
  }

  function canNext(): boolean {
    if (step === 0) return !!driver && !!selectedGroup;
    if (step === 1) return name.trim() !== "";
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
    setSubmitting(true);
    setError(null);

    try {
      const tags = tagsInput
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);

      // convert array-like string fields to arrays for API
      const finalConfig = { ...config };

      const created = await createDataSource({
        name: name.trim(),
        description: description.trim(),
        tags,
        subtype: selectedGroup.subtype,
        driver,
        config: finalConfig,
      });
      navigate(`/data-sources/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  /* ---- get template fields ---- */

  function getConfigFields() {
    if (!selectedGroup || !driver) return null;
    const tpl = getTemplate(selectedGroup.subtype, driver);
    if (tpl) return tpl.fields;
    return null;
  }

  const configFields = getConfigFields();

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
      {step === 0 && (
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
              disabled={submitting}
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
