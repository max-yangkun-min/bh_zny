/**
 * Rising-water animation overlay. Absolutely positions itself over the
 * nearest positioned ancestor (make sure the parent has `position: relative`
 * + `overflow-hidden`).
 *
 * Renders three layers stacked:
 *   wave-body    — solid emerald fill
 *   wave-crest-b — slower parallax wave
 *   wave-crest-a — faster parallax wave
 *
 * Keyframes live in src/index.css (wave-rise, wave-slide-a, wave-slide-b).
 */
export default function WaterOverlay({ active }: { active: boolean }) {
  if (!active) return null;
  return (
    <span
      className="wave-install-water pointer-events-none absolute inset-0"
      aria-hidden="true"
    >
      <span className="wave-body" />
      <span className="wave-crest wave-b" />
      <span className="wave-crest wave-a" />
    </span>
  );
}
