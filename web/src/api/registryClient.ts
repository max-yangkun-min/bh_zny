import { buildApiUrl, fetchJSON } from "./http";

// 插件 / 工作流 / Hook 注册表客户端(纯私人:builtin 只读组 + 我的)。
// 三类共用一个工厂;端点见 docs/插件工作流Hook重写设计.md §2.7。

export type RegistrySlug = "plugins" | "hooks";

export interface RegistryItem {
  name: string;
  display_name: string;
  version: string;
  description: string;
  keywords: string[];
  extras: Record<string, unknown>;
  builtin: boolean;
  installed: boolean;
  updated_at: string;
  digest: string;
  owner_name?: string;
}

export interface RegistryDetail extends RegistryItem {
  editable: boolean;
  can_manage_builtin?: boolean;
}

export interface RegistryFile {
  path: string;
  size: number;
  binary: boolean;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  try {
    return await fetchJSON<T>(url, init);
  } catch (err) {
    // FastAPI 校验错误 detail 是对象,转成可读文本
    const detail = (err as { detail?: unknown })?.detail;
    if (detail && typeof detail !== "string") {
      throw new Error(JSON.stringify(detail));
    }
    throw err;
  }
}

export function registryClient(slug: RegistrySlug) {
  const base = `/api/${slug}`;
  const enc = encodeURIComponent;
  return {
    slug,
    list: () => request<{ builtin: RegistryItem[]; mine: RegistryItem[]; others?: RegistryItem[]; can_manage_builtin?: boolean }>(base),
    detail: (name: string) => request<RegistryDetail>(`${base}/${enc(name)}`),
    files: (name: string) => request<{ files: RegistryFile[] }>(`${base}/${enc(name)}/files`),
    readFile: (name: string, path: string) =>
      request<{ path: string; content: string }>(`${base}/${enc(name)}/files/${path.split("/").map(enc).join("/")}`),
    writeFile: (name: string, path: string, content: string) =>
      request<RegistryItem>(`${base}/${enc(name)}/files/${path.split("/").map(enc).join("/")}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content }),
      }),
    setInstalled: (name: string, on: boolean) =>
      request<void>(`${base}/${enc(name)}/install`, { method: on ? "POST" : "DELETE" }),
    makeBuiltin: (name: string) =>
      request<RegistryItem>(`${base}/${enc(name)}/builtin`, { method: "POST" }),
    clearBuiltin: (name: string) =>
      request<RegistryItem>(`${base}/${enc(name)}/builtin`, { method: "DELETE" }),
    remove: (name: string) => request<void>(`${base}/${enc(name)}`, { method: "DELETE" }),
    downloadUrl: (name: string) => buildApiUrl(`${base}/${enc(name)}/download`),
    create: (name: string, files: Record<string, string>, overwrite = false) =>
      request<RegistryItem>(`${base}/create?name=${enc(name)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ files, overwrite }),
      }),
    upload: (name: string, file: File, overwrite = false) => {
      const form = new FormData();
      form.append("file", file);
      return request<RegistryItem>(`${base}/upload?name=${enc(name)}&overwrite=${overwrite}`, {
        method: "POST",
        body: form,
      });
    },
  };
}

export type RegistryClient = ReturnType<typeof registryClient>;

export const pluginsApi = registryClient("plugins");
export const hooksApi = registryClient("hooks");

export function installedPluginSkills() {
  return request<{ skills: { plugin: string; name: string }[] }>("/api/registry/installed/skills");
}
