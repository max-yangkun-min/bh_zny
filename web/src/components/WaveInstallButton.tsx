import { Check, Download, Loader2, Lock } from "lucide-react";
import WaterOverlay from "./WaterOverlay";

type Variant = "default" | "compact";

interface Props {
  installed: boolean;
  /** Externally controlled busy flag; set to true while the install animation plays. */
  busy?: boolean;
  /**
   * Skill is locked: user is forbidden from uninstalling it. Renders a
   * disabled "已安装" pill with a lock icon and ignores click handlers.
   * The "精选" badge itself lives in the parent card, not this button.
   */
  uninstallDisabled?: boolean;
  onInstall: () => Promise<void> | void;
  onUninstall?: () => Promise<void> | void;
  variant?: Variant;
  className?: string;
  /** Suppress click propagation (for buttons inside clickable cards). */
  stopPropagation?: boolean;
  /**
   * When true and busy, renders the water-rising overlay INSIDE the button
   * (for detail pages where the card itself doesn't animate). When false
   * (default), busy state just shows a compact spinner — use this when the
   * parent is drawing its own card-level WaterOverlay.
   */
  selfAnimate?: boolean;
}

/**
 * Install/uninstall toggle button. The water-rising animation itself lives
 * in the parent container via <WaterOverlay/>, so the whole card (not just
 * the button) can flood during install.
 */
export default function WaveInstallButton({
  installed,
  busy = false,
  uninstallDisabled = false,
  onInstall,
  onUninstall,
  variant = "default",
  className = "",
  stopPropagation = true,
  selfAnimate = false,
}: Props) {
  const compact = variant === "compact";

  async function handleClick(e: React.MouseEvent) {
    if (stopPropagation) {
      e.preventDefault();
      e.stopPropagation();
    }
    if (busy || uninstallDisabled) return;
    if (installed) {
      if (onUninstall) await onUninstall();
      return;
    }
    await onInstall();
  }

  const base = compact
    ? "text-xs px-2.5 py-1 rounded-md gap-1"
    : "text-sm px-3.5 py-1.5 rounded-lg gap-1.5";

  // Locked: system-preinstalled and the user is forbidden from removing it.
  // Render a disabled "已安装" pill with a lock icon and explanatory tooltip;
  // ignore install/uninstall handlers entirely.
  // Locked: dropped opacity-90 (was muddying contrast for no win); raised
  // border alpha 30→60 to clear the 3:1 boundary rule against the card bg
  // in dark mode. Light-mode pair flips to 700-text/100-bg/300-border for
  // ≥4.5:1 readability per WCAG 2.1 AA.
  if (uninstallDisabled) {
    return (
      <button
        type="button"
        disabled
        aria-disabled="true"
        title="系统精选 Skill，禁止卸载"
        className={`inline-flex items-center ${base} border border-emerald-500/60 bg-emerald-500/15 text-emerald-300 cursor-not-allowed light:border-emerald-600 light:bg-emerald-100 light:text-emerald-700 ${className}`}
      >
        <Lock className={compact ? "w-3 h-3" : "w-3.5 h-3.5"} />
        <span>已安装</span>
      </button>
    );
  }

  if (busy) {
    if (selfAnimate) {
      return (
        <button
          type="button"
          disabled
          aria-label="安装中"
          className={`wave-install-btn is-animating relative overflow-hidden inline-flex items-center ${base} border border-indigo-500/60 bg-indigo-500/15 text-indigo-200 disabled:cursor-wait light:border-indigo-600 light:bg-indigo-100 light:text-indigo-700 ${className}`}
        >
          <span className="relative z-10 inline-flex items-center gap-1.5">
            <Download className={compact ? "w-3 h-3" : "w-3.5 h-3.5"} />
            <span>安装中</span>
          </span>
          <WaterOverlay active />
        </button>
      );
    }
    return (
      <button
        type="button"
        disabled
        aria-label="安装中"
        className={`inline-flex items-center ${base} border border-emerald-400/60 bg-emerald-500/20 text-white shadow-sm disabled:cursor-wait light:bg-emerald-600 light:border-emerald-700 ${className}`}
      >
        <Loader2 className={`${compact ? "w-3 h-3" : "w-3.5 h-3.5"} animate-spin`} />
        <span>安装中</span>
      </button>
    );
  }

  if (installed) {
    return (
      <button
        type="button"
        onClick={handleClick}
        className={`inline-flex items-center ${base} border border-emerald-500/60 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25 transition-colors light:border-emerald-600 light:bg-emerald-100 light:text-emerald-700 light:hover:bg-emerald-200 ${className}`}
      >
        <Check className={compact ? "w-3 h-3" : "w-3.5 h-3.5"} />
        <span>已安装</span>
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={handleClick}
      className={`inline-flex items-center ${base} border border-indigo-500/60 bg-indigo-500/15 text-indigo-200 hover:bg-indigo-500/25 transition-colors light:border-indigo-600 light:bg-indigo-100 light:text-indigo-700 light:hover:bg-indigo-200 ${className}`}
    >
      <Download className={compact ? "w-3 h-3" : "w-3.5 h-3.5"} />
      <span>安装</span>
    </button>
  );
}
