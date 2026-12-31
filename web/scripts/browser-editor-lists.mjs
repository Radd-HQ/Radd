/** Lists in the editor, in a real browser over synthetic HTTP fixtures — never a real instance.
 *
 *  Loading and saving (RADD-1590): a list in a saved description is there when the editor opens
 *  and is not reformatted by a save; a list a shared page stored in the older form still builds
 *  (y-prosemirror DELETES from the shared document any node that does not).
 *
 *  Editing (RADD-1587): the list buttons toggle and convert; Backspace, Delete and Enter leave,
 *  join and delete the way a list is expected to.
 */
import assert from "node:assert/strict";
import {mkdtemp} from "node:fs/promises";
import {openBrowser, sleep, until} from "./lib/cdp.mjs";
import {CORE_PLUGINS} from "./lib/core-plugins.mjs";
import {serveBuiltSpa} from "./lib/spa-server.mjs";

const user = {id: "admin", name: "List Owner", email: "fixture@example.test", global_role: "admin", permissions: ["*"], timezone: "UTC"};
const project = {id: "project", key: "LST", name: "Lists", permissions: ["*"], created_at: "2026-01-01"};
const state = {id: "state", name: "Open", category: "todo", category_key: "todo", position: 0, project_id: project.id};
let item = {id: "issue", key: "LST-1", project_id: project.id, number: 1, title: "Lists fixture", description: "", state,
  priority: "normal", kind: "issue", labels: [], custom_fields: {}, capabilities: {can_update: true, can_comment: true, can_transition: true},
  links: {incoming: [], outgoing: []}, created_at: "2026-01-01", updated_at: "2026-01-01"};
const spa = await serveBuiltSpa(async (req, res, url) => {
  if (url.pathname.startsWith("/plugins/")) {res.writeHead(404); res.end(); return true;}
  if (!url.pathname.startsWith("/api/")) return false;
  const route = url.pathname.replace("/api/v1", "");
  let raw = ""; for await (const chunk of req) raw += chunk;
  let data = [];
  if (route === "/auth/me") data = user;
  else if (route.includes("capabilities")) data = {capabilities: [], nav: [], ui: [], plugins: CORE_PLUGINS, remotes: []};
  else if (route === "/auth/me/preferences") data = {};
  else if (route === "/projects/summary") data = {total: 1, related_count: 0, permissions: ["*"]};
  else if (route === "/page-spaces/summary") data = {total: 0, permissions: []};
  else if (route === "/projects/project" || route === "/projects/by-key/LST") data = project;
  else if (route === "/projects") data = [project];
  else if (route === "/items/issue" && req.method === "PATCH") {item = {...item, ...JSON.parse(raw)}; data = item;}
  else if (route.startsWith("/items/by-key/") || route === "/items/issue") data = item;
  else if (route === "/fields/writable") data = {readonly_fields: []};
  else if (route === "/screens/effective") data = {fields: []};
  else if (route === "/states") data = [state];
  else if (route.endsWith("/comments/feed")) data = {comments: [], older_cursor: null};
  else if (route.endsWith("/allowed-transitions")) data = {mode: "off", targets: []};
  else if (route.endsWith("/watchers")) data = {watching: false, watchers: []};
  else if (route.includes("/notifications")) data = {items: [], notifications: [], unread_count: 0, total: 0};
  else if (route === "/instance") data = {work_week_days: ["mon"], timelog_hours_per_day: 8, timelog_days_per_week: 5};
  else if (route.includes("/resolve")) data = {value: false};
  else if (route.endsWith("/timelogging")) data = {enabled: false};
  res.writeHead(200, {"content-type": "application/json", "X-Total-Count": String(Array.isArray(data) ? data.length : 0)});
  res.end(JSON.stringify(data)); return true;
});

