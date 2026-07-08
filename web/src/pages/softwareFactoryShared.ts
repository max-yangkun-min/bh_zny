// 软件工厂列表页 / 详情页共享的展示辅助：分类 → 颜色 + 图标、难度中文、耗时文案。
// 纯辅助模块（无 JSX / 组件导出），供两个页面复用而不触发 fast-refresh 限制。

import {
  Bot,
  Layers,
  LayoutDashboard,
  PanelsTopLeft,
  SquareDashed,
  type LucideIcon,
} from "lucide-react";
import type { TemplateMeta } from "../api/softwareFactory";

export interface CategoryStyle {
  color: string;
  Icon: LucideIcon;
}

// 分类 id → 强调色 + 图标，和设计稿一致。未知分类回退到「自定义」灰。
const CATEGORY_STYLE: Record<string, CategoryStyle> = {
  agent: { color: "#8b5cf6", Icon: Bot },
  dashboard: { color: "#3b82f6", Icon: LayoutDashboard },
  admin: { color: "#10b981", Icon: PanelsTopLeft },
  fullstack: { color: "#f59e0b", Icon: Layers },
  custom: { color: "#9ca3af", Icon: SquareDashed },
};

export function categoryStyle(id?: string | null): CategoryStyle {
  return CATEGORY_STYLE[id ?? "custom"] ?? CATEGORY_STYLE.custom;
}

const DIFFICULTY_LABEL: Record<string, string> = {
  easy: "简单",
  medium: "中等",
  advanced: "进阶",
};

export function difficultyLabel(value?: string | null): string | null {
  if (!value) return null;
  return DIFFICULTY_LABEL[value] ?? value;
}

/** 卡片/详情底部的一行元信息：作者 · 难度 · 约 N 分钟（缺项自动省略）。 */
export function metaLine(meta: TemplateMeta): string {
  const parts: string[] = [];
  if (meta.author) parts.push(meta.author);
  const diff = difficultyLabel(meta.difficulty);
  if (diff) parts.push(diff);
  if (meta.estimated_minutes) parts.push(`约 ${meta.estimated_minutes} 分钟`);
  return parts.join(" · ");
}

/** demo_video 时长秒数 → m:ss。 */
export function formatDuration(seconds?: number | null): string | null {
  if (!seconds || seconds <= 0) return null;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}
