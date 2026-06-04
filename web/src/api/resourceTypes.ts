// Field metadata still used by static templates and ConfigForm.
export interface ConfigField {
  key: string;
  label: string;
  field_type: string;
  placeholder?: string;
  required?: boolean;
  default?: unknown;
  options?: string[] | null;
  secret?: boolean;
}

export interface TemplateInfo {
  type: string;
  subtype: string;
  driver: string | null;
  display_name: string;
  description: string;
  fields: ConfigField[];
  defaults: Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// Resource — metadata-only registry exposes a flat shape; no slot/binding
// here anymore (skill ↔ resource is now a soft link via the unified skill).
// ---------------------------------------------------------------------------

export interface ResourceItem {
  id: number;
  type: string;
  subtype: string;
  driver: string | null;
  name: string;
  description: string;
  tags: string[];
  config: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  is_owner?: boolean;
}

export type ResourceDetail = ResourceItem;

export interface CreateResourceRequest {
  type: string;
  subtype: string;
  driver?: string | null;
  name: string;
  description?: string;
  tags?: string[];
  config?: Record<string, unknown>;
}

export interface UpdateResourceRequest {
  name?: string;
  description?: string;
  tags?: string[];
  config?: Record<string, unknown>;
}

export interface ResourceListResponse {
  items: ResourceItem[];
  total: number;
}
