import { Clock, Globe, Lock } from "lucide-react";

export const VIS: Record<string, { label: string; icon: typeof Lock; cls: string }> = {
  private: { label: "私有", icon: Lock, cls: "bg-gray-500/15 text-gray-300 border-gray-500/30" },
  pending: { label: "审核中", icon: Clock, cls: "bg-amber-500/15 text-amber-300 border-amber-500/30" },
  public: { label: "已上架", icon: Globe, cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" },
};
