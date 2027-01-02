export function Mark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden className={className}>
      <rect x="2" y="9" width="3.6" height="6" rx="1.2" className="fill-start" />
      <rect x="7.4" y="3" width="3.6" height="18" rx="1.2" className="fill-cyan" />
      <rect x="12.8" y="7" width="3.6" height="10" rx="1.2" className="fill-cyan" />
      <rect x="18.2" y="5" width="3.6" height="14" rx="1.2" className="fill-ink" />
    </svg>
  );
}
