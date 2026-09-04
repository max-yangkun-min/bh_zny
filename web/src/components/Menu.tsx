import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { headerActionClass } from "./PageHeader";

/** 极简下拉菜单：一个触发按钮 + 一个绝对定位面板，点外面或选中一项就收起。 */
export function Menu({
  label,
  ariaLabel,
  icon,
  children,
  primary = false,
  align = "left",
}: {
  label: string;
  /** label 为空（只有图标）时给屏幕阅读器用 */
  ariaLabel?: string;
  icon?: ReactNode;
  children: ReactNode;
  primary?: boolean;
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      triggerRef.current?.focus(); // 键盘用户 Esc 关菜单后焦点回到触发按钮，别掉回 body
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        className={primary ? headerActionClass : "inline-flex items-center gap-1.5 rounded-lg border border-gray-700 px-3 py-2 text-sm text-gray-200 hover:bg-gray-800"}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label || ariaLabel}
        title={label ? undefined : ariaLabel}
      >
        {icon}
        {label && <span>{label}</span>}
        {label && <ChevronDown className="h-3.5 w-3.5 opacity-70" />}
      </button>
      {open && (
        <div
          role="menu"
          onClick={() => {
            setOpen(false);
            triggerRef.current?.focus(); // 选中一项收起后焦点也回触发按钮
          }}
          className={`absolute z-40 mt-1 min-w-[12rem] rounded-lg border border-gray-800 bg-gray-900 py-1 shadow-lg ${align === "right" ? "right-0" : "left-0"}`}>
          {children}
        </div>
      )}
    </div>
  );
}

export function MenuItem({
  icon,
  children,
  onClick,
  disabled = false,
  danger = false,
  hint,
}: {
  icon?: ReactNode;
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  danger?: boolean;
  hint?: string;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={onClick}
      disabled={disabled}
      title={hint}
      className={`flex w-full items-center gap-2 px-3 py-2 text-left text-sm disabled:opacity-50 ${danger ? "text-red-300 hover:bg-red-950/40" : "text-gray-200 hover:bg-gray-800"}`}
    >
      {icon}
      <span>{children}</span>
    </button>
  );
}
