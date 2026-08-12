import type { Dispatch, SetStateAction } from "react";

export type SchemaField = {
  name: string;
  description: string;
  type: "string" | "integer" | "float" | "dict" | "list";
  fixed: string;
  defaultValue: string;
  required: boolean;
  children: SchemaField[];
};

// eslint-disable-next-line react-refresh/only-export-components
export const emptySchemaField = (): SchemaField => ({
  name: "", description: "", type: "string", fixed: "", defaultValue: "", required: false, children: [],
});

const inputClass = "w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-blue-500 focus:outline-none";
const types: SchemaField["type"][] = ["string", "integer", "float", "dict", "list"];

function updateField(list: SchemaField[], index: number, patch: Partial<SchemaField>): SchemaField[] {
  return list.map((field, i) => i === index ? { ...field, ...patch } : field);
}

function valueFromText(field: SchemaField): unknown {
  const text = field.fixed.trim() || field.defaultValue.trim();
  if (!text) return undefined;
  if (field.type === "string") return text;
  if (field.type === "integer") return Number.parseInt(text, 10);
  if (field.type === "float") return Number.parseFloat(text);
  try { return JSON.parse(text); } catch { throw new Error(`请求字段 ${field.name || "未命名字段"} 的值不是合法 JSON`); }
}

function fieldSpec(field: SchemaField): Record<string, unknown> {
  const spec: Record<string, unknown> = { type: field.type };
  if (field.description.trim()) spec.description = field.description.trim();
  if (field.fixed.trim()) spec.const = valueFromText(field);
  else if (field.defaultValue.trim()) spec.default = valueFromText(field);
  if (field.type === "dict") {
    const nested = buildProperties(field.children);
    spec.properties = nested.properties;
    spec.required = nested.required;
  } else if (field.type === "list") {
    spec.items = field.children.length === 1 ? fieldSpec(field.children[0]) : { type: "dict", ...buildProperties(field.children) };
  }
  return spec;
}

function buildProperties(fields: SchemaField[]): { properties: Record<string, unknown>; required: string[] } {
  const properties: Record<string, unknown> = {};
  const required: string[] = [];
  for (const field of fields.filter((item) => item.name.trim())) {
    properties[field.name.trim()] = fieldSpec(field);
    if (field.required) required.push(field.name.trim());
  }
  return { properties, required };
}

// eslint-disable-next-line react-refresh/only-export-components
export function buildRequestSchema(fields: SchemaField[]): Record<string, unknown> {
  const nested = buildProperties(fields);
  return { type: "object", properties: nested.properties, required: nested.required };
}

function FieldEditor({ field, depth, onChange, onRemove }: { field: SchemaField; depth: number; onChange: (field: SchemaField) => void; onRemove: () => void }) {
  const nestedType = field.type === "dict" || field.type === "list";
  const selectableTypes = depth >= 3 ? types.filter((type) => type !== "dict" && type !== "list") : types;
  const updateChildren = (children: SchemaField[]) => onChange({ ...field, children });
  return <div className="space-y-2 rounded-lg border border-gray-800 bg-gray-950/70 p-3">
    <div className="grid gap-2 md:grid-cols-[1fr_1.2fr_110px_1fr_1fr_auto]">
      <input value={field.name} onChange={(e) => onChange({ ...field, name: e.target.value })} placeholder={depth === 1 ? "字段名" : "子字段名"} className={inputClass} />
      <input value={field.description} onChange={(e) => onChange({ ...field, description: e.target.value })} placeholder="字段描述" className={inputClass} />
      <select value={field.type} onChange={(e) => onChange({ ...field, type: e.target.value as SchemaField["type"], children: nestedType === (e.target.value === "dict" || e.target.value === "list") ? field.children : [] })} className={inputClass}>{selectableTypes.map((type) => <option key={type} value={type}>{type}</option>)}{!selectableTypes.includes(field.type) && <option value={field.type}>{field.type}</option>}</select>
      <input value={field.fixed} onChange={(e) => onChange({ ...field, fixed: e.target.value })} placeholder="固定值（可选）" className={inputClass} />
      <input value={field.defaultValue} onChange={(e) => onChange({ ...field, defaultValue: e.target.value })} placeholder="默认值（可选）" className={inputClass} />
      <div className="flex items-center gap-2"><label className="text-xs text-gray-400"><input type="checkbox" checked={field.required} onChange={(e) => onChange({ ...field, required: e.target.checked })} /> 必填</label><button type="button" onClick={onRemove} className="text-gray-500 hover:text-red-300">×</button></div>
    </div>
    {nestedType && <div className="ml-3 space-y-2 border-l border-blue-500/30 pl-3">
      <div className="flex items-center justify-between"><span className="text-xs text-gray-500">{field.type === "dict" ? "dict 子字段" : "list 元素配置"}（第 {depth + 1} 层）</span>{depth < 3 && <button type="button" onClick={() => updateChildren([...field.children, emptySchemaField()])} className="text-xs text-blue-300">+ 添加子字段</button>}</div>
      {field.children.map((child, index) => <FieldEditor key={index} field={child} depth={depth + 1} onChange={(next) => updateChildren(updateField(field.children, index, next))} onRemove={() => updateChildren(field.children.filter((_, i) => i !== index))} />)}
      {field.children.length === 0 && <p className="text-xs text-gray-600">暂无子字段{depth >= 3 ? "（已达到 3 层上限）" : "，点击上方添加"}</p>}
    </div>}
  </div>;
}

export function StreamRequestSchemaFields({ fields, setFields }: { fields: SchemaField[]; setFields: Dispatch<SetStateAction<SchemaField[]>> }) {
  return <div className="rounded-xl border border-gray-800 bg-gray-950 p-4">
    <div className="mb-3 flex items-center justify-between"><label className="text-sm font-medium text-gray-300">定义请求字段（最多 3 层）</label><button type="button" onClick={() => setFields((list) => [...list, emptySchemaField()])} className="text-xs text-blue-300">+ 添加字段</button></div>
    <div className="space-y-3">{fields.map((field, index) => <FieldEditor key={index} field={field} depth={1} onChange={(next) => setFields((list) => updateField(list, index, next))} onRemove={() => setFields((list) => list.filter((_, i) => i !== index))} />)}</div>
    <p className="mt-3 text-xs text-gray-500">dict 可继续定义对象字段，list 可定义元素类型或元素对象字段；嵌套最多 3 层。</p>
  </div>;
}
