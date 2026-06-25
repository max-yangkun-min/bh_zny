// 测试连接的状态：ok=绿(2xx/3xx/TCP) / warn=黄(HTTP 4xx·5xx，可达但异常) /
// fail=红(连不上) / skip=蓝(本地/文件路径资源，无需测) / none=未测试。后端在 level
// 字段返回；老数据没 level 时按 last_test_ok 布尔回退（true→ok，false→fail）。

export type TestTone = "ok" | "warn" | "fail" | "skip" | "none";

export function testTone(level?: string | null, ok?: boolean | null): TestTone {
  if (level === "ok" || level === "warn" || level === "fail" || level === "skip") return level;
  if (ok == null) return "none";
  return ok ? "ok" : "fail";
}

// 标题旁连接状态药丸（dot + 文案 + 边框/底色）
export const TEST_PILL: Record<TestTone, { dot: string; text: string; cls: string }> = {
  ok: { dot: "bg-green-500", text: "已连接", cls: "border-green-500/30 bg-green-500/5 text-green-600" },
  warn: { dot: "bg-amber-500", text: "可达但异常", cls: "border-amber-500/30 bg-amber-500/5 text-amber-600" },
  fail: { dot: "bg-red-500", text: "连接失败", cls: "border-red-500/30 bg-red-500/5 text-red-500" },
  skip: { dot: "bg-blue-400", text: "无需测试", cls: "border-blue-500/30 bg-blue-500/5 text-blue-500" },
  none: { dot: "bg-gray-400", text: "未测试", cls: "border-gray-700 text-gray-400" },
};

export const TEST_DOT: Record<TestTone, string> = {
  ok: "bg-green-500",
  warn: "bg-amber-500",
  fail: "bg-red-500",
  skip: "bg-blue-400",
  none: "bg-gray-300",
};

export const TEST_TEXT: Record<TestTone, string> = {
  ok: "text-green-600",
  warn: "text-amber-600",
  fail: "text-red-600",
  skip: "text-blue-500",
  none: "text-gray-500",
};

// 详情页 CircleCheck 图标色（用 -500 跟原设计一致）
export const TEST_ICON: Record<TestTone, string> = {
  ok: "text-green-500",
  warn: "text-amber-500",
  fail: "text-red-500",
  skip: "text-blue-400",
  none: "text-gray-500",
};

export const TEST_LABEL: Record<TestTone, string> = {
  ok: "连接正常",
  warn: "可达但异常",
  fail: "连接失败",
  skip: "无需测试",
  none: "未测试",
};

export const TEST_SYMBOL: Record<TestTone, string> = {
  ok: "✓",
  warn: "⚠",
  fail: "✗",
  skip: "ℹ",
  none: "",
};
