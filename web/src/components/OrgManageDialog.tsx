import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Eye, EyeOff, Loader2, Plus, Trash2, UserPlus, Users, X } from "lucide-react";
import {
  addOrgMember,
  createOrg,
  deleteOrg,
  fetchOrgs,
  listOrgMembers,
  removeOrgMember,
} from "../api/client";
import type { OrgMember, OrgOption } from "../api/types";
import { orgOptionsFromResponse } from "../lib/org-display";
import { useAuth } from "../AuthContext";
import { useHiddenOrgs } from "../hooks/useHiddenOrgs";

interface Props {
  onClose: () => void;
}

// 允许中文/任意 Unicode 字母数字 + 常见分隔。后端会 pinyin 转 slug。
const NAME_RE = /^[\p{L}\p{N}_][\p{L}\p{N}\s._-]*$/u;

/**
 * Event fired after a server-side org mutation (create / delete) commits.
 * Pages that cache the org list (SkillListPage, UploadPage) listen for this
 * to re-fetch instead of staying on stale data until full page reload.
 */
export const ORG_MUTATION_EVENT = "skill_registry_orgs:mutated";

export default function OrgManageDialog({ onClose }: Props) {
  const { user } = useAuth();
  const { hidden, setOrgHidden } = useHiddenOrgs(user?.id ?? null);
  const [orgs, setOrgs] = useState<OrgOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyOrg, setBusyOrg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // 新建组织 inline form state
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const canCreate = NAME_RE.test(newName.trim());

  // 成员管理子视图：选中某个 org 后展示其维护者列表
  const [managingOrg, setManagingOrg] = useState<OrgOption | null>(null);
  const [members, setMembers] = useState<OrgMember[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [memberError, setMemberError] = useState<string | null>(null);
  const [newMember, setNewMember] = useState("");
  const [memberBusy, setMemberBusy] = useState(false);
  // 守卫乱序响应：快速切换 org A→B 时，A 的慢响应不该覆盖 B 的列表。
  const memberReqOrg = useRef<string | null>(null);

  const loadMembers = async (org: string) => {
    memberReqOrg.current = org;
    setMembersLoading(true);
    setMemberError(null);
    try {
      const res = await listOrgMembers(org);
      if (memberReqOrg.current !== org) return; // 已切到别的 org，丢弃
      setMembers(res.members);
    } catch (err) {
      if (memberReqOrg.current !== org) return;
      setMemberError(err instanceof Error ? err.message : "加载成员失败");
    } finally {
      if (memberReqOrg.current === org) setMembersLoading(false);
    }
  };

  const openMembers = (org: OrgOption) => {
    setManagingOrg(org);
    setMembers([]);
    setNewMember("");
    setMemberError(null);
    void loadMembers(org.id);
  };

  const handleAddMember = async () => {
    if (!managingOrg) return;
    const u = newMember.trim();
    if (!u) return;
    setMemberBusy(true);
    setMemberError(null);
    try {
      await addOrgMember(managingOrg.id, u);
      setNewMember("");
      await loadMembers(managingOrg.id);
    } catch (err) {
      setMemberError(err instanceof Error ? err.message : "添加失败");
    } finally {
      setMemberBusy(false);
    }
  };

  const handleRemoveMember = async (username: string) => {
    if (!managingOrg) return;
    setMemberBusy(true);
    setMemberError(null);
    try {
      await removeOrgMember(managingOrg.id, username);
      await loadMembers(managingOrg.id);
    } catch (err) {
      setMemberError(err instanceof Error ? err.message : "移除失败");
    } finally {
      setMemberBusy(false);
    }
  };

  const reload = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchOrgs();
      setOrgs(orgOptionsFromResponse(res));
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载组织列表失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void reload();
  }, []);

  // Sort: 我的 first, others alphabetically.
  const sortedOrgs = useMemo(() => {
    return [...orgs].sort((a, b) => {
      if (a.is_mine && !b.is_mine) return -1;
      if (!a.is_mine && b.is_mine) return 1;
      return a.id.localeCompare(b.id);
    });
  }, [orgs]);

  const handleDelete = async (org: OrgOption) => {
    if (!window.confirm(`确定要删除组织 "${org.id}" 吗？该组织下所有属于你的 Skill 都会被一并删除。`)) {
      return;
    }
    setBusyOrg(org.id);
    setError(null);
    try {
      await deleteOrg(org.id);
      await reload();
      window.dispatchEvent(new CustomEvent(ORG_MUTATION_EVENT));
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusyOrg(null);
    }
  };

  const handleCreate = async () => {
    const trimmed = newName.trim();
    if (!NAME_RE.test(trimmed)) {
      setError("名称首字符不能是点/连字符，其余允许中文、字母数字、下划线、点、连字符");
      return;
    }
    setCreating(true);
    setError(null);
    try {
      await createOrg(trimmed);
      setNewName("");
      setShowCreate(false);
      await reload();
      window.dispatchEvent(new CustomEvent(ORG_MUTATION_EVENT));
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="bg-gray-900 border border-gray-700 rounded-xl w-full max-w-xl max-h-[80vh] flex flex-col shadow-xl">
        <div className="flex items-center justify-between px-5 py-4 border-b border-gray-800">
          {managingOrg ? (
            <button
              onClick={() => setManagingOrg(null)}
              className="flex items-center gap-1.5 text-lg font-semibold text-gray-50 hover:text-gray-300 transition-colors"
            >
              <ArrowLeft className="w-5 h-5" />
              <span className="truncate">{managingOrg.display_name} · 成员</span>
            </button>
          ) : (
            <h2 className="text-lg font-semibold text-gray-50">Skill 组织管理</h2>
          )}
          <button
            onClick={onClose}
            className="p-1 text-gray-400 hover:text-gray-200 transition-colors"
            aria-label="关闭"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {managingOrg ? (
          <OrgMembersPanel
            members={members}
            loading={membersLoading}
            error={memberError}
            newMember={newMember}
            setNewMember={setNewMember}
            busy={memberBusy}
            onAdd={handleAddMember}
            onRemove={handleRemoveMember}
          />
        ) : (
        <>
        <div className="px-5 py-3 border-b border-gray-800">
          {showCreate ? (
            <div className="flex items-center gap-2">
              <input
                type="text"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && canCreate && !creating) handleCreate();
                  if (e.key === "Escape") {
                    setShowCreate(false);
                    setNewName("");
                  }
                }}
                placeholder="组织名（中文/英文均可，自动转拼音作内部 slug）"
                autoFocus
                className="flex-1 px-3 py-1.5 bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
              />
              <button
                onClick={handleCreate}
                disabled={creating || !canCreate}
                className="flex items-center gap-1 px-3 py-1.5 text-sm text-white bg-blue-600 hover:bg-blue-500 rounded-lg transition-colors disabled:opacity-50"
              >
                {creating && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                {creating ? "创建中..." : "创建"}
              </button>
              <button
                onClick={() => {
                  setShowCreate(false);
                  setNewName("");
                  setError(null);
                }}
                disabled={creating}
                className="px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800 rounded-lg transition-colors disabled:opacity-50"
              >
                取消
              </button>
            </div>
          ) : (
            <button
              onClick={() => setShowCreate(true)}
              className="inline-flex items-center gap-1 px-3 py-1.5 text-sm text-blue-300 light:text-blue-700 bg-blue-500/10 light:bg-blue-100 hover:bg-blue-500/20 light:hover:bg-blue-200 rounded-lg transition-colors"
            >
              <Plus className="w-3.5 h-3.5" />
              新建组织
            </button>
          )}
        </div>

        {error && (
          <div className="mx-5 mt-3 p-2 bg-red-500/10 border border-red-500/30 rounded-lg text-red-400 light:text-red-700 text-sm">
            {error}
          </div>
        )}

        <div className="flex-1 overflow-y-auto px-5 py-3">
          {loading ? (
            <div className="flex items-center justify-center py-8 text-gray-400">
              <Loader2 className="w-5 h-5 animate-spin mr-2" />
              加载中...
            </div>
          ) : sortedOrgs.length === 0 ? (
            <p className="text-center text-sm text-gray-500 py-8">暂无组织</p>
          ) : (
            <ul className="divide-y divide-gray-800">
              {sortedOrgs.map((org) => {
                const isHidden = hidden.has(org.id);
                const isMine = org.is_mine;
                // 精选 / bo 投影的公司 org 不是用户自建的：留隐藏开关（升级前藏过的要能恢复），
                // 去掉成员 / 删除按钮（Gitea 会 403）
                const managed = isMine || org.kind === "preset" || org.kind === "company";
                return (
                  <li key={org.id} className="py-3 flex items-center gap-3">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-medium text-gray-100 truncate">
                          {org.display_name}
                        </span>
                        {isMine && (
                          <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-200 border border-emerald-400/30 light:bg-emerald-100 light:text-emerald-700 light:border-emerald-200">
                            私人空间
                          </span>
                        )}
                      </div>
                      {org.display_name !== org.id && (
                        <p className="text-xs text-gray-500 truncate mt-0.5">{org.id}</p>
                      )}
                    </div>
                    <button
                      onClick={() => setOrgHidden(org.id, !isHidden)}
                      title={isHidden ? "已隐藏，点击恢复显示" : "在前端隐藏此组织（不影响后端）"}
                      className={`p-1.5 rounded-lg transition-colors ${
                        isHidden
                          ? "text-gray-500 hover:text-gray-300 hover:bg-gray-800"
                          : "text-gray-300 hover:text-gray-100 hover:bg-gray-800"
                      }`}
                    >
                      {isHidden ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                    {/* 成员管理：仅真实 org（非个人空间）。owner 权限由后端判，
                        非 owner 点进去会收到 403。 */}
                    {!managed && (
                      <button
                        onClick={() => openMembers(org)}
                        title="管理维护者成员"
                        aria-label="管理成员"
                        className="p-1.5 text-gray-300 hover:text-blue-300 light:hover:text-blue-600 hover:bg-gray-800 rounded-lg transition-colors"
                      >
                        <Users className="w-4 h-4" />
                      </button>
                    )}
                    {/* Delete only applies to user-created public orgs, never
                        to "我的" (private space) or statically configured orgs.
                        Backend enforces the actual permission; UI just shows
                        the button consistently and lets the API say no. */}
                    {!managed && (
                      <button
                        onClick={() => handleDelete(org)}
                        disabled={busyOrg === org.id}
                        title={`删除组织 ${org.id}`}
                        className="p-1.5 text-gray-400 hover:text-red-400 light:hover:text-red-600 hover:bg-red-500/10 light:hover:bg-red-50 rounded-lg transition-colors disabled:opacity-50"
                      >
                        {busyOrg === org.id ? (
                          <Loader2 className="w-4 h-4 animate-spin" />
                        ) : (
                          <Trash2 className="w-4 h-4" />
                        )}
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="px-5 py-3 border-t border-gray-800 text-xs text-gray-500">
          隐藏仅作用于当前浏览器；删除会从后端移除（仅限你创建的组织）。
        </div>
        </>
        )}
      </div>
    </div>
  );
}

interface MembersPanelProps {
  members: OrgMember[];
  loading: boolean;
  error: string | null;
  newMember: string;
  setNewMember: (v: string) => void;
  busy: boolean;
  onAdd: () => void;
  onRemove: (username: string) => void;
}

function OrgMembersPanel({
  members,
  loading,
  error,
  newMember,
  setNewMember,
  busy,
  onAdd,
  onRemove,
}: MembersPanelProps) {
  return (
    <>
      <div className="px-5 py-3 border-b border-gray-800">
        <div className="flex items-center gap-2">
          <input
            type="text"
            value={newMember}
            onChange={(e) => setNewMember(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && newMember.trim() && !busy) onAdd();
            }}
            placeholder="同事的用户名（须已登录过本系统）"
            className="flex-1 px-3 py-1.5 bg-gray-800 border border-gray-700 text-gray-200 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
          />
          <button
            onClick={onAdd}
            disabled={busy || !newMember.trim()}
            className="flex items-center gap-1 px-3 py-1.5 text-sm text-white bg-blue-600 hover:bg-blue-500 rounded-lg transition-colors disabled:opacity-50"
          >
            {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <UserPlus className="w-3.5 h-3.5" />}
            添加
          </button>
        </div>
        <p className="text-xs text-gray-500 mt-2">
          维护者可上传新版本、切 release、改分类——对该组织下所有 Skill 生效。
        </p>
      </div>

      {error && (
        <div className="mx-5 mt-3 p-2 bg-red-500/10 border border-red-500/30 rounded-lg text-red-400 light:text-red-700 text-sm">
          {error}
        </div>
      )}

      <div className="flex-1 overflow-y-auto px-5 py-3">
        {loading ? (
          <div className="flex items-center justify-center py-8 text-gray-400">
            <Loader2 className="w-5 h-5 animate-spin mr-2" />
            加载中...
          </div>
        ) : members.length === 0 ? (
          <p className="text-center text-sm text-gray-500 py-8">暂无维护者</p>
        ) : (
          <ul className="divide-y divide-gray-800">
            {members.map((m) => (
              <li key={m.username} className="py-3 flex items-center gap-3">
                <div className="flex-1 min-w-0">
                  <span className="text-sm font-medium text-gray-100 truncate">
                    {m.full_name || m.username}
                  </span>
                  {m.full_name && m.full_name !== m.username && (
                    <p className="text-xs text-gray-500 truncate mt-0.5">{m.username}</p>
                  )}
                </div>
                <button
                  onClick={() => onRemove(m.username)}
                  disabled={busy}
                  title={`移除 ${m.username}`}
                  className="p-1.5 text-gray-400 hover:text-red-400 light:hover:text-red-600 hover:bg-red-500/10 light:hover:bg-red-50 rounded-lg transition-colors disabled:opacity-50"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}
