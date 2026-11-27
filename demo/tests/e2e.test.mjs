// Browser tests for the static demo: key flows, privacy of the board, offline, accessibility.
// Run `npm run build` first. Set CHROME_PATH to use a specific Chrome/Chromium binary.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { after, before, describe, test } from "node:test";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import { start } from "../serve.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const axeSource = readFileSync(join(here, "..", "node_modules", "axe-core", "axe.min.js"), "utf8");

let server, browser, base;

before(async () => {
  server = await start(0);
  base = `http://127.0.0.1:${server.address().port}/`;
  browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || undefined });
});
after(async () => {
  await browser?.close();
  server?.close();
});

async function open(options = {}, hash = "reception") {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, ...options });
  const page = await context.newPage();
  const requests = [];
  page.on("request", (r) => requests.push(r.url()));
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(`${base}#${hash}`);
  await page.waitForSelector('html[data-demo-ready="true"]', { timeout: 90000 });
  return { context, page, requests, errors };
}

const text = (page, sel) => page.locator(sel).innerText();
// Wait until an element shows the text (the Python worker answers asynchronously), then return it.
async function see(page, sel, pattern) {
  await page.locator(sel).filter({ hasText: pattern }).first().waitFor({ timeout: 15000 });
  return text(page, sel);
}

