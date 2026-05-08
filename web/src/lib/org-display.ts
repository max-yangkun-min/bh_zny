import type { OrgListResponse, OrgOption } from "../api/types";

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
