import type { ResourceItem } from "../api/resourceTypes";

function relTime(iso?: string | null): string {
  if (!iso) return "";
  const ms = Date.now() - new Date(iso).getTime();
  const m = Math.floor(ms / 60000);
  if (m < 1) return "刚刚";
  if (m < 60) return `${m} 分钟前`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} 小时前`;
  return `${Math.floor(h / 24)} 天前`;
}

type TestFields = Pick<ResourceItem, "last_test_ok" | "last_tested_at" | "last_test_msg">;

// 资源「上次测试连接」徽章。dot=列表小圆点；full=详情一行。
export function TestBadge({
  resource,
  variant = "dot",
}: {
  resource: TestFields;
  variant?: "dot" | "full";
}) {
  const ok = resource.last_test_ok;
  const at = resource.last_tested_at;
  const msg = resource.last_test_msg;
  const dot = ok == null ? "bg-gray-300" : ok ? "bg-green-500" : "bg-red-500";

  if (variant === "dot") {
    const title =
      ok == null
        ? "未测试连接"
        : `${ok ? "连接正常" : "连接失败"} · ${relTime(at)}${msg ? ` · ${msg}` : ""}`;
    return <span className={`inline-block w-2 h-2 rounded-full ${dot}`} title={title} />;
  }

  const label = ok == null ? "未测试" : ok ? "连接正常" : "连接失败";
  const text = ok == null ? "text-gray-500" : ok ? "text-green-600" : "text-red-600";
  return (
    <span className={`inline-flex items-center gap-1.5 text-sm ${text}`}>
      <span className={`inline-block w-2 h-2 rounded-full ${dot}`} />
      {label}
      {at && <span className="text-gray-400">· {relTime(at)}</span>}
      {ok === false && msg && (
        <span className="text-gray-400 truncate max-w-xs">· {msg}</span>
      )}
    </span>
  );
}
