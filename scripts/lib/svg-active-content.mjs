// Decides whether an SVG figure has active content: anything that runs a script, or sends a click
// to a script URL, once the SVG is embedded with <object> (src/pages/StandardsDoc.tsx). Unlike
// <img>, <object> runs the SVG as a document with this site's origin.
//
// Used by scripts/fetch-standards-docs.mjs, which refuses such a figure, and pinned by
// tests/guards/standards-svg-active-content.test.mjs. The first version was one regular expression
// over the raw text. It missed a link rewritten by SMIL animation (<set attributeName="href"
// to="javascript:...">), a scheme written with character references (&#106;avascript:), a scheme
// split by a tab, and a scheme hidden in a DTD entity. So URL values are now checked the way a
// browser reads them: entities expanded, references decoded, whitespace dropped.

// Elements that run a script or embed another document.
const ACTIVE_ELEMENT = /<(?:script|foreignObject|iframe|embed|object|handler|listener)\b/i;
// An event-handler attribute on any element: onload=, onclick=, onbegin=, ...
const EVENT_ATTRIBUTE = /<[^>]*\son[a-z]+\s*=/i;
// SMIL animation that changes where a link goes after the file was checked.
const ANIMATED_LINK = /<(?:set|animate)\b[^>]*\battributeName\s*=\s*["']\s*(?:xlink:)?href\s*["']/i;
// href, xlink:href and src values. XML requires quoted attributes, so unquoted ones cannot occur
// in an SVG that renders.
const URL_ATTRIBUTE = /(?:^|[\s:])(?:href|src)\s*=\s*(?:"([^"]*)"|'([^']*)')/gi;
// Internal DTD entities, which an SVG may declare and use inside attribute values.
const ENTITY_DECLARATION = /<!ENTITY\s+([A-Za-z_][\w.-]*)\s+(?:"([^"]*)"|'([^']*)')\s*>/g;

function codePoint(n) {
  return Number.isInteger(n) && n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : "";
}

/** Replaces each `&name;` with the value of the internal entity the SVG declares for it. */
function expandEntities(svg) {
  const entities = new Map();
  for (const m of svg.matchAll(ENTITY_DECLARATION)) entities.set(m[1], m[2] ?? m[3]);
  if (entities.size === 0) return svg;
  let text = svg;
  // Entities may refer to other entities; a few passes cover any figure a tool would export.
  for (let pass = 0; pass < 4; pass++) {
    text = text.replace(/&([A-Za-z_][\w.-]*);/g, (ref, name) => (entities.has(name) ? entities.get(name) : ref));
  }
  return text;
}

/** The URL a browser acts on: references decoded, whitespace and control characters dropped. */
function normalizeUrl(value) {
  return value
    .replace(/&#x([0-9a-f]+);?/gi, (_, hex) => codePoint(parseInt(hex, 16)))
    .replace(/&#(\d+);?/g, (_, dec) => codePoint(Number(dec)))
    .replace(/&colon;/gi, ":")
    .replace(/&(?:tab|newline);/gi, "")
    .replace(/[\u0000- \u007f]/g, "")
    .toLowerCase();
}

function isActiveUrl(value) {
  const url = normalizeUrl(value);
  return /^(?:javascript|vbscript):/.test(url) || (url.startsWith("data:") && !url.startsWith("data:image/"));
}

/** Why an SVG is active, or null when it is safe to embed with <object>. */
export function activeSvgReason(svg) {
  const text = expandEntities(svg);
  if (ACTIVE_ELEMENT.test(text)) return "a script or embedded-document element";
  if (EVENT_ATTRIBUTE.test(text)) return "an event-handler attribute";
  if (ANIMATED_LINK.test(text)) return "an animation that rewrites a link";
  for (const m of text.matchAll(URL_ATTRIBUTE)) {
    const value = m[1] ?? m[2];
    if (isActiveUrl(value)) return `a script or data URL (${value.slice(0, 40)})`;
  }
  return null;
}
