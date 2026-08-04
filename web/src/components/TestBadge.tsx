import type { ResourceItem } from "../api/resourceTypes";
import { testTone, TEST_DOT, TEST_TEXT, TEST_LABEL } from "../api/testState";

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

type TestFields = Pick<ResourceItem, "last_test_ok" | "last_test_level" | "last_tested_at" | "last_test_msg">;

// 资源「上次测试连接」徽章。dot=列表小圆点；full=详情一行。
export function TestBadge({
  resource,
  variant = "dot",
}: {
  resource: TestFields;
  variant?: "dot" | "full";
}) {
  const tone = testTone(resource.last_test_level, resource.last_test_ok);
  const at = resource.last_tested_at;
  const msg = resource.last_test_msg;
  const dot = TEST_DOT[tone];

  if (variant === "dot") {
    const title =
      tone === "none"
        ? "未测试连接"
        : `${TEST_LABEL[tone]} · ${relTime(at)}${msg ? ` · ${msg}` : ""}`;
    return <span className={`inline-block w-2 h-2 rounded-full ${dot}`} title={title} />;
  }

  return (
    <span className={`inline-flex items-center gap-1.5 text-sm ${TEST_TEXT[tone]}`}>
      <span className={`inline-block w-2 h-2 rounded-full ${dot}`} />
      {TEST_LABEL[tone]}
      {at && <span className="text-gray-400">· {relTime(at)}</span>}
      {/* ok 态也展示 message：绿灯可能是「HTTP 401 服务在线但账号未验证」，藏起来会骗人 */}
      {tone !== "none" && msg && (
        <span className="text-gray-400 truncate max-w-xs">· {msg}</span>
      )}
    </span>
  );
}
