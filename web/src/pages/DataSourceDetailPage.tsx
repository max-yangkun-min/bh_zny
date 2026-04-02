import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CalendarClock,
  Database,
  HardDrive,
  Mail,
  Pencil,
  Settings,
  Tag,
  Trash2,
} from "lucide-react";
import { fetchDataSource, deleteDataSource, updateDataSource } from "../api/resourceClient";
import type { ResourceBase } from "../api/resourceTypes";
import { getTemplate } from "../api/templates";
import ConfigForm from "../components/ConfigForm";

const subtypeStyles: Record<string, { label: string; className: string; icon: typeof Database }> = {
  db: {
    label: "数据库",
    className: "bg-blue-500/15 text-blue-300 border-blue-500/30",
    icon: Database,
  },
  email: {
    label: "邮箱",
    className: "bg-green-500/15 text-green-300 border-green-500/30",
    icon: Mail,
  },
  file: {
    label: "文件系统",
    className: "bg-orange-500/15 text-orange-300 border-orange-500/30",
    icon: HardDrive,
  },
};

const SECRET_KEYS = new Set(["password", "secret", "secret_access_key", "apikey", "token"]);

function isMaskedValue(key: string, value: unknown): boolean {
  if (typeof value === "string" && value.includes("****")) {
    return true;
  }
  return SECRET_KEYS.has(key.toLowerCase());
}

function formatConfigValue(key: string, value: unknown): string {
  if (value === null || value === undefined) {
    return "—";
  }
  if (isMaskedValue(key, value)) {
    return "****";
  }
  if (typeof value === "boolean") {
    return value ? "是" : "否";
  }
  return String(value);
}

