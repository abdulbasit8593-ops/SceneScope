/** The M3 expressive loading indicator (premade web component), sized in px. */
export function Spinner({ size = 24, slot, className }: { size?: number; slot?: string; className?: string }) {
  return <m3-loading-indicator slot={slot} className={className} style={{ '--md-comp-loading-indicator-size': `${size}px` }} />;
}

export function Loading({ label, size = 48 }: { label?: string; size?: number }) {
  return (
    <div className="loading" role="status" aria-live="polite">
      <Spinner size={size} />
      {label && <span className="loading-label">{label}</span>}
    </div>
  );
}
