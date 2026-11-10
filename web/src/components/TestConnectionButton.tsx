import { useState } from "react";
import { PlugZap } from "lucide-react";
import { testResource } from "../api/resourceClient";
import type { TestResult } from "../api/resourceTypes";
import { testTone, TEST_TEXT, TEST_SYMBOL } from "../api/testState";

// 「测试连接」按钮 + 内联结果。target={id} 测已存资源（结果落库）。
// onTested 让详情页测完刷新徽章。
export function TestConnectionButton({
  target,
  onTested,
  className,
  label = "测试连接",
  disabled = false,
}: {
  target: { id: number; test_message?: string };
  onTested?: (r: TestResult) => void;
  className?: string;
  label?: string;
  disabled?: boolean;
}) {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<TestResult | null>(null);

  async function run() {
    setTesting(true);
    setResult(null);
    try {
      const r = await testResource(target);
      setResult(r);
      onTested?.(r);
    } catch (e) {
      setResult({
        ok: false,
        message: e instanceof Error ? e.message : String(e),
        latency_ms: 0,
        // 客户端侧失败（未到服务端）：用本地时间补齐 tested_at，满足 TestResult。
        tested_at: new Date().toISOString(),
      });
    } finally {
      setTesting(false);
    }
  }

  return (
    <div className={`inline-flex items-center gap-2 ${className ?? ""}`}>
      <button
        type="button"
        onClick={run}
        disabled={testing || disabled}
        className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
      >
        <PlugZap className="h-4 w-4" />
        {testing ? "测试中…" : label}
      </button>
      {result && (() => {
        const tone = testTone(result.level, result.ok);
        return (
          <span role="status" className={`text-sm ${TEST_TEXT[tone]}`}>
            {TEST_SYMBOL[tone]} {result.message}
            {result.latency_ms ? ` (${result.latency_ms}ms)` : ""}
          </span>
        );
      })()}
      {result?.reply && (
        <div className="basis-full rounded-lg border border-gray-800 bg-gray-950 p-3 text-sm text-gray-200">
          <p className="mb-1 text-xs text-gray-500">智能体回复</p>
          <p className="whitespace-pre-wrap break-words">{result.reply}</p>
        </div>
      )}
    </div>
  );
}
