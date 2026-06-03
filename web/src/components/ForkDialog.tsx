import { useEffect, useState } from "react";
import { Loader2, X } from "lucide-react";
import { fetchOrgs, forkSkill } from "../api/client";
import { orgOptionsFromResponse } from "../lib/org-display";
import { ORG_MUTATION_EVENT } from "./OrgManageDialog";
import { useRuntime } from "../RuntimeContext";
import type { OrgOption } from "../api/types";

interface Props {
  sourceOrg: string;
  sourceName: string;
  onClose: () => void;
  onForked: (targetOrg: string, targetName: string) => void;
}

/**
 * Fork skill。缺省进当前用户的 personal namespace；也可选 fork 到自己有建 repo
 * 权限的组织（与「新建」归属选择器用同一份 can_author 选项）。Gitea fork API 不
 * 支持改名，新 repo 必与源同名；目标空间已有同名时后端 409，需先重命名/删除旧的。
 */
export default function ForkDialog({ sourceOrg, sourceName, onClose, onForked }: Props) {
  const { isLocal } = useRuntime();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 归属选择："" = 个人空间；否则是某个 org slug
  const [authorOrgs, setAuthorOrgs] = useState<OrgOption[]>([]);
  const [targetOrg, setTargetOrg] = useState("");

  useEffect(() => {
    if (isLocal) return; // 本地模式无 org/团队概念
    const load = () => {
      fetchOrgs()
        // 只列「能在其中建 repo」的空间：个人 + 已加入的非 preset org
        .then((res) => setAuthorOrgs(orgOptionsFromResponse(res).filter((o) => o.can_author)))
        .catch(() => setAuthorOrgs([]));
    };
    load();
    window.addEventListener(ORG_MUTATION_EVENT, load);
    return () => window.removeEventListener(ORG_MUTATION_EVENT, load);
  }, [isLocal]);

  const handleSubmit = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await forkSkill(sourceOrg, sourceName, targetOrg);
      onForked(res.org, res.name);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Fork 失败");
    } finally {
      setSaving(false);
    }
  };

  const destLabel = targetOrg
    ? authorOrgs.find((o) => o.id === targetOrg)?.display_name ?? targetOrg
    : "你的个人空间";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60">
      <div className="bg-gray-900 border border-gray-700 rounded-xl w-full max-w-md p-6 shadow-xl">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-gray-50">Fork Skill</h2>
          <button
            onClick={onClose}
            className="p-1 text-gray-400 hover:text-gray-200 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="space-y-4">
          <div className="text-sm text-gray-300">
            源：<span className="font-mono">{sourceOrg}/{sourceName}</span>
          </div>

          {!isLocal && authorOrgs.length > 1 && (
            <div>
              <label className="block text-sm text-gray-300 mb-1">Fork 到</label>
              <select
                value={targetOrg}
                onChange={(e) => setTargetOrg(e.target.value)}
                className="w-full px-3 py-2 bg-gray-800 border border-gray-700 text-gray-100 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                {authorOrgs.map((o) => (
                  <option key={o.id} value={o.is_mine ? "" : o.id}>
                    {o.is_mine ? "我的个人空间" : o.display_name}
                  </option>
                ))}
              </select>
            </div>
          )}

          <div className="text-xs text-gray-500">
            将在{destLabel}下创建同名 skill，并自动维护与源的 fork 关系。
            如果同名 skill 已存在，请先重命名或删除原来的。
          </div>

          {error && (
            <div className="p-2 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
              {error}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <button
              onClick={onClose}
              disabled={saving}
              className="px-4 py-2 text-sm text-gray-300 bg-gray-800 hover:bg-gray-700 rounded-lg transition-colors disabled:opacity-50"
            >
              取消
            </button>
            <button
              onClick={handleSubmit}
              disabled={saving}
              className="flex items-center gap-2 px-4 py-2 text-sm text-white bg-indigo-600 hover:bg-indigo-500 rounded-lg transition-colors disabled:opacity-50"
            >
              {saving && <Loader2 className="w-4 h-4 animate-spin" />}
              {saving ? "Fork 中..." : "Fork"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
