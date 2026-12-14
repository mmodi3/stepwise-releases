// Line icons for the window's controls, drawn at 16px on a 16-unit grid. Decorative: the button
// that holds one always has its own label.

const PATHS = {
  gear: "M8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5ZM6.9 1.5h2.2l.4 1.7 1.2.7 1.7-.5 1.1 1.9-1.3 1.2v1.4l1.3 1.2-1.1 1.9-1.7-.5-1.2.7-.4 1.7H6.9l-.4-1.7-1.2-.7-1.7.5-1.1-1.9 1.3-1.2V7.3L2.5 6.1l1.1-1.9 1.7.5 1.2-.7Z",
  sun: "M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM8 1v1.6M8 13.4V15M1 8h1.6M13.4 8H15M3.05 3.05l1.13 1.13M11.82 11.82l1.13 1.13M3.05 12.95l1.13-1.13M11.82 4.18l1.13-1.13",
  moon: "M13.5 9.6A5.8 5.8 0 0 1 6.4 2.5a5.8 5.8 0 1 0 7.1 7.1Z",
  keys: "M2 4.5h12a.5.5 0 0 1 .5.5v6a.5.5 0 0 1-.5.5H2a.5.5 0 0 1-.5-.5V5a.5.5 0 0 1 .5-.5ZM4 7h.01M6.5 7h.01M9 7h.01M11.5 7h.01M5 9.2h6",
  close: "M4 4l8 8M12 4l-8 8",
  back: "M10 3.5 5.5 8l4.5 4.5",
  widen: "M2.5 2.5v11M13.5 8H6M9 5 6 8l3 3",
  narrow: "M13.5 2.5v11M2.5 8H10M7 5l3 3-3 3",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name }: { name: IconName }) {
  return (
    <svg className="icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}

/** The app's mark: plan steps climbing to a checked one, as on the app icon. */
export function Mark({ size = 20 }: { size?: number }) {
  return (
    <svg className="mark" viewBox="0 0 24 24" width={size} height={size} aria-hidden="true">
      <rect x="0.5" y="0.5" width="23" height="23" rx="6" className="mark-ground" />
      <path d="M5.5 17.5 10 13.6l4.5-3.8L18 7" className="mark-path" />
      <rect x="3.6" y="15.6" width="3.8" height="3.8" rx="1.1" className="mark-step" />
      <rect x="8.1" y="11.7" width="3.8" height="3.8" rx="1.1" className="mark-step" />
      <rect x="12.6" y="7.9" width="3.8" height="3.8" rx="1.1" className="mark-step" />
      <circle cx="18" cy="6.5" r="3" className="mark-goal" />
    </svg>
  );
}

/** "Stepwise" with its mark: the first thing in every window's bar. */
export function Brand() {
  return (
    <span className="brand">
      <Mark />
      <strong>Stepwise</strong>
    </span>
  );
}
