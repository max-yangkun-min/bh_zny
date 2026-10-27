import { ChevronDown } from "lucide-react";
import type { SelectHTMLAttributes } from "react";

/** 统一样式的下拉：去掉浏览器自带外观，右侧自己画箭头（原生 select 在各浏览器里长得不一样）。 */
export default function Select({ className = "", ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <span className={`relative inline-flex ${className}`}>
      <select
        {...props}
        className="w-full appearance-none rounded-lg border border-gray-700 bg-gray-900 py-1.5 pl-3 pr-8 text-[13px] text-gray-200 hover:border-gray-500 focus:border-blue-500 focus:outline-none disabled:opacity-50"
      />
      <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-500" />
    </span>
  );
}
