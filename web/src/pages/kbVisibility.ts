import { Clock, Globe, Lock } from "lucide-react";

export const VIS: Record<string, { label: string; icon: typeof Lock; cls: string }> = {
  private: { label: "私有", icon: Lock, cls: "bg-gray-500/15 text-gray-300 border-gray-500/30" },
  pending: { label: "审核中", icon: Clock, cls: "bg-amber-500/15 text-amber-300 border-amber-500/30" },
  public: { label: "已上架", icon: Globe, cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" },
};

export const CHUNK_MODES: Record<"section" | "fixed", { label: string; hint: string }> = {
  section: { label: "按页 / 按标题", hint: "pdf 一页一块，Word / 网页按标题分节。有结构的文档用这个，引用能带页码和小节。" },
  fixed: { label: "固定长度", hint: "不看标题，每 1200 字切一块。表格、FAQ、聊天记录这种没有标题结构的资料用这个。" },
};
