import type { ConfigField } from "../api/resourceTypes";

interface Props {
  fields: ConfigField[];
  values: Record<string, unknown>;
  onChange: (values: Record<string, unknown>) => void;
}

export default function ConfigForm({ fields, values, onChange }: Props) {
  function setValue(key: string, value: unknown) {
    onChange({ ...values, [key]: value });
  }

  const inputClass =
    "w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none";

  return (
    <div className="grid gap-5 md:grid-cols-2">
      {fields.map((field) => {
        const val = values[field.key];

        if (field.field_type === "boolean") {
          return (
            <label key={field.key} className="flex items-center gap-3 md:col-span-1">
              <input
                type="checkbox"
                checked={!!val}
                onChange={(e) => setValue(field.key, e.target.checked)}
                className="h-4 w-4 accent-indigo-500"
              />
              <span className="text-sm text-gray-300">{field.label}</span>
            </label>
          );
        }

        if (field.field_type === "select") {
          return (
            <div key={field.key} className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">
                {field.label}
                {field.required && <span className="ml-1 text-red-400">*</span>}
              </label>
              <select
                value={String(val ?? "")}
                onChange={(e) => setValue(field.key, e.target.value)}
                className={inputClass}
              >
                {field.options?.map((opt) => (
                  <option key={opt} value={opt}>
                    {opt}
                  </option>
                ))}
              </select>
            </div>
          );
        }

        if (field.field_type === "textarea") {
          return (
            <div key={field.key} className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">
                {field.label}
                {field.required && <span className="ml-1 text-red-400">*</span>}
              </label>
              <textarea
                value={String(val ?? "")}
                onChange={(e) => setValue(field.key, e.target.value)}
                placeholder={field.placeholder}
                rows={6}
                className={inputClass}
              />
            </div>
          );
        }

        return (
          <div key={field.key} className="md:col-span-1">
            <label className="mb-2 block text-sm font-medium text-gray-300">
              {field.label}
              {field.required && <span className="ml-1 text-red-400">*</span>}
            </label>
            <input
              type={field.field_type === "password" ? "password" : field.field_type === "number" ? "number" : "text"}
              value={String(val ?? "")}
              onChange={(e) =>
                setValue(field.key, field.field_type === "number" ? Number(e.target.value) || 0 : e.target.value)
              }
              placeholder={field.placeholder}
              className={inputClass}
            />
          </div>
        );
      })}
    </div>
  );
}
