// Guard: an SVG figure from brain-bbqs/bbqs-standards with active content never reaches the site.
//
// WHY. The WG-Standards pages embed SVG figures with <object> so that the links in them can be
// followed (src/pages/StandardsDoc.tsx; index.html's CSP allows object-src 'self'). Unlike <img>,
// <object> runs the SVG as a document with this site's origin, so a script in a figure would run
// as the site. scripts/fetch-standards-docs.mjs refuses such figures at build time. Its first
// check was one regular expression, which let through a link rewritten by SMIL animation, a
// scheme written with character references, a scheme split by a tab, and a scheme hidden in a
// DTD entity. Each case below failed against that expression.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { activeSvgReason } from "../../scripts/lib/svg-active-content.mjs";

const svg = (body, prolog = "") =>
  `<?xml version="1.0"?>${prolog}<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">${body}</svg>`;

const ACTIVE = {
  "script element": svg(`<script>alert(1)</script>`),
  "event handler": svg(`<rect onclick="alert(1)" width="1" height="1"/>`),
  "foreignObject": svg(`<foreignObject><div/></foreignObject>`),
  "javascript href": svg(`<a href="javascript:alert(1)"><text>x</text></a>`),
  "javascript xlink:href": svg(`<a xlink:href=" javascript:alert(1)"><text>x</text></a>`),
  "non-image data URL": svg(`<a href="data:text/html,<b>x</b>"><text>x</text></a>`),
  "SMIL set rewrites href": svg(`<a href="#"><set attributeName="href" to="javascript:alert(1)"/><text>x</text></a>`),
  "SMIL animate rewrites xlink:href": svg(
    `<a xlink:href="#"><animate attributeName="xlink:href" values="javascript:alert(1)"/><text>x</text></a>`,
  ),
  "decimal character references": svg(`<a href="&#106;avascript:alert(1)"><text>x</text></a>`),
  "hex character references": svg(`<a href="&#x6A;&#x61;vascript:alert(1)"><text>x</text></a>`),
  "tab inside the scheme": svg(`<a href="java\tscript:alert(1)"><text>x</text></a>`),
  "scheme in a DTD entity": svg(
    `<a href="&js;alert(1)"><text>x</text></a>`,
    `<!DOCTYPE svg [<!ENTITY js "javascript:">]>`,
  ),
};

const SAFE = {
  "plain shapes": svg(`<rect width="10" height="10" fill="#fff"/>`),
  "https link": svg(`<a href="https://bids.neuroimaging.io/"><text>BIDS</text></a>`),
  "relative link": svg(`<a xlink:href="../charter/index.md#goals"><text>Charter</text></a>`),
  "in-page link": svg(`<a href="#layer-2"><text>Layer 2</text></a>`),
  "embedded raster image": svg(`<image href="data:image/png;base64,iVBORw0KGgo="/>`),
  "Illustrator namespace entities": svg(
    `<a href="&ns_site;"><text>site</text></a>`,
    `<!DOCTYPE svg [<!ENTITY ns_svg "http://www.w3.org/2000/svg"><!ENTITY ns_site "https://example.org/">]>`,
  ),
  "word containing 'on' before an equals sign in text": svg(`<text>condition = 1</text>`),
};

for (const [name, text] of Object.entries(ACTIVE)) {
  test(`refuses an SVG with active content: ${name}`, () => {
    assert.ok(activeSvgReason(text), `${name} should be refused`);
  });
}

for (const [name, text] of Object.entries(SAFE)) {
  test(`accepts an SVG without active content: ${name}`, () => {
    assert.equal(activeSvgReason(text), null);
  });
}

test("the standards fetch script uses this check, not a copy of its own", () => {
  const script = readFileSync(
    fileURLToPath(new URL("../../scripts/fetch-standards-docs.mjs", import.meta.url)),
    "utf8",
  );
  assert.match(script, /from "\.\/lib\/svg-active-content\.mjs"/);
  assert.match(script, /activeSvgReason\(/);
  assert.doesNotMatch(script, /const ACTIVE_SVG\s*=/);
});
