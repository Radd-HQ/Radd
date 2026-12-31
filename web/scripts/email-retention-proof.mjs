/**
 * RADD-1048 / RADD-1593: Settings → Email's "Email copies" card, on a real backend.
 *
 *   1. the card holds the switch and the number of days, apart from "Automatic messages";
 *   2. deletion starts ON at 30 days;
 *   3. unticking the switch stores OFF, and a reload still shows it off;
 *   4. ticking it again stores ON, and a new number of days is saved;
 *   5. every override this wrote is removed again.
 *
 * Usage: node scripts/email-retention-proof.mjs [baseUrl] [email] [password]
 */
import { mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PAGE_API, outputPath, until } from "./lib/cdp.mjs";
import { startProof } from "./lib/proof.mjs";

const { session, baseUrl, check, close, finish } = await startProof({
  port: 9492, profile: await mkdtemp(join(tmpdir(), "radd-email-retention-")), width: 1400, height: 1000, scale: 1,
});
const CLEANUP = "mail_raw_cleanup";
const DAYS = "mail_raw_retention_days";
const input = (key) => `[data-email-retention] [data-setting="${key}"] input`;
const stored = (key) => session.eval(`(async () => { ${PAGE_API}
  return (await api("GET", "/scoped-settings?scope=instance")).body.find((row) => row.key === "${key}").value; })()`);
const reset = (key) => session.eval(`(async () => { ${PAGE_API}
  return (await api("DELETE", "/scoped-settings?scope=instance&key=${key}")).status; })()`);
const open = async () => {
  await session.navigate(`${baseUrl}/settings/email`, 500);
  await until(session, `!!document.querySelector('${input(DAYS)}')`, "the card renders");
};
/** Click the switch and wait for the row to finish saving. */
const toggle = async () => {
  await session.eval(`document.querySelector('${input(CLEANUP)}').click()`);
  await until(session, `document.querySelector('[data-setting="${CLEANUP}"] [data-save-state]').dataset.saveState === "saved"`, "the switch saves");
};

try {
  await Promise.all([reset(CLEANUP), reset(DAYS)]);
  await open();
  check("the card is apart from the automatic messages",
    await session.eval(`!document.querySelector('[data-automatic-messages] [data-setting="${CLEANUP}"], [data-automatic-messages] [data-setting="${DAYS}"]')
      && !!document.querySelector('[data-automatic-messages] [data-setting="mail_send_ack"]')`));
  check("deletion starts on, at 30 days",
    await session.eval(`document.querySelector('${input(CLEANUP)}').checked && document.querySelector('${input(DAYS)}').value === "30"`));

  await toggle();
  check("unticking stores off", (await stored(CLEANUP)) === false, String(await stored(CLEANUP)));
  await open();
  check("a reload still shows it off", await session.eval(`document.querySelector('${input(CLEANUP)}').checked === false`));
  await session.eval(`document.querySelector('[data-email-retention]').scrollIntoView({ block: "center" })`);
  await session.screenshot(outputPath("email-retention.png"));

  await toggle();
  check("ticking stores on", (await stored(CLEANUP)) === true);
  await session.eval(`(() => { const el = document.querySelector('${input(DAYS)}'); el.focus(); el.select(); })()`);
  await session.send("Input.insertText", { text: "45" });
  await session.eval(`document.querySelector('${input(DAYS)}').blur()`);
  await until(session, `document.querySelector('[data-setting="${DAYS}"] [data-save-state]').dataset.saveState === "saved"`, "the days save");
  check("a new number of days is stored", (await stored(DAYS)) === 45, String(await stored(DAYS)));
} finally {
  await Promise.all([reset(CLEANUP), reset(DAYS)]);
  await close();
}
finish();
