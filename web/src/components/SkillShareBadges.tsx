import type { ShareSource } from "../api/types";

const sourceStyle: Record<ShareSource, { label: string; hint: string; color: string }> = {
  company: { label: "全公司", hint: "分享到全公司", color: "bg-blue-500/15 text-blue-300 light:bg-blue-100 light:text-blue-700" },
  team: { label: "小组", hint: "通过你所属的小组分享", color: "bg-violet-500/15 text-violet-300 light:bg-violet-100 light:text-violet-700" },
  direct: { label: "直接分享", hint: "直接分享给你", color: "bg-amber-500/15 text-amber-300 light:bg-amber-100 light:text-amber-700" },
};

export default function SkillShareBadges({ sources = [], ribbon = false }: { sources?: ShareSource[]; ribbon?: boolean }) {
  return (
    <div className="flex flex-wrap gap-1" aria-label="分享来源">
      {sources.map((source) => {
        const style = sourceStyle[source];
        return (
          <span key={source} title={style.hint}
            className={`inline-flex items-center text-[10px] font-medium ${ribbon ? "py-1 pl-[18px] pr-5" : "rounded px-2 py-0.5"} ${style.color}`}
            style={ribbon ? { clipPath: "polygon(0 0, 100% 0, calc(100% - 8px) 100%, 0 100%)" } : undefined}>
            {style.label}
          </span>
        );
      })}
    </div>
  );
}
