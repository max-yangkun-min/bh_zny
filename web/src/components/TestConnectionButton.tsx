import { useState } from "react";
import { PlugZap } from "lucide-react";
import { testResource } from "../api/resourceClient";
import type { TestResult } from "../api/resourceTypes";

// 「测试连接」按钮 + 内联结果。target={id} 测已存资源（结果落库）。
// onTested 让详情页测完刷新徽章。
export function TestConnectionButton({
  target,
  onTested,
  className,
}: {
  target: { id: number };
  onTested?: (r: TestResult) => void;
  className?: string;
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
    <span className={`inline-flex items-center gap-2 ${className ?? ""}`}>
      <button
        type="button"
        onClick={run}
        disabled={testing}
        className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:opacity-50"
      >
        <PlugZap className="h-4 w-4" />
        {testing ? "测试中…" : "测试连接"}
      </button>
      {result && (
        <span className={`text-sm ${result.ok ? "text-green-600" : "text-red-600"}`}>
          {result.ok ? "✓" : "✗"} {result.message}
          {result.latency_ms ? ` (${result.latency_ms}ms)` : ""}
        </span>
      )}
    </span>
  );
}
