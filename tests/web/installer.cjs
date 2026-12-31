// Run with Node and Playwright's Chromium: node tests/web/installer.cjs
// All requests resolve to the checkout. Never activate the serial installer.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

const root = path.resolve(__dirname, "../../docs");
const base = "https://example.invalid/meshtastic-adv/";
const versions = require("../../docs/versions/index.json");

async function checkPage(browser, file, width) {
  const page = await browser.newPage({ viewport: { width, height: 800 }, reducedMotion: "reduce" });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => {
    const url = route.request().url();
    if (!url.startsWith(base)) return route.abort();
    const relative = new URL(url).pathname.slice(new URL(base).pathname.length);
    return route.fulfill({ path: path.join(root, relative || "index.html") });
  });
  await page.goto(base + file);
  await page.waitForFunction(version => document.querySelector("#ver").value === version, versions[0]);
  const manifest = () => page.locator("esp-web-install-button").getAttribute("manifest");
  if (versions.length > 1) {
    await page.selectOption("#ver", versions[1]);
    assert.equal(await manifest(), "./versions/" + versions[1] + "/manifest.json");
    await page.selectOption("#ver", versions[0]);
  }
  assert.equal(await manifest(), "./manifest.json");

  await page.click('a[href="#practice"]');
  const requests = [];
  page.on("request", request => {
    // Chrome may request the favicon again on a same-page anchor jump.
    if (request.url() !== base + "img/m5burner-cover.png" || request.resourceType() !== "other") {
      requests.push(request.resourceType());
    }
  });
  await page.click("#channel");
  assert.ok(await page.isVisible("#channel-hint"));
  assert.ok(await page.isHidden("#draft"));
  await page.press("#channel", "ArrowDown");
  await page.keyboard.press("Enter");
  await page.fill("#draft", "   ");
  assert.ok(await page.isDisabled("#send"));

  const markColor = () => page.locator("#mark").evaluate(element => getComputedStyle(element).color);
  for (const text of ["<b>Привет</b>", "x".repeat(64)]) {
    await page.fill("#draft", text);
    await page.press("#draft", "Enter");
    assert.equal(await page.textContent("#sent"), text);
    assert.ok(await page.isVisible("#pending"));
    assert.equal(await page.textContent("#mark"), "●");
    const waitingColor = await markColor();
    await page.click("#deliver");
    assert.ok(await page.isVisible("#received"));
    assert.equal(await page.textContent("#mark"), "✓");
    assert.notEqual(await markColor(), waitingColor);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    await page.click("#restart");
    assert.equal(await page.textContent("#sent"), "");
    await page.click("#contact");
    assert.equal(await page.inputValue("#draft"), "");
    assert.ok(await page.isHidden("#received"));
  }
  assert.deepEqual(requests, []);
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({ chromiumSandbox: true, executablePath: process.env.CHROME_PATH });
  try {
    for (const file of ["index.html", "ru.html"]) {
      for (const width of [320, 1280]) {
        await checkPage(browser, file, width);
        console.log(file, width, "OK");
      }
    }
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
