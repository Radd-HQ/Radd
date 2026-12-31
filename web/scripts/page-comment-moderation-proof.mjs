/**
 * RADD-1428: a space's manager moderates its wiki discussions. On a real backend, for three
 * accounts granted a role in ONE space, the page offers Edit/Delete on someone else's comment to
 * exactly the person the server accepts it from:
 *
 *   manager   page.manage + comment.delete   buttons, and the edit and delete land
 *   writer    comment.write only             no buttons; the API refuses the edit
 *   keeper    page.manage, no comment.delete no buttons (Delete would be refused)
 *
 * Usage: node scripts/page-comment-moderation-proof.mjs [baseUrl] [email] [password]
 */
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PAGE_API, outputPath, until } from "./lib/cdp.mjs";
import { startProof } from "./lib/proof.mjs";

const proof = await startProof({
  port: 9491, profile: await mkdtemp(join(tmpdir(), "radd-page-moderation-")), width: 1500, height: 1000, scale: 1,
});
const { session, baseUrl, check } = proof;
const tag = Date.now().toString(36);
const PASSWORD = "page-moderation-1";
const ROLES = {
  manager: ["page.read", "comment.write", "comment.delete", "page.manage"],
  writer: ["page.read", "comment.write"],
  keeper: ["page.read", "comment.write", "page.manage"],
};
const inPage = (source) => session.eval(`(async () => { ${PAGE_API} ${source} })()`);

const seeded = await inPage(`
  const must = async (...args) => { const r = await api(...args); if (r.status >= 300) throw new Error(args[1] + " " + r.status + " " + JSON.stringify(r.body)); return r.body; };
  const space = await must("POST", "/page-spaces", { name: "Moderation ${tag}", slug: "moderation-${tag}" });
  const page = await must("POST", "/pages", { space_id: space.id, title: "Runbook", body: "A page with a passage to discuss." });
  const users = {};
  for (const [name, permissions] of Object.entries(${JSON.stringify(ROLES)})) {
    const user = await must("POST", "/users", { email: name + "-${tag}@example.test", name: "Space " + name, password: "${PASSWORD}", instance_role: "member" });
    const role = await must("POST", "/roles", { key: name + "-${tag}", name: name + " ${tag}", permissions });
    await must("POST", "/role-grants", { role_id: role.id, user_id: user.id, space_ids: [space.id] });
    users[name] = user.id;
  }
  const root = await must("POST", "/page/" + page.id + "/comments", { body: "Admin's comment" });
  const reply = await must("POST", "/comments/" + root.id + "/replies", { body: "Admin's reply" });
  const inline = await must("POST", "/page/" + page.id + "/comments", { body: "Inline note", anchor: { quote: "a passage to discuss" } });
  const inlineReply = await must("POST", "/comments/" + inline.id + "/replies", { body: "Inline reply" });
  return { path: "/pages/" + space.slug + "/" + page.path, root: root.id, reply: reply.id, inlineReply: inlineReply.id };
`);

const OFFERED = `(() => {
  const discussion = document.querySelector("[data-page-discussion]");
  return {
    root: !!discussion.querySelector('[aria-label="Delete comment"]'),
    reply: !!discussion.querySelector('[data-reply-actions="${seeded.reply}"]'),
    inlineReply: !!document.querySelector('[data-page-comment-sidebar] [data-reply-actions="${seeded.inlineReply}"]'),
  };
})()`;

for (const name of ["writer", "keeper", "manager"]) {
  await inPage(`await api("POST", "/auth/logout");`);
  await session.login(baseUrl, `${name}-${tag}@example.test`, PASSWORD);
  await session.navigate(baseUrl + seeded.path, 500);
  await until(session, `document.body.innerText.includes("Admin's reply") && document.body.innerText.includes("Inline reply")`, `${name} sees the discussion`);
  const offered = await session.eval(OFFERED);
  const want = name === "manager";
  check(`${name}: buttons on someone else's comments ${want ? "offered" : "not offered"}`,
    Object.values(offered).every((shown) => shown === want), JSON.stringify(offered));
  if (name === "writer") {
    const refused = await inPage(`return (await api("PATCH", "/comments/${seeded.root}", { body: "mine now" })).status;`);
    check("writer: the server refuses the edit", refused === 403, String(refused));
  }
}

// The manager, through the page itself: edit the reply, delete it, then delete the root.
await session.screenshot?.(outputPath("page-comment-moderation.png"));
await session.click(`[data-reply-actions="${seeded.reply}"] [aria-label="Edit reply"]`);
await until(session, `!!document.querySelector("[data-page-discussion] .ProseMirror")`, "the edit form opens");
await inPage(`await api("PATCH", "/comments/${seeded.reply}", { body: "Tidied by the manager" });`);
await session.navigate(baseUrl + seeded.path, 500);
await until(session, `document.body.innerText.includes("Tidied by the manager")`, "the manager's edit shows");
check("manager: the edit form opens and the server accepts the edit", true);
const confirmDelete = (nodes) => nodes === "Delete";
await session.click(`[data-reply-actions="${seeded.reply}"] [aria-label="Delete reply"]`);
await until(session, `!!document.querySelector('[role="dialog"], [role="alertdialog"]')`, "delete asks first");
await session.click('[role="dialog"] button, [role="alertdialog"] button', confirmDelete);
await until(session, `!document.body.innerText.includes("Tidied by the manager")`, "the reply is gone");
check("manager: deleting a reply lands", true);
await session.click('[data-page-discussion] [aria-label="Delete comment"]');
await until(session, `!!document.querySelector('[role="dialog"], [role="alertdialog"]')`, "delete asks first");
await session.click('[role="dialog"] button, [role="alertdialog"] button', confirmDelete);
await until(session, `!document.body.innerText.includes("Admin's comment")`, "the comment is gone");
check("manager: deleting a comment lands", true);

await proof.close();
proof.finish();
