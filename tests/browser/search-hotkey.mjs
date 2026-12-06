import assert from "node:assert/strict";

const { chromium, firefox, webkit } = await import(process.env.PLAYWRIGHT_MODULE || "playwright");
const browserType = { chromium, firefox, webkit }[process.env.BROWSER || "chromium"];
const browser = await browserType.launch(browserType === chromium ? { channel: "chrome" } : {});

try {
  const page = await browser.newPage();
  const platform = process.env.BROWSER_PLATFORM;
  if (platform) {
    await page.addInitScript((value) => {
      Object.defineProperty(navigator, "platform", { value });
    }, platform);
  }
  const { promise: loadApp, resolve: releaseApp } = Promise.withResolvers();
  await page.route("**/ui/static/app.js", async (route) => {
    await loadApp;
    await route.continue();
  });
  await page.goto(process.env.UI_URL || "http://127.0.0.1:3027/ui/", { waitUntil: "commit" });

  const mac = (platform || await page.evaluate(() => navigator.platform)).startsWith("Mac");
  const button = page.locator("#search-open");
  const hint = button.locator("kbd");
  const dialog = page.locator("#search-dialog");
  const query = page.locator("#search-query");
  const label = mac ? "⌘ K" : "Ctrl K";
  try {
    await hint.filter({ hasText: label }).waitFor({ timeout: 5000 });
  } finally {
    releaseApp();
  }
  await page.waitForFunction(() => document.querySelector("#principal").textContent);
  assert.equal(await hint.textContent(), label);
  for (const width of [1280, 600, 320]) {
    await page.setViewportSize({ width, height: 800 });
    assert.ok(await hint.isVisible(), `Search shortcut is hidden at ${width}px`);
  }
  assert.equal(await button.getAttribute("aria-keyshortcuts"), mac ? "Meta+K" : "Control+K");

  await page.keyboard.press(mac ? "Meta+k" : "Control+k");
  await dialog.waitFor({ timeout: 5000 });
  await page.keyboard.press("Escape");
  await dialog.waitFor({ state: "hidden" });

  const allowed = await page.evaluate((mac) => document.dispatchEvent(new KeyboardEvent("keydown", {
    key: "л",
    code: "KeyK",
    ctrlKey: !mac,
    metaKey: mac,
    bubbles: true,
    cancelable: true,
  })), mac);
  assert.equal(allowed, false);
  await dialog.waitFor({ timeout: 5000 });
  assert.equal(await query.evaluate((input) => input === document.activeElement), true);
  console.log("Search shortcut and hint passed");
} finally {
  await browser.close();
}