const KEYS = {Enter: 13, Backspace: 8, Delete: 46, ArrowDown: 40, z: 90};
const EDITOR = "[data-proof-desc] .ProseMirror";
const checks = [];
let browser;
try {
  browser = await openBrowser({port: 18858, profile: await mkdtemp("/tmp/radd-editor-lists-"), scale: 1});
  const s = browser.session;
  const press = async (key, modifiers = 0) => {
    const event = {key, code: key.length === 1 ? `Key${key.toUpperCase()}` : key, windowsVirtualKeyCode: KEYS[key], modifiers};
    await s.send("Input.dispatchKeyEvent", key === "Enter" ? {type: "keyDown", text: "\r", ...event} : {type: "rawKeyDown", ...event});
    await s.send("Input.dispatchKeyEvent", {type: "keyUp", ...event});
    await sleep(90);
  };
  const type = async (text) => { await s.send("Input.insertText", {text}); await sleep(90); };
  const pressButton = async (label) => { await s.click(`[data-proof-desc] [role="toolbar"] button[aria-label="${label}"]`); await sleep(150); };
  /** The document as text: `*`/`1.` per item, two spaces per level, `|` for the cursor. */
  const shown = () => s.eval(`(() => {
    const cursor = getSelection(), lines = [];
    const walk = (node, depth, lead) => { for (const child of node.children) {
      if (child.matches("ul, ol")) for (const item of child.querySelectorAll(":scope > .milkdown-list-item-block"))
        walk(item.querySelector("[data-content-dom]"), depth + 1, child.tagName === "OL" ? "1. " : "* ");
      else if (child.matches("p, h1, h2, h3")) {
        let text = child.textContent;
        if (child.contains(cursor.focusNode)) {
          const before = document.createRange(); before.setStart(child, 0); before.setEnd(cursor.focusNode, cursor.focusOffset);
          text = text.slice(0, before.toString().length) + "|" + text.slice(before.toString().length);
        }
        lines.push("  ".repeat(Math.max(0, depth - 1)) + (depth ? lead || "  " : child.tagName === "P" ? "" : child.tagName + " ") + text);
        lead = "";
      } else walk(child, depth, lead);
    } };
    walk(document.querySelector("${EDITOR}"), 0, "");
    while (lines.at(-1) === "") lines.pop(); // the editor's own trailing line
    return lines.join(" / ");
  })()`);
  const open = async (description) => {
    item = {...item, description};
    await s.navigate(`${spa.origin}/issues/LST-1`, 700);
    await until(s, `!!document.querySelector('[aria-label="Edit description"]')`, "the issue");
    await s.hover(".group\\/desc");
    await s.click('[aria-label="Edit description"]');
    await until(s, `!!document.querySelector(".radd-rich-editor .ProseMirror")`, "the description editor");
    await s.eval(`document.querySelector(".radd-rich-editor").setAttribute("data-proof-desc", "")`);
    await sleep(250);
  };
  /** Select from `offset` in the text `from`, to the end of the text `to` when given. */
  const select = async (from, offset, to) => {
    await s.eval(`(() => {
      const root = document.querySelector("${EDITOR}"); root.focus();
      const texts = document.createTreeWalker(root, NodeFilter.SHOW_TEXT); let node, a, b;
      while ((node = texts.nextNode())) { if (node.data === ${JSON.stringify(from)}) a = node; if (node.data === ${JSON.stringify(to ?? "")}) b = node; }
      if (!a) throw new Error("no such text in the editor: " + ${JSON.stringify(from)});
      b ? getSelection().setBaseAndExtent(a, ${offset}, b, b.length) : getSelection().collapse(a, ${offset});
    })()`);
    await sleep(110);
  };
  const LIST = "before\n\n* one\n* two\n* three\n\nafter\n";
  const NESTED = "* a\n  * b\n  * c\n* d\n";

  for (const [saved, expected] of [[LIST, "before / * one / * two / * three / after"],
    [NESTED, "* a /   * b /   * c / * d"], ["1. x\n2. y\n", "1. x / 1. y"], ["* [ ] open\n* [x] done\n", "* open / * done"]]) {
    await open(saved);
    assert.equal((await shown()).replace("|", ""), expected, `a saved list is there when the editor opens: ${JSON.stringify(saved)}`);
    const refused = await s.eval(`(() => {
      const doc = document.querySelector("${EDITOR}").pmViewDesc.node, stored = doc.toJSON();
      const asText = (node) => { if (node.attrs && "spread" in node.attrs) node.attrs.spread = String(node.attrs.spread); (node.content ?? []).forEach(asText); };
      asText(stored);
      try { doc.type.schema.nodeFromJSON(stored).check(); return ""; } catch (error) { return String(error); }
    })()`);
    assert.equal(refused, "", "a list stored with its spacing as text still builds");
  }
  await open(LIST);
  await select("after", 5); await type("!"); await sleep(350);
  await s.click("button", (text) => text.trim() === "Save");
  await until(s, `!document.querySelector("[data-proof-desc]")`, "the save");
  assert.equal(item.description, LIST.replace("after", "after!"), "a save changes what was typed and nothing else");
  checks.push("saved lists open whole, save unchanged, and still build from the older stored form");

  const button = async (saved, at, label, expected, message) => {
    await open(saved); await select(...at); await pressButton(label);
    assert.equal(await shown(), expected, message);
  };
  await button("alpha\n", ["alpha", 5], "Bulleted list", "* alpha|", "the button makes a list");
  await pressButton("Bulleted list");
  assert.equal(await shown(), "alpha|", "and pressing it again makes it text");
  await button(LIST, ["two", 1], "Bulleted list", "before / * one / t|wo / * three / after", "one item out of the middle");
  await button(NESTED, ["b", 1], "Bulleted list", "* a / b| / * c / * d", "a nested item goes all the way out");
  await press("z", 2);
  assert.equal(await shown(), "* a /   * b| /   * c / * d", "and one undo brings it back");
  await button(LIST, ["one", 0, "two"], "Bulleted list", "before / one / two| / * three / after", "every selected item");
  await button(LIST, ["two", 1], "Numbered list", "before / 1. one / 1. t|wo / 1. three / after", "the other button converts the list");
  await button("p1\n\np2\n", ["p1", 0, "p2"], "Bulleted list", "* p1 / * p2|", "two paragraphs become two items");
  checks.push("the list buttons turn lists on, off and into each other");

  const keys = async (saved, at, pressed, expected, message) => {
    await open(saved); await select(...at);
    for (const key of pressed) await press(key);
    assert.equal(await shown(), expected, message);
  };
  await keys(LIST, ["three", 5], ["Enter", "Enter"], "before / * one / * two / * three / | / after", "Enter twice leaves the list");
  await keys("* a\n* bc\n", ["bc", 2], ["Backspace", "Backspace", "Backspace"], "* a / |", "Backspace in an emptied item leaves the list");
  await keys(LIST, ["two", 0], ["Backspace"], "before / * one / |two / * three / after", "Backspace before the text takes the bullet");
  await keys(LIST, ["two", 0], ["Backspace", "Backspace"], "before / * one|two / * three / after", "and then joins the line above");
  await keys(NESTED, ["b", 0], ["Backspace"], "* a / * |b /   * c / * d", "a nested item comes out one level");
  await keys(LIST, ["two", 0], ["Delete"], "before / * one / * |wo / * three / after", "Delete takes the character to the right");
  await keys(LIST, ["one", 3], ["Delete"], "before / * one|two / * three / after", "Delete at the end pulls the next item up");
  await keys("## head\n", ["head", 0], ["Delete"], "H2 |ead", "a heading is not demoted by Delete");
  await keys(LIST, ["one", 1], ["ArrowDown"], "before / * one / * t|wo / * three / after", "Arrow down keeps its column");
  checks.push("Enter, Backspace, Delete and Arrow down in lists");

  assert.deepEqual(s.consoleErrors, [], "no console errors");
  for (const check of checks) console.log(`ok  ${check}`);
} finally {
  await browser?.close();
  await spa.close();
}
