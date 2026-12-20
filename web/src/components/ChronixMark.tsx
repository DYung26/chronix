export function ChronixMark({ className = "w-7 h-7" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      {/* Outer precision bezel */}
      <circle
        cx="16"
        cy="16"
        r="13.5"
        stroke="currentColor"
        strokeOpacity="0.2"
        strokeWidth="1.25"
      />
      {/* Cardinal index ticks */}
      <line x1="16" y1="3.5" x2="16" y2="6" stroke="currentColor" strokeOpacity="0.55" strokeWidth="1.25" strokeLinecap="round" />
      <line x1="28.5" y1="16" x2="26" y2="16" stroke="currentColor" strokeOpacity="0.35" strokeWidth="1.25" strokeLinecap="round" />
      <line x1="16" y1="28.5" x2="16" y2="26" stroke="currentColor" strokeOpacity="0.35" strokeWidth="1.25" strokeLinecap="round" />
      <line x1="3.5" y1="16" x2="6" y2="16" stroke="currentColor" strokeOpacity="0.35" strokeWidth="1.25" strokeLinecap="round" />
      {/* Primary track arc (Amber) */}
      <path
        d="M 16 6.5 A 9.5 9.5 0 0 1 24.8 19.6"
        stroke="var(--primary)"
        strokeWidth="2.4"
        strokeLinecap="round"
      />
      {/* Secondary parallel track arc (Verdigris Teal) */}
      <path
        d="M 21.8 23.6 A 9.5 9.5 0 0 1 7.6 11.4"
        stroke="var(--secondary)"
        strokeWidth="2"
        strokeLinecap="round"
      />
      {/* Chronograph needle */}
      <line
        x1="16"
        y1="16"
        x2="21.2"
        y2="10.8"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
      />
      <circle cx="16" cy="16" r="2.1" fill="var(--primary)" />
    </svg>
  );
}
