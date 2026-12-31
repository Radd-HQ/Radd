/** RADD-1429: the permission inspector names a PRINCIPAL carrier. A role granted to Signed-in
 *  users (spec 121) reaches every account; the inspector's query used to omit it, so an atom the
 *  person demonstrably held had no explanation. The server now attributes it `via: principal`
 *  with the principal's name, and the source label + atom tooltip say so. Built SPA over a
 *  fixture API (no backend), measured, not eyeballed. */
import assert from "node:assert/strict";
import { mkdtemp } from "node:fs/promises";
import { openBrowser, outputPath, until } from "./lib/cdp.mjs";
import { sendJson, serveBuiltSpa } from "./lib/spa-server.mjs";

const admin = { id: "u-admin", name: "Admin", email: "admin@example.test", instance_role: "admin",
  active: true, source: "local", last_login_at: null, permissions: ["*"] };
const member = { id: "u-member", name: "Pat Member", email: "pat@example.test", instance_role: "member",
  active: true, source: "local", last_login_at: null, mfa_enabled: false };
const atom = (permission, extra) => ({ permission, implied: false, scope: "global", via_team: null,
  via_group: null, group_path: null, scope_label: null, ...extra });
const sources = [
  atom("item.read", { kind: "baseline", role_name: null, role_id: "r-baseline", via: null }),
  // Held because everyone signed in holds it: the RADD-1429 case.
  atom("item.create", { kind: "role", role_name: "Contributors", role_id: "r-contrib", via: "principal",
    via_principal: "Signed-in users" }),
  // Held directly: the control — no carrier text.
  atom("cycle.create", { kind: "role", role_name: "Painters", role_id: "r-paint", via: "grant" }),
];
const access = { resources: [], memberships: [], summary: { readable_projects: 1, updatable_projects: 0,
  own_readable_projects: 0, own_updatable_projects: 0, total_projects: 1, readable_spaces: null, total_spaces: null } };
const requested = [];

const spa = await serveBuiltSpa((req, res, url) => {
  const p = url.pathname;
  if (!p.startsWith("/api/")) return false;
  requested.push(p);
  if (p.endsWith("/auth/me")) return sendJson(res, admin), true;
  if (p.includes("capabilities")) return sendJson(res, { capabilities: [], plugins: [], remotes: [], nav: [], widget_types: [], view_types: [] }), true;
  if (p.endsWith(`/users/${member.id}/permissions`)) return sendJson(res, sources), true;
  if (p.endsWith(`/users/${member.id}/access`)) return sendJson(res, access), true;
  if (p.endsWith("/users")) { res.writeHead(200, { "content-type": "application/json", "x-total-count": "1" }); res.end(JSON.stringify([member])); return true; }
  if (p.includes("/role-grants")) { res.writeHead(200, { "content-type": "application/json", "x-total-count": "0" }); res.end("[]"); return true; }
  if (p.includes("notifications")) return sendJson(res, { items: [], notifications: [], unread_count: 0, total: 0 }), true;
  if (p.endsWith("/summary")) return sendJson(res, { total: 0, related_count: 0, permissions: [] }), true;
  if (p.includes("preferences")) return sendJson(res, {}), true;
  return sendJson(res, []), true;
});

let browser;
const checks = [];
try {
  browser = await openBrowser({ port: 18845, profile: await mkdtemp("/tmp/radd-inspector-principal-"), scale: 1 });
  const s = browser.session;
  const text = (t) => s.eval(`document.body.innerText.includes(${JSON.stringify(t)})`);
  await s.navigate(spa.origin + "/settings/users");
  await until(s, () => text(member.email), "the member's row");
  await s.eval(`document.querySelector('[aria-label="Roles held by ${member.name}"]').click()`);
  await until(s, () => text("Contributors"), "the inspector resolved the member's atoms");
  assert(requested.some((p) => p.endsWith(`/users/${member.id}/permissions`)), "permissions were fetched");

  // 1. The source label names the principal, and it takes up space (not an empty span).
  const label = await s.eval(`(() => {
    const el = Array.from(document.querySelectorAll('span')).find(e => e.textContent === ' granted to Signed-in users');
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { width: r.width, height: r.height, line: el.parentElement.innerText };
  })()`);
  assert(label, "a ' granted to Signed-in users' span exists");
  assert(label.width > 40 && label.height > 8, `the label is laid out (${label.width}x${label.height})`);
  assert.equal(label.line, "Contributors granted to Signed-in users");
  checks.push("the Contributors source reads 'granted to Signed-in users'");

  // 2. The atom tooltip explains the channel.
  const title = await s.eval(`Array.from(document.querySelectorAll('span[title]')).find(e => e.textContent === 'item.create')?.title ?? null`);
  assert(title && title.includes("Granted to Signed-in users — held because everyone in that set holds it."), `tooltip: ${title}`);
  checks.push("the item.create atom's tooltip names the principal");

  // 3. Control: a directly held role carries no principal text, and nothing says 'granted to ?'.
  assert(!(await text("Painters granted to")), "the direct grant has no carrier suffix");
  assert(!(await text("granted to ?")), "no unnamed carrier");
  const painters = await s.eval(`Array.from(document.querySelectorAll('span[title]')).find(e => e.textContent === 'cycle.create')?.title ?? ''`);
  assert(painters.includes("Granted instance-wide."), `direct tooltip: ${painters}`);
  checks.push("a directly held role still reads as granted instance-wide");

  await s.screenshot(outputPath("radd-inspector-principal.png"));
  console.log(JSON.stringify({ passed: true, checks }));
} finally {
  if (browser) await browser.close();
  await spa.close();
}
