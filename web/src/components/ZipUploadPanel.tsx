import { useRef, useState } from "react";

// 通用 zip 上传面板:插件 / 工作流 / Hook 市场共用(名称 + zip + 覆盖开关)。
export default function ZipUploadPanel({
  label,
  hint,
  onUpload,
  onDone,
}: {
  label: string;
  hint?: string;
  onUpload: (name: string, file: File, overwrite: boolean) => Promise<{ id: string; message: string }>;
  onDone: () => void;
}) {
  const [name, setName] = useState("");
  const [overwrite, setOverwrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  async function onSubmit() {
    const file = fileRef.current?.files?.[0];
    if (!name.trim() || !file) {
      setMsg("请填写名称并选择 zip 文件");
      return;
    }
    setBusy(true);
    setMsg(null);
    try {
      const res = await onUpload(name.trim(), file, overwrite);
      setMsg(`上传成功:${res.id}(${res.message})`);
      onDone();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mb-6 max-w-2xl rounded-xl border border-gray-700 bg-gray-800 p-5">
      <h2 className="mb-1 font-medium text-gray-100">上传{label}</h2>
      {hint && <p className="mb-3 text-xs text-gray-500">{hint}</p>}
      <div className="flex flex-wrap items-center gap-3">
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="名称(ASCII,如 demo-review)"
          className="w-56 rounded-lg border border-gray-700 bg-gray-900 px-3 py-2 text-sm text-gray-100 placeholder-gray-500 focus:border-blue-500 focus:outline-none"
        />
        <input ref={fileRef} type="file" accept=".zip" className="text-sm text-gray-300" />
        <label className="flex items-center gap-1.5 text-sm text-gray-400">
          <input
            type="checkbox"
            checked={overwrite}
            onChange={(e) => setOverwrite(e.target.checked)}
          />
          覆盖同名
        </label>
        <button
          onClick={onSubmit}
          disabled={busy}
          className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-40"
        >
          {busy ? "上传中…" : "上传"}
        </button>
      </div>
      {msg && <p className="mt-2 text-xs text-gray-400">{msg}</p>}
    </section>
  );
}
