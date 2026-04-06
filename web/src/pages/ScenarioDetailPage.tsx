import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CalendarClock,
  Image,
  List,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { fetchResource, deleteResource, updateResource } from "../api/resourceClient";
import type { ResourceDetail } from "../api/resourceTypes";

function formatDate(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

function parseSkillLink(skillId: string): { org: string; name: string } | null {
  const parts = skillId.split("/");
  if (parts.length >= 2) {
    return { org: parts[0], name: parts.slice(1).join("/") };
  }
  return null;
}

export default function ScenarioDetailPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [item, setItem] = useState<ResourceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editForm, setEditForm] = useState({
    name: "",
    description: "",
    image: "",
    examples: [] as string[],
    skills: "",
  });

  useEffect(() => {
    let cancelled = false;

    async function load() {
      const numId = Number(id);
      if (!Number.isInteger(numId)) {
        setError("无效的场景 ID");
        setLoading(false);
        return;
      }

      setLoading(true);
      setError(null);

      try {
        const data = await fetchResource(numId);
        if (!cancelled) setItem(data);
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载场景详情失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => { cancelled = true; };
  }, [id]);

  async function handleDelete() {
    if (!item) return;
    const confirmed = window.confirm(`确认删除场景「${item.name}」吗？`);
    if (!confirmed) return;

    setDeleting(true);
    setError(null);

    try {
      await deleteResource(item.id);
      navigate("/scenarios");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  }

  function handleEdit() {
    if (!item) return;
    const itemExamples = (item.extra?.examples as string[]) ?? [];
    const itemSkills = (item.extra?.skills as string[]) ?? [];
    const itemImage = (item.extra?.image as string) ?? "";
    setEditForm({
      name: item.name,
      description: item.description,
      image: itemImage,
      examples: [...itemExamples],
      skills: itemSkills.join(", "),
    });
    setEditing(true);
  }

  function handleCancelEdit() {
    setEditing(false);
  }

  async function handleSave() {
    if (!item) return;
    if (!editForm.name.trim()) {
      setError("名称不能为空");
      return;
    }
    setSaving(true);
    setError(null);

    try {
      const skills = editForm.skills
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const updated = await updateResource(item.id, {
        name: editForm.name.trim(),
        description: editForm.description,
        extra: {
          image: editForm.image || null,
          examples: editForm.examples,
          skills,
        },
      });
      const refreshed = await fetchResource(updated.id);
      setItem(refreshed);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  function updateExample(index: number, value: string) {
    const next = [...editForm.examples];
    next[index] = value;
    setEditForm({ ...editForm, examples: next });
  }

  function removeExample(index: number) {
    const next = editForm.examples.filter((_, i) => i !== index);
    setEditForm({ ...editForm, examples: next });
  }

  function addExample() {
    setEditForm({ ...editForm, examples: [...editForm.examples, ""] });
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

  if (error && !item) {
    return (
      <div className="rounded-3xl border border-red-800 bg-red-950/30 px-6 py-16 text-center">
        <p className="text-lg text-red-200">{error}</p>
        <Link
          to="/scenarios"
          className="mt-5 inline-flex items-center gap-2 rounded-xl bg-gray-800 px-4 py-2 text-sm text-gray-200 transition-colors hover:bg-gray-700"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>返回列表</span>
        </Link>
      </div>
    );
  }

  if (!item) return null;

  const itemImage = (item.extra?.image as string) ?? null;
  const itemSkills = (item.extra?.skills as string[]) ?? [];
  const itemExamples = (item.extra?.examples as string[]) ?? [];

  return (
    <div className="space-y-6">
      <Link
        to="/scenarios"
        className="flex items-center gap-2 text-sm text-gray-500 transition-colors hover:text-gray-200"
      >
        <ArrowLeft className="h-4 w-4" />
        <span>返回场景列表</span>
      </Link>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
          <div className="flex items-start gap-5 min-w-0">
            {editing ? (
              <div className="flex h-20 w-20 shrink-0 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-500">
                <Image className="h-8 w-8" />
              </div>
            ) : itemImage ? (
              <img
                src={itemImage}
                alt={item.name}
                className="h-20 w-20 shrink-0 rounded-2xl border border-gray-800 object-cover"
              />
            ) : (
              <div className="flex h-20 w-20 shrink-0 items-center justify-center rounded-2xl border border-gray-800 bg-gray-950 text-gray-500">
                <Image className="h-8 w-8" />
              </div>
            )}
            <div className="min-w-0 flex-1">
              {editing ? (
                <>
                  <input
                    type="text"
                    value={editForm.name}
                    onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                    className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                    placeholder="场景名称"
                  />
                  <textarea
                    value={editForm.description}
                    onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                    rows={3}
                    className="mt-3 w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                    placeholder="描述"
                  />
                  <input
                    type="text"
                    value={editForm.image}
                    onChange={(e) => setEditForm({ ...editForm, image: e.target.value })}
                    className="mt-3 w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                    placeholder="图片 URL"
                  />
                </>
              ) : (
                <>
                  <h1 className="truncate text-3xl font-bold text-gray-50">{item.name}</h1>
                  <p className="mt-3 max-w-3xl text-sm leading-7 text-gray-400">
                    {item.description || "暂无描述"}
                  </p>
                </>
              )}
            </div>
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
              className="inline-flex items-center gap-2 rounded-xl border border-red-800 bg-red-950/40 px-4 py-2.5 text-sm font-medium text-red-300 transition-colors hover:border-red-600 hover:text-red-200 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Trash2 className="h-4 w-4" />
              <span>{deleting ? "删除中..." : "删除"}</span>
            </button>
          </div>
        </div>

        <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">技能数</p>
            <div className="mt-2 flex items-center gap-2 text-sm text-gray-200">
              <Wrench className="h-3.5 w-3.5 text-indigo-400" />
              <span>{itemSkills.length} 个</span>
            </div>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">示例数</p>
            <div className="mt-2 flex items-center gap-2 text-sm text-gray-200">
              <List className="h-3.5 w-3.5 text-amber-400" />
              <span>{itemExamples.length} 个</span>
            </div>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">创建时间</p>
            <div className="mt-2 flex items-center gap-2 text-sm text-gray-200">
              <CalendarClock className="h-3.5 w-3.5 text-gray-500" />
              <span>{formatDate(item.created_at)}</span>
            </div>
          </div>
          <div className="rounded-2xl border border-gray-800 bg-gray-950/60 px-4 py-4">
            <p className="text-xs uppercase tracking-[0.18em] text-gray-500">更新时间</p>
            <div className="mt-2 flex items-center gap-2 text-sm text-gray-200">
              <CalendarClock className="h-3.5 w-3.5 text-gray-500" />
              <span>{formatDate(item.updated_at)}</span>
            </div>
          </div>
        </div>
      </section>

      {/* Examples */}
      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex items-center gap-2">
          <Sparkles className="h-5 w-5 text-amber-300" />
          <h2 className="text-xl font-semibold text-gray-50">示例列表</h2>
        </div>

        {editing ? (
          <div className="mt-5 space-y-2">
            {editForm.examples.map((example, index) => (
              <div key={index} className="flex items-center gap-2">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-gray-800 text-xs font-medium text-gray-400">
                  {index + 1}
                </span>
                <input
                  type="text"
                  value={example}
                  onChange={(e) => updateExample(index, e.target.value)}
                  className="flex-1 rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                  placeholder="示例内容"
                />
                <button
                  type="button"
                  onClick={() => removeExample(index)}
                  className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-gray-700 bg-gray-950 text-gray-400 transition-colors hover:border-red-800 hover:text-red-400"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            ))}
            <button
              type="button"
              onClick={addExample}
              className="inline-flex items-center gap-2 rounded-xl border border-dashed border-gray-700 bg-gray-950/40 px-4 py-2.5 text-sm text-gray-400 transition-colors hover:border-gray-600 hover:text-gray-300"
            >
              <Plus className="h-4 w-4" />
              <span>添加</span>
            </button>
          </div>
        ) : itemExamples.length === 0 ? (
          <div className="mt-5 rounded-xl border border-dashed border-gray-800 bg-gray-950/40 px-4 py-6 text-center text-sm text-gray-500">
            暂无示例
          </div>
        ) : (
          <ol className="mt-5 space-y-2">
            {itemExamples.map((example, index) => (
              <li
                key={index}
                className="flex items-start gap-3 rounded-xl border border-gray-800 bg-gray-950/60 px-4 py-3"
              >
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-gray-800 text-xs font-medium text-gray-400">
                  {index + 1}
                </span>
                <span className="text-sm leading-6 text-gray-300">{example}</span>
              </li>
            ))}
          </ol>
        )}
      </section>

      {/* Skills */}
      <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
        <div className="flex items-center gap-2">
          <Wrench className="h-5 w-5 text-indigo-300" />
          <h2 className="text-xl font-semibold text-gray-50">关联技能</h2>
        </div>

        {editing ? (
          <div className="mt-5">
            <input
              type="text"
              value={editForm.skills}
              onChange={(e) => setEditForm({ ...editForm, skills: e.target.value })}
              className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              placeholder="技能 ID，用逗号分隔，例如：org/skill_name, org/another_skill"
            />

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
          </div>
        ) : itemSkills.length === 0 ? (
          <div className="mt-5 rounded-xl border border-dashed border-gray-800 bg-gray-950/40 px-4 py-6 text-center text-sm text-gray-500">
            暂无关联技能
          </div>
        ) : (
          <div className="mt-5 flex flex-wrap gap-2">
            {itemSkills.map((skillId) => {
              const parsed = parseSkillLink(skillId);
              if (parsed) {
                return (
                  <Link
                    key={skillId}
                    to={`/skills/${parsed.org}/${parsed.name}`}
                    className="inline-flex items-center gap-1.5 rounded-full border border-indigo-500/30 bg-indigo-500/10 px-3 py-1.5 text-sm text-indigo-300 transition-colors hover:bg-indigo-500/20"
                  >
                    <Wrench className="h-3 w-3" />
                    {skillId}
                  </Link>
                );
              }
              return (
                <span
                  key={skillId}
                  className="inline-flex items-center gap-1.5 rounded-full border border-gray-700 bg-gray-950 px-3 py-1.5 text-sm text-gray-400"
                >
                  <Wrench className="h-3 w-3" />
                  {skillId}
                </span>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
