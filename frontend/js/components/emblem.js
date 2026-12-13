/* Agentics OS signature 3D visual identity.
 *
 * Pure SVG + CSS 3D. No WebGL, no runtime dependency and no main-thread loop:
 * the slow rotation is entirely compositor-friendly CSS. `prefers-reduced-
 * motion` turns everything static, and the markup is decorative only.
 */

let sequence = 0;

function nextId(prefix) {
  sequence += 1;
  return `${prefix}-${sequence}`;
}

export function emblemMarkup({ className = "", label = "Agentics OS" } = {}) {
  const id = nextId("emblem");
  return `<svg class="ao-emblem ${className}" viewBox="0 0 64 64" fill="none" role="img" aria-label="${escapeAttr(
    label,
  )}">
    <defs>
      <linearGradient id="${id}-face" x1="10" y1="8" x2="54" y2="57" gradientUnits="userSpaceOnUse">
        <stop stop-color="#7fa2ff"/>
        <stop offset=".48" stop-color="#6f7dff"/>
        <stop offset="1" stop-color="#8b5cf6"/>
      </linearGradient>
      <linearGradient id="${id}-top" x1="14" y1="9" x2="50" y2="34" gradientUnits="userSpaceOnUse">
        <stop stop-color="#dbe5ff" stop-opacity=".92"/>
        <stop offset=".55" stop-color="#9cb6ff" stop-opacity=".7"/>
        <stop offset="1" stop-color="#7c6bff" stop-opacity=".5"/>
      </linearGradient>
      <linearGradient id="${id}-left" x1="9" y1="19" x2="32" y2="58" gradientUnits="userSpaceOnUse">
        <stop stop-color="#3f5bd6"/>
        <stop offset="1" stop-color="#281c63"/>
      </linearGradient>
      <linearGradient id="${id}-right" x1="55" y1="19" x2="32" y2="58" gradientUnits="userSpaceOnUse">
        <stop stop-color="#5943c9"/>
        <stop offset="1" stop-color="#231a55"/>
      </linearGradient>
      <radialGradient id="${id}-core" cx="32" cy="31" r="13" gradientUnits="userSpaceOnUse">
        <stop stop-color="#f2f6ff"/>
        <stop offset=".34" stop-color="#9db9ff"/>
        <stop offset="1" stop-color="#6d5cf6" stop-opacity=".12"/>
      </radialGradient>
    </defs>
    <path d="M32 4.6 55.2 18v28L32 59.4 8.8 46V18L32 4.6Z" fill="url(#${id}-face)" opacity=".92"/>
    <path d="M32 4.6 55.2 18 32 31.6 8.8 18 32 4.6Z" fill="url(#${id}-top)"/>
    <path d="M8.8 18 32 31.6v27.8L8.8 46V18Z" fill="url(#${id}-left)" opacity=".92"/>
    <path d="M55.2 18 32 31.6v27.8L55.2 46V18Z" fill="url(#${id}-right)" opacity=".88"/>
    <path d="M32 4.6 55.2 18 32 31.6 8.8 18 32 4.6Z" stroke="#c8d7ff" stroke-opacity=".5" stroke-width=".8"/>
    <path d="M32 31.6v27.8M8.8 18v28M55.2 18v28" stroke="#aab9ff" stroke-opacity=".22" stroke-width=".7"/>
    <circle cx="32" cy="31.4" r="9.2" fill="url(#${id}-core)" opacity=".85"/>
    <circle cx="32" cy="31.4" r="9.2" stroke="#e2e9ff" stroke-opacity=".7" stroke-width="1"/>
    <circle cx="32" cy="31.4" r="13.4" stroke="#a9c0ff" stroke-opacity=".3" stroke-width=".9"/>
    <circle cx="47" cy="19.6" r="1.5" fill="#e7eeff"/>
    <circle cx="17" cy="42.4" r="1.3" fill="#b7a6ff"/>
    <circle cx="46.4" cy="43" r="1.1" fill="#8fb2ff" opacity=".8"/>
  </svg>`;
}

function particles(count = 14) {
  const rows = [];
  for (let index = 0; index < count; index += 1) {
    const angle = (index / count) * Math.PI * 2;
    const radius = 38 + (index % 4) * 9;
    const x = 50 + Math.cos(angle) * radius;
    const y = 50 + Math.sin(angle) * radius * 0.72;
    const size = index % 3 === 0 ? 3 : 2;
    const delay = (index * 0.47).toFixed(2);
    rows.push(
      `<span class="core-particle" style="--x:${x.toFixed(1)}%;--y:${y.toFixed(1)}%;--s:${size}px;--d:${delay}s"></span>`,
    );
  }
  return rows.join("");
}

/** The single signature 3D centerpiece used on the Command Center. */
export function commandCoreMarkup({ className = "" } = {}) {
  return `<div class="command-core ${className}" role="img" aria-label="Agentics OS intelligent digital core">
    <div class="core-stage">
      <div class="core-halo"></div>
      <div class="core-ring core-ring-a"></div>
      <div class="core-ring core-ring-b"></div>
      <div class="core-ring core-ring-c"></div>
      <div class="core-orb">
        <svg viewBox="0 0 100 100" aria-hidden="true">
          <defs>
            <radialGradient id="core-orb-fill" cx="38" cy="32" r="66" gradientUnits="userSpaceOnUse">
              <stop stop-color="#cddcff" stop-opacity=".9"/>
              <stop offset=".34" stop-color="#7f9cff" stop-opacity=".72"/>
              <stop offset=".7" stop-color="#6b5cf6" stop-opacity=".36"/>
              <stop offset="1" stop-color="#2a1c63" stop-opacity=".06"/>
            </radialGradient>
            <linearGradient id="core-line" x1="14" y1="20" x2="88" y2="82" gradientUnits="userSpaceOnUse">
              <stop stop-color="#a9c0ff" stop-opacity=".85"/>
              <stop offset="1" stop-color="#8b5cf6" stop-opacity=".12"/>
            </linearGradient>
          </defs>
          <circle cx="50" cy="50" r="35" fill="url(#core-orb-fill)"/>
          <circle cx="50" cy="50" r="35" stroke="#c6d5ff" stroke-opacity=".45" stroke-width=".8"/>
          <circle cx="50" cy="50" r="24" stroke="#c6d5ff" stroke-opacity=".28" stroke-width=".7"/>
          <path d="M28 33 52 44 74 31M24 59 48 52 70 64M39 19 48 52 62 82M71 22 48 52 26 78" stroke="url(#core-line)" stroke-width=".8"/>
          <g fill="#dfe8ff">
            <circle cx="28" cy="33" r="1.9"/>
            <circle cx="74" cy="31" r="1.6"/>
            <circle cx="24" cy="59" r="1.4"/>
            <circle cx="70" cy="64" r="1.8"/>
            <circle cx="39" cy="19" r="1.3"/>
            <circle cx="62" cy="82" r="1.5"/>
            <circle cx="71" cy="22" r="1.2"/>
            <circle cx="26" cy="78" r="1.4"/>
          </g>
          <circle cx="50" cy="50" r="11" fill="#e8f0ff" opacity=".88"/>
          <circle cx="50" cy="50" r="17" stroke="#eef3ff" stroke-opacity=".38" stroke-width="1"/>
        </svg>
      </div>
      <div class="core-particles">${particles()}</div>
      <div class="core-shadow"></div>
    </div>
  </div>`;
}

function escapeAttr(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}
