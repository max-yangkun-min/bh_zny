import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, Plus, Send, Sparkles, X } from "lucide-react";
import { createResource } from "../api/resourceClient";
import { fetchSkills } from "../api/client";
import type { SkillSummary } from "../api/types";

interface SkillGroup {
  org: string;
  skills: SkillSummary[];
}

function groupSkillsByOrg(skills: SkillSummary[]): SkillGroup[] {
  const map = new Map<string, SkillSummary[]>();
  for (const skill of skills) {
    const parts = skill.id.split("/");
    const org = parts.length > 1 ? parts[0] : "default";
    const list = map.get(org) ?? [];
    list.push(skill);
    map.set(org, list);
  }
  return Array.from(map.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([org, skills]) => ({ org, skills }));
}

export default function ScenarioRegisterPage() {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [image, setImage] = useState("");
  const [examples, setExamples] = useState<string[]>([""]);
  const [selectedSkills, setSelectedSkills] = useState<Set<string>>(new Set());
  const [allSkills, setAllSkills] = useState<SkillSummary[]>([]);
  const [loadingSkills, setLoadingSkills] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function loadSkills() {
      try {
        const res = await fetchSkills();
        if (!cancelled) setAllSkills(res.skills);
      } catch {
        // non-blocking — skill selection just won't be populated
      } finally {
        if (!cancelled) setLoadingSkills(false);
      }
    }

    void loadSkills();
    return () => { cancelled = true; };
  }, []);

  const skillGroups = groupSkillsByOrg(allSkills);
  const isValid = name.trim() !== "";

  function addExample() {
    setExamples((prev) => [...prev, ""]);
  }

  function updateExample(index: number, value: string) {
    setExamples((prev) => prev.map((ex, i) => (i === index ? value : ex)));
  }

  function removeExample(index: number) {
    setExamples((prev) => prev.filter((_, i) => i !== index));
  }

  function toggleSkill(id: string) {
    setSelectedSkills((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isValid || submitting) return;

    setSubmitting(true);
    setError(null);

    try {
      const filteredExamples = examples.map((e) => e.trim()).filter(Boolean);
      const result = await createResource({
        type: "scenario",
        subtype: "scenario",
        name: name.trim(),
        description: description.trim(),
        extra: {
          image: image.trim() || null,
          examples: filteredExamples,
          skills: Array.from(selectedSkills),
        },
      });
      navigate(`/scenarios/${result.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <Link
        to="/scenarios"
        className="flex items-center gap-2 text-sm text-gray-500 transition-colors hover:text-gray-200"
      >
        <ArrowLeft className="h-4 w-4" />
        <span>返回场景列表</span>
      </Link>

      <div>
        <div className="inline-flex items-center gap-2 rounded-full border border-amber-500/20 bg-amber-500/10 px-3 py-1 text-sm text-amber-300">
          <Sparkles className="h-4 w-4" />
          <span>创建场景</span>
        </div>
        <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50">
          创建场景
        </h1>
        <p className="mt-3 text-base text-gray-400">
          定义业务场景，关联技能和示例。
        </p>
      </div>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-6">
        {/* Basic Info */}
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
                placeholder="例如：客户服务场景"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">图片 URL（可选）</label>
              <input
                type="text"
                value={image}
                onChange={(e) => setImage(e.target.value)}
                placeholder="https://example.com/image.png"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">描述</label>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={3}
                placeholder="说明该场景的用途和覆盖范围"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>
          </div>
        </section>

        {/* Examples */}
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Sparkles className="h-4 w-4 text-amber-300" />
            <span>示例列表</span>
          </div>

          <div className="mt-5 space-y-3">
            {examples.map((example, index) => (
              <div key={index} className="flex items-center gap-2">
                <input
                  type="text"
                  value={example}
                  onChange={(e) => updateExample(index, e.target.value)}
                  placeholder={`示例 ${index + 1}`}
                  className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => removeExample(index)}
                  className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-gray-700 text-gray-500 transition-colors hover:border-red-700 hover:text-red-400"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            ))}
            <button
              type="button"
              onClick={addExample}
              className="inline-flex items-center gap-2 rounded-xl border border-dashed border-gray-700 px-4 py-2.5 text-sm text-gray-400 transition-colors hover:border-gray-500 hover:text-gray-200"
            >
              <Plus className="h-4 w-4" />
              <span>添加示例</span>
            </button>
          </div>
        </section>

        {/* Skills Selector */}
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
              <Sparkles className="h-4 w-4 text-indigo-300" />
              <span>关联技能</span>
            </div>
            {selectedSkills.size > 0 && (
              <span className="text-xs text-gray-500">已选 {selectedSkills.size} 个</span>
            )}
          </div>

          <div className="mt-5">
            {loadingSkills ? (
              <div className="space-y-3">
                {Array.from({ length: 3 }).map((_, i) => (
                  <div key={i} className="h-5 w-48 animate-pulse rounded bg-gray-800" />
                ))}
              </div>
            ) : allSkills.length === 0 ? (
              <p className="text-sm text-gray-500">暂无可选技能</p>
            ) : (
              <div className="max-h-72 space-y-5 overflow-y-auto pr-2">
                {skillGroups.map((group) => (
                  <div key={group.org}>
                    <p className="mb-2 text-xs font-medium uppercase tracking-wider text-gray-500">
                      {group.org}
                    </p>
                    <div className="space-y-1">
                      {group.skills.map((skill) => (
                        <label
                          key={skill.id}
                          className="flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 transition-colors hover:bg-gray-800/60"
                        >
                          <input
                            type="checkbox"
                            checked={selectedSkills.has(skill.id)}
                            onChange={() => toggleSkill(skill.id)}
                            className="h-4 w-4 accent-indigo-500"
                          />
                          <span className="text-sm text-gray-300">{skill.id}</span>
                        </label>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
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
            <span>{submitting ? "创建中..." : "创建场景"}</span>
          </button>
        </div>
      </form>
    </div>
  );
}