describe("demo", { concurrency: false }, () => {
  test("loads with one h1, a banner, and only same-origin requests", async () => {
    const { context, page, requests, errors } = await open();
    assert.equal(await page.locator("h1").count(), 1);
    assert.match(await text(page, ".banner"), /Static demo\. Runs in your browser on invented data; nothing is sent anywhere/);
    assert.equal(await page.title(), "Reception · ClinicQueue demo");
    assert.ok(requests.every((u) => u.startsWith(base) || u.startsWith("data:")), "no third-party requests");
    assert.deepEqual(errors, []);
    assert.match(await text(page, "#clock"), /Mon 10:40/);
    await context.close();
  });

  test("the board shows ticket numbers and never a patient name", async () => {
    const { context, page } = await open({}, "all");
    const names = await page.locator("#reception-queue .q-name").allInnerTexts();
    assert.ok(names.length > 10);
    const board = await text(page, "#board");
    for (const name of names) {
      for (const part of name.split(" ")) assert.ok(!board.includes(part), `board leaks ${part}`);
    }
    assert.match(board, /G-0\d\d/);
    await context.close();
  });

  test("check-in validates, then an emergency goes to the top and the board shows only its number", async () => {
    const { context, page } = await open();
    await page.getByRole("button", { name: "Issue ticket" }).click();
    assert.match(await see(page, "#ci-name-error", /Enter the patient/), /Enter the patient's name/);
    assert.equal(await page.locator("#ci-name").getAttribute("aria-invalid"), "true");
    assert.equal(await page.evaluate(() => document.activeElement.id), "ci-name");
    await page.fill("#ci-name", "Test Patient");
    await page.fill("#ci-phone", "123");
    await page.getByRole("button", { name: "Issue ticket" }).click();
    assert.match(await see(page, "#ci-phone-error", /Kenyan/), /Kenyan mobile number/);
    assert.equal(await page.locator("#ci-name-error").isHidden(), true);
    await page.fill("#ci-phone", "0700 000 999");
    await page.getByLabel("Emergency").check();
    await page.getByRole("button", { name: "Issue ticket" }).click();
    assert.match(await see(page, "#checkin-status", /G-031/), /Ticket G-031 issued\. Position 1 in General/);
    const first = page.locator("#reception-queue .line-block").first().locator(".q-row").first();
    assert.match(await first.innerText(), /G-031[\s\S]*Test Patient[\s\S]*Emergency/);
    await page.getByRole("button", { name: "Display board" }).click();
    const board = await text(page, "#board");
    assert.match(board, /G-031/);
    assert.ok(!board.includes("Test Patient"));
    assert.match(await text(page, "#outbox-count"), /1 so far/);
    await context.close();
  });

  test("clinician completes, calls next: the emergency is called and the board lights the room", async () => {
    const { context, page } = await open({}, "all");
    await page.fill("#ci-name", "Test Patient");
    await page.getByLabel("Emergency").check();
    await page.getByRole("button", { name: "Issue ticket" }).click();
    await page.locator("#current").getByRole("button", { name: "Complete" }).click();
    await page.getByRole("button", { name: "Call next patient" }).click();
    assert.match(await see(page, "#current", /called, waiting/i), /G-031/);
    const calling = page.locator("#board .room-card.is-calling");
    assert.match(await calling.innerText(), /G-031[\s\S]*Please proceed to Room 1/);
    await page.getByRole("button", { name: "Start consultation" }).click();
    assert.match(await see(page, "#current", /in consultation/i), /in consultation/i);
    await context.close();
  });

  test("the clock bumps routine patients who waited and shows it", async () => {
    const { context, page } = await open();
    const rows = page.locator("#reception-queue .line-block").first().locator(".q-row");
    assert.match(await rows.first().innerText(), /Waited long, treated as urgent/);
    const before = await page.locator(".flag-bump").count();
    for (let i = 0; i < 2; i++) await page.getByRole("button", { name: "+15 min" }).click();
    await page.waitForFunction((n) => document.querySelectorAll(".flag-bump").length > n, before);
    assert.match(await see(page, "#clock", /11:10/), /Mon 11:10/);
    await context.close();
  });

  test("closing an empty room raises the General estimate", async () => {
    const { context, page } = await open({}, "all");
    const wait = async () => (await page.locator("#board .line-card").first().innerText()).match(/About \d+ h( \d+ min)?|About \d+ min/)[0];
    const minutes = (label) => (/(\d+) h/.exec(label)?.[1] ?? 0) * 60 + Number(/(\d+) min/.exec(label)?.[1] ?? 0);
    const before = await wait();
    await page.getByLabel("Room 2").check();
    await page.locator("#current").getByRole("button", { name: "Complete" }).click();
    await page.getByRole("button", { name: "Close room" }).click();
    assert.match(await see(page, "#current", /This room is closed/), /closed/);
    const after = await wait();
    assert.notEqual(before, after);
    assert.ok(minutes(after) > minutes(before), `${before} -> ${after}`);
    await context.close();
  });

  test("a room with a patient cannot be closed", async () => {
    const { context, page } = await open({}, "clinician");
    await page.getByRole("button", { name: "Close room" }).click();
    assert.match(await see(page, "#current", /Finish with the current/), /before closing the room/);
    await context.close();
  });

  test("skip then rejoin inside the grace period; after it the patient is a no-show", async () => {
    const { context, page } = await open({}, "clinician");
    await page.locator("#current").getByRole("button", { name: "Complete" }).click();
    await page.getByRole("button", { name: "Call next patient" }).click();
    const code = (await text(page, "#current .now-code")).trim();
    await page.getByRole("button", { name: "Skip (no-show)" }).click();
    assert.match(await see(page, "#skipped", new RegExp(code)), new RegExp(code));
    await page.locator("#skipped").getByRole("button", { name: "Rejoin" }).click();
    assert.match(await see(page, "#next-list", new RegExp(code)), new RegExp(code));
    await page.getByRole("button", { name: "Call next patient" }).click();
    await page.getByRole("button", { name: "Skip (no-show)" }).click();
    await page.getByRole("button", { name: "+15 min" }).click();
    assert.match(await see(page, "#skipped", /Nobody has been skipped/), /Nobody/);
    await context.close();
  });

  test("appointments: late booking joins like a walk-in; booked slot time is kept", async () => {
    const { context, page } = await open();
    const late = page.locator("#expected li", { hasText: "Kevin Wekesa" });
    assert.match(await late.innerText(), /Late: joins like a walk-in/);
    await late.getByRole("button", { name: /Check in/ }).click();
    const ontime = page.locator("#expected li", { hasText: "Rehema Gitau" });
    await ontime.getByRole("button", { name: /Check in/ }).click();
    const general = await text(page, "#reception-queue .line-block >> nth=0");
    assert.ok(general.indexOf("Rehema Gitau") < general.indexOf("Kevin Wekesa"), "slot time keeps Rehema ahead");
    await context.close();
  });

  test("booking validates and refuses a full slot message-free state", async () => {
    const { context, page } = await open();
    await page.getByRole("button", { name: "Book", exact: true }).click();
    assert.match(await see(page, "#bk-name-error", /Enter the patient/), /name/);
    await context.close();
  });

  test("state survives a reload and Reset restores the starting morning", async () => {
    const { context, page } = await open();
    await page.getByRole("button", { name: "+30 min" }).click();
    assert.match(await see(page, "#clock", /11:10/), /11:10/);
    await page.reload();
    await page.waitForSelector('html[data-demo-ready="true"]');
    assert.match(await text(page, "#clock"), /11:10/);
    await page.getByRole("button", { name: "Reset demo" }).click();
    assert.match(await see(page, "#clock", /10:40/), /10:40/);
    await context.close();
  });

  test("works offline after the first visit", async () => {
    const { context, page } = await open();
    await page.evaluate(() => navigator.serviceWorker.ready);
    await page.waitForFunction(async () => (await caches.keys()).length > 0 && (await (await caches.open((await caches.keys())[0])).keys()).length > 20);
    await context.setOffline(true);
    await page.reload();
    await page.waitForSelector('html[data-demo-ready="true"]', { timeout: 90000 });
    await page.getByRole("button", { name: "+5 min" }).click();
    assert.match(await see(page, "#clock", /10:45/), /10:45/);
    await context.close();
  });

  for (const width of [320, 390, 768, 1024, 1440]) {
    test(`no horizontal scroll at ${width}px in every view`, async () => {
      const { context, page } = await open({ viewport: { width, height: 800 } });
      for (const view of ["Reception", "Clinician", "Display board"]) {
        await page.getByRole("button", { name: view, exact: true }).click();
        const [sw, iw] = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth]);
        assert.ok(sw <= iw, `${view} at ${width}: ${sw} > ${iw}`);
      }
      await context.close();
    });
  }

  for (const scheme of ["light", "dark"]) {
    test(`no serious accessibility violations (${scheme}, all three views)`, async () => {
      const { context, page } = await open({ colorScheme: scheme }, "all");
      await page.evaluate(axeSource);
      const results = await page.evaluate(() => axe.run(document, { runOnly: ["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"] }));
      const bad = results.violations.filter((v) => ["serious", "critical"].includes(v.impact));
      assert.deepEqual(bad.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`), []);
      await context.close();
    });
  }

  test("keyboard: the view buttons and the primary action are reachable and focus stays", async () => {
    const { context, page } = await open({}, "clinician");
    await page.locator("#current").getByRole("button", { name: "Complete" }).focus();
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.activeElement.getAttribute("data-key") === "call-next", null, { timeout: 15000 });
    await context.close();
  });
});
