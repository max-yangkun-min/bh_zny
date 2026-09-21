import type { OrgListResponse, OrgOption } from "../api/types";

// 租户模式列表页的三个页签：个人=我是 owner 的（不管放哪）、精选=本渠道 pool org 的、
// 组织=别人分享给我的。同一个 skill 只在一个页签出现，owner 优先。
export type SkillTab = "mine" | "featured" | "shared";
export const SKILL_TABS: { id: SkillTab; label: string }[] = [
  { id: "mine", label: "个人" },
  { id: "featured", label: "精选" },
  { id: "shared", label: "组织" },
];
export function skillTab(s: { is_owner?: boolean | null; is_preset?: boolean }): SkillTab {
  if (s.is_owner) return "mine";
  return s.is_preset ? "featured" : "shared";
}

export function orgOptionsFromResponse(response: OrgListResponse): OrgOption[] {
  if (response.org_options?.length) {
    return response.org_options;
  }
  return response.orgs.map((id) => ({
    id,
    display_name: id,
    kind: "org",
    is_mine: false,
  }));
}

export function orgLabel(
  orgId: string,
  options: OrgOption[] | undefined,
  fallback = orgId,
): string {
  return options?.find((option) => option.id === orgId)?.display_name ?? fallback;
}
