import { useContext } from "react";
import type { ReactNode } from "react";
import { EmbeddedPage } from "./pageStyles";

/** 列表/向导页统一页头：左对齐标题 + 副标题，右侧可选操作按钮（按新 .pen）。 */
export default function PageHeader({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle?: string;
  action?: ReactNode;
}) {
  const embedded = useContext(EmbeddedPage);
  if (embedded) {
    return (
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        {subtitle && <p className="text-[13px] text-gray-400">{subtitle}</p>}
        {action}
      </div>
    );
  }
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div>
        <h1 className="text-2xl font-bold text-gray-50">{title}</h1>
        {subtitle && (
          <p className="mt-1 text-sm text-gray-400">{subtitle}</p>
        )}
      </div>
      {action}
    </div>
  );
}

/** 页头主操作按钮的统一样式（蓝色实心）。 */
export const headerActionClass =
  "inline-flex items-center justify-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-blue-700";
