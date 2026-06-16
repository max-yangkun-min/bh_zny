import { useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  Loader2,
  Package,
  UploadCloud,
  X,
} from "lucide-react";
import {
  deleteUpload,
  runMigration,
  scanLegacy,
  uploadBackup,
  type MigrationResourceItem,
  type MigrationRunResult,
  type MigrationScanResponse,
  type MigrationSkillItem,
} from "../api/migrationClient";
import { ApiError } from "../api/http";

interface Props {
  onClose: () => void;
}

function humanSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const FIVE_MB = 5 * 1024 * 1024;

/**
 * 旧版（数据架构 V1）数据迁移面板（拖拽上传版）。
 *
 * 用法:老系统还在运行时,在老盒子上跑 scripts/backup_v1_bh.sh 备份出
 * bh-backup-*.tar.gz,把它拖进本面板上传 → 后端解包识别 skill/resource → 勾选迁移到
 * 当前用户名下(skill→Gitea,resource→resources.db)。设计见
 * docs/legacy-data-migration-and-generation.md。
 */
export default function MigrationDialog({ onClose }: Props) {
  const [phase, setPhase] = useState<"upload" | "uploading" | "list">("upload");
  const [scan, setScan] = useState<MigrationScanResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [selSkills, setSelSkills] = useState<Set<string>>(new Set());
  const [selResources, setSelResources] = useState<Set<number>>(new Set());
  const [running, setRunning] = useState(false);
  const [results, setResults] = useState<MigrationRunResult[] | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const applyScan = (data: MigrationScanResponse, keepResults = false) => {
    setScan(data);
    setSelSkills(
      new Set(data.skills.filter((s) => !s.conflict && !s.migrated).map((s) => s.item_key)),
    );
    setSelResources(new Set(data.resources.filter((r) => !r.migrated).map(resId)));
    if (!keepResults) setResults(null);
  };

  // 关闭/换包时删掉上传的解包目录(含明文凭据,别久留在服务器)。
  const cleanupUpload = () => {
    if (scan?.upload_id) void deleteUpload(scan.upload_id);
  };
  const closeWithCleanup = () => {
    cleanupUpload();
    onClose();
  };

  const handleFile = async (file: File) => {
    setPhase("uploading");
    setError(null);
    try {
      const data = await uploadBackup(file);
      applyScan(data);
      setPhase("list");
    } catch (e) {
      setError(
        e instanceof ApiError ? `上传失败：${e.message}` : "上传失败，请重试",
      );
      setPhase("upload");
    }
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    const f = e.dataTransfer.files?.[0];
    if (f) void handleFile(f);
  };

  const toggleSkill = (key: string) =>
    setSelSkills((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const toggleResource = (id: number) =>
    setSelResources((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const totalSelected = selSkills.size + selResources.size;

  const handleRun = async () => {
    if (!scan) return;
    setRunning(true);
    setError(null);
    try {
      const resp = await runMigration(scan.upload_id, [...selSkills], [...selResources]);
      setResults(resp.results);
      if (scan.upload_id) {
        const fresh = await scanLegacy(scan.upload_id); // 刷新 migrated/conflict 标记
        applyScan(fresh, true);
      }
    } catch (e) {
      setError(e instanceof ApiError ? `迁移失败：${e.message}` : "迁移失败，请重试");
    } finally {
      setRunning(false);
    }
  };

  const resultByKey = useMemo(() => {
    const m = new Map<string, MigrationRunResult>();
    (results ?? []).forEach((r) => m.set(r.item_key, r));
    return m;
  }, [results]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="flex max-h-[85vh] w-full max-w-3xl flex-col rounded-xl border border-gray-800 bg-gray-900 shadow-2xl">
        {/* header */}
        <div className="flex items-center justify-between border-b border-gray-800 px-5 py-4">
          <div>
            <h2 className="text-lg font-semibold text-gray-100">旧版数据迁移</h2>
            <p className="mt-0.5 text-xs text-gray-500">
              把旧版（V1）的 Skill 与资源迁移到你的账户。
            </p>
          </div>
          <button
            onClick={closeWithCleanup}
            className="rounded-lg p-1.5 text-gray-400 hover:bg-gray-800 hover:text-gray-100"
            aria-label="关闭"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* body */}
        <div className="flex-1 overflow-y-auto px-5 py-4">
          {error && (
            <div className="mb-3 rounded-lg border border-red-900/60 bg-red-950/40 px-3 py-2 text-sm text-red-200">
              {error}
            </div>
          )}

          {phase !== "list" ? (
            <UploadZone
              uploading={phase === "uploading"}
              dragOver={dragOver}
              onPick={() => fileRef.current?.click()}
              onDrop={onDrop}
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
            />
          ) : (
            <>
              {results && (
                <div className="mb-3 rounded-lg border border-emerald-900/60 bg-emerald-950/30 px-3 py-2 text-sm text-emerald-200">
                  迁移完成：成功 {results.filter((r) => r.status === "done").length}、 跳过{" "}
                  {results.filter((r) => r.status === "skipped").length}、 失败{" "}
                  {results.filter((r) => r.status === "failed").length}
                </div>
              )}
              {scan?.warnings.map((w, i) => (
                <div
                  key={i}
                  className="mb-3 flex items-start gap-2 rounded-lg border border-amber-900/60 bg-amber-950/30 px-3 py-2 text-xs text-amber-200"
                >
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{w}</span>
                </div>
              ))}

              <SectionTitle icon={<Package className="h-4 w-4" />} label="Skill" count={scan?.skills.length ?? 0} />
              {scan && scan.skills.length === 0 && (
                <p className="px-1 py-2 text-sm text-gray-500">备份里没有可迁移的用户 Skill。</p>
              )}
              <ul className="mb-4 space-y-1.5">
                {scan?.skills.map((s) => (
                  <SkillRow
                    key={s.item_key}
                    item={s}
                    checked={selSkills.has(s.item_key)}
                    onToggle={() => toggleSkill(s.item_key)}
                    result={resultByKey.get(s.item_key)}
                  />
                ))}
              </ul>

              <SectionTitle icon={<Database className="h-4 w-4" />} label="资源" count={scan?.resources.length ?? 0} />
              {scan && scan.resources.length === 0 && (
                <p className="px-1 py-2 text-sm text-gray-500">备份里没有可迁移的资源。</p>
              )}
              <ul className="space-y-1.5">
                {scan?.resources.map((r) => (
                  <ResourceRow
                    key={r.item_key}
                    item={r}
                    checked={selResources.has(resId(r))}
                    onToggle={() => toggleResource(resId(r))}
                    result={resultByKey.get(r.item_key)}
                  />
                ))}
              </ul>
            </>
          )}
        </div>

        {/* footer */}
        <div className="flex items-center justify-between border-t border-gray-800 px-5 py-3">
          {phase === "list" ? (
            <>
              <button
                onClick={() => {
                  cleanupUpload();  // 删掉当前上传(含明文凭据)再换包
                  setPhase("upload");
                  setScan(null);
                  setResults(null);
                }}
                className="text-xs text-gray-400 hover:text-gray-200"
              >
                ← 换个备份包
              </button>
              <div className="flex items-center gap-3">
                <span className="text-xs text-gray-500">已选 {totalSelected} 项</span>
                <button
                  onClick={handleRun}
                  disabled={running || totalSelected === 0}
                  className="flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-50"
                >
                  {running && <Loader2 className="h-4 w-4 animate-spin" />}
                  迁移所选
                </button>
              </div>
            </>
          ) : (
            <button
              onClick={closeWithCleanup}
              className="ml-auto rounded-lg px-3 py-1.5 text-sm text-gray-300 hover:bg-gray-800"
            >
              关闭
            </button>
          )}
        </div>
      </div>

      <input
        ref={fileRef}
        type="file"
        accept=".tar.gz,.tgz,.tar,.zip"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void handleFile(f);
          e.target.value = "";
        }}
      />
    </div>
  );
}

function resId(r: MigrationResourceItem): number {
  return Number(r.item_key.replace("resource:", ""));
}

function UploadZone({
  uploading,
  dragOver,
  onPick,
  onDrop,
  onDragOver,
  onDragLeave,
}: {
  uploading: boolean;
  dragOver: boolean;
  onPick: () => void;
  onDrop: (e: React.DragEvent) => void;
  onDragOver: (e: React.DragEvent) => void;
  onDragLeave: () => void;
}) {
  return (
    <div>
      {/* 操作指引 */}
      <div className="mb-4 rounded-lg border border-gray-800 bg-gray-800/40 px-4 py-3 text-sm text-gray-300">
        <p className="mb-1 font-medium text-gray-200">迁移前两步：</p>
        <ol className="list-decimal space-y-1 pl-5 text-xs text-gray-400">
          <li>
            <b className="text-gray-300">老系统还在运行时</b>，在老盒子上执行备份脚本{" "}
            <code className="rounded bg-gray-800 px-1">backup_v1_bh.sh</code>
            ，得到 <code className="rounded bg-gray-800 px-1">bh-backup-*.tar.gz</code>。
          </li>
          <li>把这个 <code className="rounded bg-gray-800 px-1">.tar.gz</code> 拖到下面，系统会自动识别其中的 Skill 与资源。</li>
        </ol>
      </div>

      {/* 拖拽区 */}
      <button
        type="button"
        onClick={onPick}
        onDrop={onDrop}
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        disabled={uploading}
        className={`flex w-full flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed py-14 transition-colors ${
          dragOver
            ? "border-blue-500 bg-blue-950/20"
            : "border-gray-700 bg-gray-900 hover:border-gray-600"
        }`}
      >
        {uploading ? (
          <>
            <Loader2 className="h-8 w-8 animate-spin text-blue-400" />
            <span className="text-sm text-gray-300">正在上传并解析备份包…</span>
          </>
        ) : (
          <>
            <UploadCloud className="h-8 w-8 text-gray-500" />
            <span className="text-sm text-gray-300">
              把 <b>bh-backup-*.tar.gz</b> 拖到这里，或点击选择
            </span>
            <span className="text-xs text-gray-600">支持 .tar.gz / .tgz / .tar / .zip</span>
          </>
        )}
      </button>
    </div>
  );
}

function SectionTitle({ icon, label, count }: { icon: React.ReactNode; label: string; count: number }) {
  return (
    <div className="mb-1.5 flex items-center gap-1.5 text-sm font-medium text-gray-300">
      {icon}
      {label}
      <span className="text-xs font-normal text-gray-500">（{count}）</span>
    </div>
  );
}

function StatusBadge({ result, migrated }: { result?: MigrationRunResult; migrated: boolean }) {
  if (result) {
    if (result.status === "done") return <span className="text-xs text-emerald-400">✓ 已迁移</span>;
    if (result.status === "skipped")
      return <span className="text-xs text-gray-400" title={result.detail}>跳过</span>;
    return <span className="text-xs text-red-400" title={result.detail}>失败</span>;
  }
  if (migrated) return <span className="text-xs text-emerald-500/80">已迁移过</span>;
  return null;
}

function SkillRow({
  item,
  checked,
  onToggle,
  result,
}: {
  item: MigrationSkillItem;
  checked: boolean;
  onToggle: () => void;
  result?: MigrationRunResult;
}) {
  const tooBig = item.size_bytes > FIVE_MB;
  return (
    <li
      className={`flex items-center gap-3 rounded-lg border px-3 py-2 ${
        item.conflict ? "border-red-900/50 bg-red-950/20" : "border-gray-800 bg-gray-800/40"
      }`}
    >
      <input type="checkbox" checked={checked} onChange={onToggle} className="h-4 w-4 shrink-0 accent-blue-500" />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-sm text-gray-100">{item.display_name}</span>
          {item.source === "shared_org" && (
            <span className="shrink-0 rounded bg-gray-800 px-1.5 py-0.5 text-[10px] text-gray-400">共享组织</span>
          )}
          {item.identified_by === "not_in_seed_manifest" && (
            <span
              className="shrink-0 text-[10px] text-amber-400"
              title="旧 auth.db 已丢失，依据 SHA256SUMS 种子清单推断为用户发布（非预置）；归属无法还原，将归到你名下"
            >
              按种子推断
            </span>
          )}
          {item.conflict && <span className="shrink-0 text-[10px] text-red-400">已存在同名</span>}
          {tooBig && <span className="shrink-0 text-[10px] text-amber-400">&gt;5MB 可能被拦</span>}
        </div>
        {item.description && <p className="truncate text-xs text-gray-500">{item.description}</p>}
      </div>
      <div className="flex shrink-0 items-center gap-3 text-xs text-gray-500">
        <span>{item.version_count} 版本</span>
        <span>{humanSize(item.size_bytes)}</span>
        <StatusBadge result={result} migrated={item.migrated} />
      </div>
    </li>
  );
}

function ResourceRow({
  item,
  checked,
  onToggle,
  result,
}: {
  item: MigrationResourceItem;
  checked: boolean;
  onToggle: () => void;
  result?: MigrationRunResult;
}) {
  return (
    <li className="flex items-center gap-3 rounded-lg border border-gray-800 bg-gray-800/40 px-3 py-2">
      <input type="checkbox" checked={checked} onChange={onToggle} className="h-4 w-4 shrink-0 accent-blue-500" />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-sm text-gray-100">{item.name}</span>
          <span className="shrink-0 rounded bg-gray-800 px-1.5 py-0.5 text-[10px] text-gray-400">
            {item.type}/{item.subtype}
          </span>
          {item.has_secret && (
            <span className="shrink-0 text-[10px] text-gray-500" title="含凭据，迁移后可在资源页查看/编辑">
              含凭据
            </span>
          )}
        </div>
        {item.description && <p className="truncate text-xs text-gray-500">{item.description}</p>}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {result?.status === "done" && <CheckCircle2 className="h-4 w-4 text-emerald-400" />}
        <StatusBadge result={result} migrated={item.migrated} />
      </div>
    </li>
  );
}
