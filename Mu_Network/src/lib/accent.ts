/**
 * A text-safe version of a team colour: mix toward ink until it clears 4.5:1 on every
 * background the accent is drawn on.
 *
 * Input: a team colour as `#rgb` or `#rrggbb` (the leading `#` is optional; case and
 * surrounding whitespace are ignored). Anything unparseable returns `#101114`.
 *
 * Target: WCAG 2.x contrast of at least 4.5:1 on all of the surfaces that carry accent text,
 * not just `--paper` — paper `#f4f3f0`, white `#ffffff`, the schedule-row hover `#f6f5f2`, the
 * completed-row tint `#f0efec`, the selected career row `#fdedef` and the `.bye-week` tint
 * `#ebeae7`. The darkest of them (`#ebeae7`) is the binding case; checking all of them keeps
 * the function honest if a tint changes (M-0968 U5 F1).
 *
 * Blending is toward `#101114` (the `--ink` token) only. Every surface above is light, so
 * lightening a colour lowers its contrast on all of them: the earlier toward-white fallback
 * could never win and was dead code (measured: 0 of 636,056 RGB inputs took it).
 *
 * Worst case: `#101114`, the last blend step toward ink.
 *
 * Pure: no React, no DOM, no side effects.
 */

const SURFACES = ["#f4f3f0", "#ffffff", "#f6f5f2", "#f0efec", "#fdedef", "#ebeae7"];
const INK = "#101114";
const TARGET_RATIO = 4.5;

type Rgb = [number, number, number];

function parseHex(hex: string): Rgb | null {
  const cleaned = String(hex ?? "").trim().replace(/^#/, "").toLowerCase();
  if (!/^([0-9a-f]{3}|[0-9a-f]{6})$/.test(cleaned)) return null;
  const expanded =
    cleaned.length === 3
      ? cleaned.split("").map((c) => c + c).join("")
      : cleaned;
  return [
    parseInt(expanded.slice(0, 2), 16),
    parseInt(expanded.slice(2, 4), 16),
    parseInt(expanded.slice(4, 6), 16),
  ];
}

function toHex([r, g, b]: Rgb): string {
  return `#${[r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

/** WCAG 2.x relative luminance of an sRGB colour. */
function luminance([r, g, b]: Rgb): number {
  const channel = (value: number) => {
    const c = value / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** WCAG 2.x contrast ratio between two colours, 1 to 21. */
function contrast(a: Rgb, b: Rgb): number {
  const la = luminance(a);
  const lb = luminance(b);
  const lighter = Math.max(la, lb);
  const darker = Math.min(la, lb);
  return (lighter + 0.05) / (darker + 0.05);
}

/** Blend `from` toward `to` by `t` (0 to 1), rounding each channel. */
function mix(from: Rgb, to: Rgb, t: number): Rgb {
  return [
    Math.round(from[0] + (to[0] - from[0]) * t),
    Math.round(from[1] + (to[1] - from[1]) * t),
    Math.round(from[2] + (to[2] - from[2]) * t),
  ];
}

/** True when `colour` clears the target on every surface, the tightest one included. */
function clearsEverySurface(colour: Rgb, surfaces: Rgb[]): boolean {
  return surfaces.every((surface) => contrast(colour, surface) >= TARGET_RATIO);
}

/** Index (0-20) of the first 5 % step toward `to` that clears the target everywhere, or -1. */
function firstPassingStep(start: Rgb, to: Rgb, surfaces: Rgb[]): number {
  for (let step = 1; step <= 20; step += 1) {
    if (clearsEverySurface(mix(start, to, step / 20), surfaces)) return step;
  }
  return -1;
}

export function accentText(hex: string): string {
  const start = parseHex(hex);
  if (!start) return INK;

  const surfaces = SURFACES.map((surface) => parseHex(surface) as Rgb);

  // Already readable on every surface: keep the team colour untouched.
  if (clearsEverySurface(start, surfaces)) return toHex(start);

  const ink = parseHex(INK) as Rgb;
  const inkStep = firstPassingStep(start, ink, surfaces);

  return inkStep === -1 ? INK : toHex(mix(start, ink, inkStep / 20));
}
