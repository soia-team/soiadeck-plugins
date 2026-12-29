import type { SVGProps } from "react";

type SvgIconProps = SVGProps<SVGSVGElement> & { size?: number };

function baseProps(size: number, props: SVGProps<SVGSVGElement>): SVGProps<SVGSVGElement> {
  return {
    width: size,
    height: size,
    viewBox: "0 0 20 20",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.6,
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": true,
    ...props,
  };
}

/** Device outline icon shared by the entry list, pane header, and empty state. */
export function SimPhoneOutlineIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <rect x="5" y="2.2" width="10" height="15.6" rx="2.2" />
      <path d="M8.5 15.2h3" />
    </svg>
  );
}

/** Recording icon rendered as a circle ring with a solid center dot (not a play triangle). */
export function RecIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <circle cx="10" cy="10" r="7.2" />
      <circle cx="10" cy="10" r="3.4" fill="currentColor" stroke="none" />
    </svg>
  );
}

/** Rotate icon rendered as a vertical phone with a turning arrow (not a refresh glyph). */
export function RotIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <rect x="3" y="6.5" width="7" height="11" rx="1.6" />
      <path d="M12.5 4.2a5.3 5.3 0 0 1 4.6 5.2" />
      <path d="m15.3 8 1.9 1.6 1.5-2" />
      <path d="M13 13.5h3.4a1 1 0 0 0 1-1" strokeDasharray="1.6 1.8" />
    </svg>
  );
}

export function HandIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="M8.2 10.5V4.8a1.1 1.1 0 1 1 2.2 0V9" />
      <path d="M10.4 8.6V3.9a1.1 1.1 0 1 1 2.2 0V9" />
      <path d="M12.6 8.8V5.2a1.1 1.1 0 1 1 2.2 0v5.5a5 5 0 0 1-5 5h-.4a4.6 4.6 0 0 1-3.8-2l-2.3-3.4a1.1 1.1 0 1 1 1.8-1.3L6.6 11V6.5a1.1 1.1 0 0 1 1.6-.9" />
    </svg>
  );
}

export function PencilIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="M13.6 3.5a1.8 1.8 0 0 1 2.5 2.5l-8.4 8.4-3.6.9.9-3.6z" />
      <path d="m12.1 5 2.5 2.5" />
    </svg>
  );
}

export function PowerIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="M10 3.2v6" />
      <path d="M6.2 5.4a6.2 6.2 0 1 0 7.6 0" />
    </svg>
  );
}

export function ChevronDownIcon({ size = 14, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="m5.5 7.5 4.5 4.5 4.5-4.5" />
    </svg>
  );
}

export function CheckIcon({ size = 14, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="m4.5 10.2 3.4 3.4 7.6-7.6" />
    </svg>
  );
}

export function StopSquareIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <rect x="5.2" y="5.2" width="9.6" height="9.6" rx="2" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function PhotoIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <rect x="3" y="4.2" width="14" height="11.6" rx="2" />
      <circle cx="7.3" cy="8.2" r="1.3" />
      <path d="m3.5 14 3.6-3.4 3.2 3 2.1-1.9 4 3.3" />
    </svg>
  );
}

export function HomeIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="M3.2 9.4 10 3.5l6.8 5.9" />
      <path d="M5.2 8.2v8.1h9.6V8.2" />
    </svg>
  );
}

export function MoreIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <circle cx="4.8" cy="10" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="10" cy="10" r="1.1" fill="currentColor" stroke="none" />
      <circle cx="15.2" cy="10" r="1.1" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function LockIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <rect x="4.5" y="9" width="11" height="7.6" rx="1.8" />
      <path d="M6.8 9V6.8a3.2 3.2 0 1 1 6.4 0V9" />
    </svg>
  );
}

export function MoonIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="M16.2 12.1A6.5 6.5 0 0 1 7.9 3.8a6.6 6.6 0 1 0 8.3 8.3z" />
    </svg>
  );
}

export function SunIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <circle cx="10" cy="10" r="3" />
      <path d="M10 2.8v1.6M10 15.6v1.6M2.8 10h1.6M15.6 10h1.6M4.9 4.9l1.1 1.1M14 14l1.1 1.1M4.9 15.1 6 14M14 6l1.1-1.1" />
    </svg>
  );
}

export function WarnIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="M10 3.4 17.5 16.5H2.5z" />
      <path d="M10 8v3.6M10 14h.01" />
    </svg>
  );
}

export function RefreshIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="M16 10a6 6 0 1 1-1.7-4.2" />
      <path d="M16 3.5v3h-3" />
    </svg>
  );
}

export function RestartIcon({ size = 16, ...props }: SvgIconProps) {
  return (
    <svg {...baseProps(size, props)}>
      <path d="M4.2 10a5.8 5.8 0 1 0 1.6-4" />
      <path d="M4.2 3.8v3h3" />
    </svg>
  );
}
