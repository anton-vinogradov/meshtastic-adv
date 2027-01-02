// Run with Node and Playwright's Chromium: node tests/web/installer.cjs
// All requests resolve to the checkout. Never activate the serial installer.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

const root = path.resolve(__dirname, "../../docs");
const base = "https://example.invalid/meshtastic-adv/";
const versions = require("../../docs/versions/index.json");

async function checkPage(browser, file, width) {
  const page = await browser.newPage({ viewport: { width, height: 800 }, reducedMotion: "reduce", hasTouch: width === 320 });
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
  const showFailure = async () => {
    await page.fill("#draft", "<b>Тест</b>" + "x".repeat(45));
    await page.dispatchEvent("#draft", "keydown", { key: "Enter", isComposing: true });
    assert.ok(await page.isVisible("#draft"));
    await page.click("#send");
    await page.click("#miss");
    assert.equal(await page.textContent("#mark"), "×");
    assert.match(await page.textContent("#unconfirmed"), /No ACK/);
    assert.ok(await page.isHidden("#resend"));
    assert.ok(await page.isHidden("#pending"));
  };
  await showFailure();
  const original = await page.textContent("#sent");
  await page.keyboard.down("Enter");
  await page.keyboard.down("Enter");
  await page.keyboard.up("Enter");
  assert.ok(await page.isVisible("#retry"));
  assert.match(await page.textContent("#sent-time"), /^\d\d:\d\d$/);
  assert.match(await page.textContent("#retry"), /TrailOps/);
  assert.match(await page.textContent("#retry"), /twice|дважды/);
  assert.equal(await page.locator("#sent b").count(), 0);
  assert.ok(await page.isHidden("#resent"));
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
  await page.keyboard.press("Escape");
  assert.ok(await page.isVisible("#unconfirmed"));
  await page.click("#review");
  await page.press("#cancel-retry", "Enter");
  assert.ok(await page.isHidden("#retry"));
  assert.equal(await page.textContent("#sent"), original);
  await page.click("#review");
  await page.click("#late-ack");
  await page.keyboard.press("Enter");
  assert.equal(await page.textContent("#mark"), "✓");
  assert.ok(await page.isVisible("#late"));
  for (const id of ["retry", "resent", "received", "late-ack", "unconfirmed"]) {
    assert.ok(await page.isHidden("#" + id));
  }
  for (const useKeys of [true, false]) {
    await page.click("#restart");
    await page.click("#contact");
    await showFailure();
    if (useKeys) {
      await page.keyboard.press("Enter");
      await page.keyboard.press("Enter");
    } else {
      const activate = id => width === 320 ? page.tap(id) : page.click(id);
      await activate("#review");
      assert.ok(await page.isVisible("#retry"));
      assert.ok(await page.isHidden("#resent"));
      await activate("#resend");
    }
    assert.equal(await page.textContent("#sent"), original);
    assert.equal(await page.textContent("#mark"), "●");
    assert.ok(await page.isVisible("#resent"));
    assert.ok(await page.isHidden("#miss"));
    assert.ok(await page.isHidden("#late-ack"));
    await page.click("#deliver");
    assert.ok(await page.isVisible("#received"));
    assert.equal(await page.textContent("#mark"), "✓");
  }
  await page.click("#restart");
  assert.equal(await page.textContent("#sent-time"), "");
  assert.equal(await page.textContent("#sent"), "");
  assert.equal(await manifest(), "./manifest.json");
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