function formatDate(value: string | null): string {
  if (!value) {
    return "—";
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }

  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

export default function DataSourceDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [dataSource, setDataSource] = useState<ResourceBase | null>(null);
  const [loading, setLoading] = useState(true);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editForm, setEditForm] = useState({
    name: "",
    description: "",
    tags: "",
    config: {} as Record<string, unknown>,
    configJson: "",
  });

  useEffect(() => {
    let cancelled = false;

    async function loadDataSource() {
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
        if (!cancelled) {
          setDataSource(detail);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载数据源详情失败");
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    void loadDataSource();

    return () => {
      cancelled = true;
    };
  }, [id]);

  async function handleDelete() {
    if (!dataSource) {
      return;
    }

    const confirmed = window.confirm(`确认删除数据源 "${dataSource.name}" 吗？`);
    if (!confirmed) {
      return;
    }

    setDeleting(true);
    setError(null);

    try {
      await deleteDataSource(dataSource.id);
      navigate("/data-sources");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  }

  function handleEdit() {
    if (!dataSource) return;
    setEditForm({
      name: dataSource.name,
      description: dataSource.description,
      tags: dataSource.tags.join(", "),
      config: { ...dataSource.config },
      configJson: JSON.stringify(dataSource.config, null, 2),
    });
    setEditing(true);
  }

  function handleCancelEdit() {
    setEditing(false);
  }

  async function handleSave() {
    if (!dataSource) return;
    if (!editForm.name.trim()) {
      setError("名称不能为空");
      return;
    }
    setSaving(true);
    setError(null);

    try {
      const tags = editForm.tags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const template = dataSource.driver
        ? getTemplate(dataSource.subtype, dataSource.driver)
        : undefined;
      let config: Record<string, unknown>;
      if (template) {
        config = editForm.config;
      } else {
        try {
          config = JSON.parse(editForm.configJson) as Record<string, unknown>;
        } catch {
          setError("配置 JSON 格式无效");
          setSaving(false);
          return;
        }
      }
      const updated = await updateDataSource(dataSource.id, {
        name: editForm.name.trim(),
        description: editForm.description,
        tags,
        config,
      });
      setDataSource(updated);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-5 w-28 animate-pulse rounded bg-gray-800" />
        <div className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="h-8 w-52 animate-pulse rounded bg-gray-800" />
          <div className="mt-4 h-5 w-32 animate-pulse rounded bg-gray-800" />
          <div className="mt-5 space-y-2">
            <div className="h-4 w-full animate-pulse rounded bg-gray-800" />
            <div className="h-4 w-4/5 animate-pulse rounded bg-gray-800" />
          </div>
        </div>
      </div>
    );
  }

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

  if (!dataSource) {
    return null;
  }

  const style = subtypeStyles[dataSource.subtype] ?? {
    label: dataSource.subtype,
    className: "bg-gray-500/15 text-gray-300 border-gray-500/30",
    icon: Database,
  };
  const Icon = style.icon;
  const configEntries = Object.entries(dataSource.config);

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link to="/data-sources" className="inline-flex items-center gap-1 transition-colors hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" />
          <span>返回数据源列表</span>
        </Link>
      </div>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-100">
                <Icon className="h-5 w-5" />
              </div>
              {editing ? (
                <input
                  type="text"
                  value={editForm.name}
                  onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                  className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                  placeholder="数据源名称"
                />
              ) : (
                <h1 className="truncate text-3xl font-bold text-gray-50">{dataSource.name}</h1>
              )}
              <span className={`rounded-full border px-3 py-1 text-sm font-medium ${style.className}`}>
                {style.label}
              </span>
              {dataSource.driver && (
                <span className="rounded-full border border-gray-700 bg-gray-950 px-3 py-1 text-sm font-medium text-gray-300">
                  {dataSource.driver}
                </span>
              )}
            </div>

            {editing ? (
              <textarea
                value={editForm.description}
                onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                rows={3}
                className="mt-5 w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                placeholder="描述"
              />
            ) : (
              <p className="mt-5 max-w-3xl text-sm leading-7 text-gray-400">
                {dataSource.description || "暂无描述"}
              </p>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-3">
            {!editing && (
              <button
                type="button"
                onClick={handleEdit}
                className="inline-flex items-center gap-2 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-2.5 text-sm font-medium text-indigo-300 transition-colors hover:bg-indigo-500/20"
              >
                <Pencil className="h-4 w-4" />
                <span>编辑</span>
              </button>
            )}
            <button
              type="button"
              onClick={handleDelete}
              disabled={deleting}
              className="inline-flex items-center gap-2 rounded-xl border border-red-800 bg-red-950/40 px-4 py-2.5 text-sm font-medium text-red-200 transition-colors hover:bg-red-950/70 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Trash2 className="h-4 w-4" />
              <span>{deleting ? "删除中..." : "删除"}</span>
            </button>
          </div>
        </div>

        <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">类型</p>
            <p className="mt-2 text-sm text-gray-200">{style.label}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">驱动</p>
            <p className="mt-2 text-sm text-gray-200">{dataSource.driver || "—"}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
              <CalendarClock className="h-3.5 w-3.5" />
              <span>创建时间</span>
            </div>
            <p className="mt-2 text-sm text-gray-200">{formatDate(dataSource.created_at)}</p>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <div className="flex items-center gap-2 text-xs uppercase tracking-[0.18em] text-gray-500">
              <CalendarClock className="h-3.5 w-3.5" />
              <span>更新时间</span>
            </div>
            <p className="mt-2 text-sm text-gray-200">{formatDate(dataSource.updated_at)}</p>
          </div>
        </div>

        {editing ? (
          <div className="mt-6 border-t border-gray-800 pt-6">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Tag className="h-4 w-4 text-indigo-300" />
              <span>标签</span>
            </div>
            <input
              type="text"
              value={editForm.tags}
              onChange={(e) => setEditForm({ ...editForm, tags: e.target.value })}
              className="mt-3 w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              placeholder="标签，用逗号分隔"
            />
          </div>
        ) : (
          dataSource.tags.length > 0 && (
            <div className="mt-6 border-t border-gray-800 pt-6">
              <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
                <Tag className="h-4 w-4 text-indigo-300" />
                <span>标签</span>
              </div>
              <div className="mt-3 flex flex-wrap gap-2">
                {dataSource.tags.map((tag) => (
                  <span
                    key={tag}
                    className="rounded-full border border-gray-800 bg-gray-950 px-2.5 py-1 text-xs text-gray-400"
                  >
                    {tag}
                  </span>
                ))}
              </div>
            </div>
          )
        )}
      </section>

      {editing ? (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Settings className="h-4 w-4 text-indigo-300" />
            <span>连接配置</span>
          </div>

          <div className="mt-5">
            {(() => {
              const template = dataSource.driver
                ? getTemplate(dataSource.subtype, dataSource.driver)
                : undefined;
              if (template) {
                return (
                  <ConfigForm
                    fields={template.fields}
                    values={editForm.config}
                    onChange={(values) => setEditForm({ ...editForm, config: values })}
                  />
                );
              }
              return (
                <textarea
                  value={editForm.configJson}
                  onChange={(e) => setEditForm({ ...editForm, configJson: e.target.value })}
                  rows={10}
                  className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 font-mono text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                  placeholder="JSON 配置"
                />
              );
            })()}
          </div>

          <div className="mt-6 flex items-center gap-3">
            <button
              type="button"
              onClick={handleSave}
              disabled={saving}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {saving ? "保存中..." : "保存"}
            </button>
            <button
              type="button"
              onClick={handleCancelEdit}
              disabled={saving}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm font-medium text-gray-300 transition-colors hover:bg-gray-900"
            >
              取消
            </button>
          </div>
        </section>
      ) : (
        configEntries.length > 0 && (
          <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Settings className="h-4 w-4 text-indigo-300" />
              <span>连接配置</span>
            </div>

            <div className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {configEntries.map(([key, value]) => (
                <div
                  key={key}
                  className="rounded-xl border border-gray-800 bg-gray-950/60 px-4 py-3"
                >
                  <p className="text-xs uppercase tracking-[0.18em] text-gray-500">{key}</p>
                  <p className="mt-2 break-all text-sm font-medium text-gray-200">
                    {formatConfigValue(key, value)}
                  </p>
                </div>
              ))}
            </div>
          </section>
        )
      )}
    </div>
  );
}
