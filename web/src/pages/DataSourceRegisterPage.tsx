import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  CheckCircle2,
  Database,
  HardDrive,
  Mail,
  Send,
  ShieldCheck,
} from "lucide-react";
import { createDataSource } from "../api/resourceClient";
import { getTemplate, DRIVER_OPTIONS } from "../api/templates";
import ConfigForm from "../components/ConfigForm";
import type { ConfigField } from "../api/templates";

type DataSourceSubtype = "db" | "email" | "file";

const subtypeOptions: Array<{
  type: DataSourceSubtype;
  label: string;
  description: string;
  className: string;
  icon: typeof Database;
}> = [
  {
    type: "db",
    label: "数据库",
    description: "连接 MySQL、PostgreSQL 等关系型数据库",
    className: "border-blue-500/30 bg-blue-500/10 text-blue-300",
    icon: Database,
  },
  {
    type: "email",
    label: "邮箱",
    description: "通过 IMAP 或 POP3 协议连接邮箱服务",
    className: "border-green-500/30 bg-green-500/10 text-green-300",
    icon: Mail,
  },
  {
    type: "file",
    label: "文件系统",
    description: "接入 S3、HDFS 或本地文件系统",
    className: "border-orange-500/30 bg-orange-500/10 text-orange-300",
    icon: HardDrive,
  },
];

export default function DataSourceRegisterPage() {
  const navigate = useNavigate();
  const [subtype, setSubtype] = useState<DataSourceSubtype>("db");
  const [driver, setDriver] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [config, setConfig] = useState<Record<string, unknown>>({});
  const [fields, setFields] = useState<ConfigField[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const driverOptions = DRIVER_OPTIONS[subtype]?.drivers ?? [];
  const isValid = name.trim() !== "" && driver !== "";

  function handleSubtypeChange(newSubtype: DataSourceSubtype) {
    setSubtype(newSubtype);
    setDriver("");
    setConfig({});
    setFields([]);
  }

  function handleDriverChange(newDriver: string) {
    setDriver(newDriver);
    const template = getTemplate(subtype, newDriver);
    if (template) {
      setConfig({ ...template.defaults });
      setFields(template.fields);
    } else {
      setConfig({});
      setFields([]);
    }
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isValid || submitting) {
      return;
    }

    setSubmitting(true);
    setError(null);

    try {
      const tags = tagsInput
        .split(",")
        .map((tag) => tag.trim())
        .filter(Boolean);

      const ds = await createDataSource({
        name: name.trim(),
        description: description.trim(),
        tags,
        subtype,
        driver,
        config,
      });
      navigate(`/data-sources/${ds.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link to="/data-sources" className="inline-flex items-center gap-1 transition-colors hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" />
          <span>返回数据源列表</span>
        </Link>
      </div>

      <div>
        <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/20 bg-indigo-500/10 px-3 py-1 text-sm text-indigo-300">
          <ShieldCheck className="h-4 w-4" />
          <span>注册数据源</span>
        </div>
        <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50">
          注册数据源
        </h1>
        <p className="mt-3 text-base text-gray-400">
          选择数据源类型和驱动，填写连接配置信息。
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
            <CheckCircle2 className="h-4 w-4 text-indigo-300" />
            <span>第一步：选择数据源类型</span>
          </div>

          <div className="mt-5 grid gap-4 md:grid-cols-3">
            {subtypeOptions.map((option) => {
              const Icon = option.icon;
              const selected = option.type === subtype;

              return (
                <button
                  key={option.type}
                  type="button"
                  onClick={() => handleSubtypeChange(option.type)}
                  className={`rounded-2xl border p-5 text-left transition-colors ${
                    selected
                      ? option.className
                      : "border-gray-800 bg-gray-950 text-gray-300 hover:border-gray-700 hover:bg-gray-950/80"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className={`flex h-11 w-11 items-center justify-center rounded-xl border ${selected ? "border-current/40 bg-black/10" : "border-gray-800 bg-gray-900"}`}>
                      <Icon className="h-5 w-5" />
                    </div>
                    <div>
                      <p className="text-lg font-semibold">{option.label}</p>
                      <p className={`mt-1 text-sm ${selected ? "text-current/80" : "text-gray-500"}`}>
                        {option.description}
                      </p>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Send className="h-4 w-4 text-indigo-300" />
            <span>第二步：填写连接信息</span>
          </div>

          <div className="mt-5 grid gap-5 md:grid-cols-2">
            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">名称</label>
              <input
                type="text"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="例如：生产环境 MySQL"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">驱动</label>
              <select
                value={driver}
                onChange={(event) => handleDriverChange(event.target.value)}
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 focus:border-indigo-500 focus:outline-none"
              >
                <option value="">请选择驱动</option>
                {driverOptions.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">描述</label>
              <textarea
                value={description}
                onChange={(event) => setDescription(event.target.value)}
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
                onChange={(event) => setTagsInput(event.target.value)}
                placeholder="production, mysql, orders"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
              <p className="mt-2 text-xs text-gray-500">使用逗号分隔多个标签</p>
            </div>
          </div>

          {fields.length > 0 && (
            <div className="mt-6 border-t border-gray-800 pt-6">
              <p className="mb-4 text-sm font-medium text-gray-200">连接配置</p>
              <ConfigForm fields={fields} values={config} onChange={setConfig} />
            </div>
          )}

          <div className="mt-6 flex flex-col gap-3 border-t border-gray-800 pt-6 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm text-gray-500">
              提交后将保存数据源连接配置。
            </p>
            <button
              type="submit"
              disabled={!isValid || submitting}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Send className="h-4 w-4" />
              <span>{submitting ? "注册中..." : "注册数据源"}</span>
            </button>
          </div>
        </section>
      </form>
    </div>
  );
}
