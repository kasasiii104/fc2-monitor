/* Run after tests/build_fixture.py. Never contacts catalog or media providers. */
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");
const assert = require("node:assert/strict");
const root = path.resolve(process.env.FIXTURE_DIR || "test-results/fixture");
const output = path.resolve(process.env.TEST_OUTPUT || "test-results");
fs.mkdirSync(output, { recursive: true });
const palette = [
  ["#314a51", "#b4c5bd"],
  ["#576258", "#d8d1b4"],
  ["#79635b", "#dbc3b3"],
  ["#3b465d", "#bfbdce"],
  ["#5e6552", "#d1d2b5"],
  ["#695548", "#c4b09d"],
];
function poster(id) {
  const [a, b] = palette[Number(id) % 6];
  return `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360"><defs><linearGradient id="g" x2="1" y2="1"><stop stop-color="${a}"/><stop offset="1" stop-color="${b}"/></linearGradient></defs><rect width="640" height="360" fill="url(#g)"/><circle cx="450" cy="100" r="95" fill="${b}" opacity=".55"/><path d="M0 300 170 150 330 285 485 200 640 325v35H0" fill="${a}" opacity=".85"/><path d="M0 350 200 285 400 330 640 240v120H0" fill="${a}" opacity=".5"/><text x="32" y="47" font-family="Arial" font-size="14" letter-spacing="4" fill="white" opacity=".8">SAMPLE COLLECTION / 0${Number(id) + 1}</text><text x="32" y="310" font-family="Arial" font-size="37" font-weight="bold" fill="white">${["EVERYDAY", "SLOW DAYS", "AFTERNOON", "WEEKEND", "JOURNEY", "MOMENTS"][Number(id) % 6]}</text></svg>`;
}
async function setup(browser, viewport, corrupt = false, fail = false, clock = false) {
  const context = await browser.newContext({
    viewport,
    isMobile: viewport.width < 768,
    hasTouch: viewport.width < 768,
  });
  let media = 0,
    errors = [],
    blocked = 0,
    catalogRequests = 0,
    manifestRequests = 0,
    publishedCatalog = null;
  await context.route("**/*", async (route) => {
    const u = new URL(route.request().url());
    if (u.hostname === "fixture.test") {
      const name = u.pathname === "/" ? "index.html" : u.pathname.slice(1);
      if (name === "catalog.json") catalogRequests++;
      if (name === "update.json") manifestRequests++;
      if (name === "catalog.json" && fail) {
        fail = false;
        return route.fulfill({ status: 503, body: "temporary" });
      }
      if (publishedCatalog && ["catalog.json", "update.json"].includes(name))
        return route.fulfill({ status: 200, contentType: "application/json",
          body: JSON.stringify(name === "catalog.json" ? publishedCatalog : { version: publishedCatalog.version }) });
      const file = path.join(root, name);
      if (!file.startsWith(root + path.sep) || !fs.existsSync(file))
        return route.fulfill({ status: 404, body: "" });
      return route.fulfill({
        status: 200,
        contentType: name.endsWith(".json")
          ? "application/json"
          : name.endsWith(".js")
            ? "application/javascript"
            : name.endsWith(".css")
              ? "text/css"
              : "text/html",
        body: fs.readFileSync(file),
      });
    }
    if (u.hostname === "images.example.test")
      return route.fulfill({
        status: 200,
        contentType: "image/svg+xml",
        body: poster(u.pathname.match(/\d+/)[0]),
      });
    if (u.hostname === "media.example.test") {
      media++;
      return route.fulfill({ status: 404, body: "" });
    }
    if (u.hostname === "example.test")
      return route.fulfill({
        status: 200,
        contentType: "text/html",
        body: "<h1>Sample destination</h1>",
      });
    blocked++;
    return route.abort();
  });
  if (corrupt)
    await context.addInitScript(() => {
      if (sessionStorage.getItem("testSeeded")) return;
      sessionStorage.setItem("testSeeded", "1");
      localStorage.setItem("fc2favs", "{bad JSON");
      localStorage.setItem("fc2watchtimes", "[]");
      localStorage.setItem(
        "fc2searchhist",
        JSON.stringify(['<img src=x onerror="window.injected=true">']),
      );
    });
  const page = await context.newPage();
  if (clock) await page.clock.install();
  page.setDefaultTimeout(8000);
  page.on("pageerror", (e) => errors.push(e.message));
  await page.addInitScript(() => {
    window.longTasks = [];
    new PerformanceObserver((l) =>
      window.longTasks.push(...l.getEntries().map((x) => x.duration)),
    ).observe({ type: "longtask", buffered: true });
  });
  await page.goto("http://fixture.test/");
  return {
    context,
    page,
    errors,
    publishCatalog(value) { publishedCatalog = value; },
    failNextCatalog() { fail = true; },
    get catalogRequests() { return catalogRequests; },
    get manifestRequests() { return manifestRequests; },
    get media() {
      return media;
    },
    get blocked() {
      return blocked;
    },
  };
}
async function waitFeed(page) {
  await page.locator('#grid[aria-busy="false"] .video-card').first().waitFor();
}
async function nav(page, name) {
  const selector = (await page.locator(".bottom-nav").isVisible())
    ? ".bottom-nav"
    : ".sidebar";
  await page.locator(`${selector} [data-page="${name}"]`).click();
}
async function testNumberSort(browser, viewport) {
  const test = await setup(browser, viewport);
  try {
    const p = test.page;
    const catalog = JSON.parse(fs.readFileSync(path.join(root, "catalog.json")));
    const sample = catalog.items[0];
    const nums = ["1000000", "10000000", "999999", "8000001", "unknown", "8000000"];
    catalog.items = nums.map((num, i) => ({
      ...sample, code: `FC2-PPV-${num}`,
      code_num: i === 2 ? undefined : i === 1 ? Number(num) : num,
      title: i === 3 ? "別の検索対象" : "番号ソート対象",
      first_seen: `2026-09-${20 + i} 12:00:00`,
      fc2_rating: i === 5 ? 3.1 : 4.8,
      missav_rank_day: i + 1,
    }));
    test.publishCatalog(catalog);
    await p.reload();
    await waitFeed(p);
    const codes = () => p.locator("#grid .video-card").evaluateAll(
      (els) => els.map((el) => el.dataset.code.replace("FC2-PPV-", "")),
    );
    assert.equal((await codes())[0], "8000000", "Default stays discovery-date order");
    const ranking = await p.locator("#rankingRail").innerHTML();
    await p.locator("#sortSelect").selectOption("code_asc");
    assert.deepEqual(await codes(), ["999999", "1000000", "8000000", "8000001", "10000000", "unknown"]);
    await p.locator("#sortSelect").selectOption("code_desc");
    assert.deepEqual(await codes(), ["10000000", "8000001", "8000000", "1000000", "999999", "unknown"]);
    assert.equal(await p.locator("#rankingRail").innerHTML(), ranking, "Number sort preserves MissAV ranking");
    assert.equal(new URL(p.url()).searchParams.get("sort"), "code_desc");
    await p.reload();
    await waitFeed(p);
    assert.equal(await p.locator("#sortSelect").inputValue(), "code_desc");
    assert.equal((await codes())[0], "10000000", "Number order survives reload");
    assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Number sort fits mobile and desktop");
    await p.screenshot({ path: path.join(output, `number-sort-${viewport.width}.png`) });
    if (viewport.width < 768) await p.locator("#mobileSearch").click();
    await p.locator("#q").fill("番号ソート対象");
    await p.locator("#searchForm").evaluate((el) => el.requestSubmit());
    await p.locator("#sortSelect").selectOption("code_asc");
    assert.deepEqual(await codes(), ["999999", "1000000", "8000000", "10000000", "unknown"], "Number sort works with search");
    await p.locator("#filterButton").click();
    await p.locator('[data-filter="rating"][data-value="4.5"]').click();
    await p.locator("#filterDialog [data-close]").last().click();
    assert.deepEqual(await codes(), ["999999", "1000000", "10000000", "unknown"], "Number sort works with filters");
    await nav(p, "popular");
    assert.equal((await codes())[0], "1000000", "Popular page still uses rank, not number order");
    assert.equal(await p.locator("#sortSelect").isDisabled(), true);
    assert.deepEqual(test.errors, []);
    assert.equal(test.blocked, 0);
  } finally {
    await test.context.close();
  }
}
(async () => {
  const launch = () => chromium.launch({
    headless: true,
    ...(process.env.CHROMIUM_PATH
      ? { executablePath: process.env.CHROMIUM_PATH }
      : {}),
    args: [
      "--no-sandbox",
      ...(process.env.CHROMIUM_PATH ? ["--single-process", "--no-zygote"] : []),
    ],
  });
  let browser = await launch();
  const report = {};
  try {
    await testNumberSort(browser, { width: 1440, height: 980 });
    await browser.close();
    browser = await launch();
    await testNumberSort(browser, { width: 390, height: 844 });
    await browser.close();
    browser = await launch();
    const desktop = await setup(browser, { width: 1440, height: 980 }, true);
    const p = desktop.page;
    await waitFeed(p);
    await p.mouse.move(0, 0);
    assert.match(await p.locator("#syncOverview").innerText(), /新着 \+0 · 過去 \+11/);
    await p.locator("#syncOverview").click();
    assert.ok(await p.locator("#infoDialog").isVisible());
    assert.match(await p.locator("#syncDetails").innerText(), /本人確認が必要・待機中/);
    assert.match(await p.locator("#syncDetails").innerText(), /再試行目安/);
    assert.match(await p.locator("#syncDetails").innerText(), /次回 357ページ目から/);
    assert.match(await p.locator("#syncDetails").innerText(), /カタログ経路 停止中（再開目安 /);
    await p.locator("#infoDialog [data-close]").click();
    assert.match(await p.locator('#grid [data-code="FC2-PPV-8000000"] .card-meta').first().innerText(), /0回視聴/);
    assert.doesNotMatch(await p.locator('#grid [data-code="FC2-PPV-8000001"] .card-meta').first().innerText(), /回視聴/);
    assert.equal(await p.locator(".brand-mark").count(), 0, "Play logo is removed");
    assert.ok(await p.locator("#homeRankings").isVisible(), "MissAV ranking rail is visible on home");
    assert.equal(await p.locator("#rankingRail .ranking-card").count(), 10, "MissAV day ranking has 10 cards");
    await p.locator('[data-home-rank="week"]').click();
    assert.match(await p.locator("#rankingStatus").innerText(), /取得失敗.*前回の順位を表示/);
    assert.ok((await p.locator("#rankingRail").getAttribute("aria-label")).includes("週間"), "Ranking period switches");
    await p.locator("#rankingAll").click();
    assert.equal(await p.locator("#listTitle").innerText(), "MissAV 週間ランキング", "Ranking opens as a full list");
    await nav(p, "home");
    assert.match(await p.locator("#resultCount").innerText(), /7,064/);
    assert.ok((await p.locator(".video-card").count()) < 60);
    assert.equal(desktop.media, 0, "No videos downloaded before interaction");
    assert.equal(
      await p.evaluate(() => window.injected),
      undefined,
      "Titles are escaped",
    );
    await p.screenshot({ path: path.join(output, "desktop.png") });
    report.desktopInitial = {
      cards: await p.locator(".video-card").count(),
      htmlBytes: fs.statSync(path.join(root, "index.html")).size,
      longTasks: await p.evaluate(() => window.longTasks),
    };
    await p.locator("#q").fill("８００１２３４");
    await p.locator("#searchForm").evaluate((el) => el.requestSubmit());
    assert.equal(await p.locator(".video-card").count(), 1);
    assert.equal(
      await p.locator(".video-card").getAttribute("data-code"),
      "FC2-PPV-8001234",
    );
    await p.locator("[data-more]").first().click();
    await p.locator('[data-action="save"]').click();
    await nav(p, "popular");
    assert.equal(
      await p.locator(".video-card").first().getAttribute("data-code"),
      "FC2-PPV-8000049",
    );
    await nav(p, "library");
    await p.locator('#contextTabs [data-page="saved"]').click();
    assert.equal(
      await p.locator(".video-card").count(),
      1,
      "Saved library ignores previous popular filter",
    );
    await p.reload();
    await waitFeed(p);
    assert.equal(
      await p.locator(".video-card").count(),
      1,
      "Saved state persists",
    );
    const popupPromise = p.waitForEvent("popup");
    await p.locator(".card-title").first().click();
    await (await popupPromise).close();
    await nav(p, "history");
    assert.equal(await p.locator(".video-card").count(), 1);
    await nav(p, "home");
    await p.locator("#filterButton").click();
    await p.locator('[data-filter="rating"][data-value="4.5"]').click();
    await p.locator("#filterDialog [data-close]").last().click();
    assert.ok(
      Number((await p.locator("#resultCount").innerText()).replace(/\D/g, "")) <
        7064,
    );
    assert.ok(
      (await p.locator(".rating").allTextContents()).every(
        (t) => Number(t.match(/\d\.\d/)[0]) >= 4.5,
      ),
    );
    await nav(p, "library");
    assert.equal(
      await p.locator(".video-card").count(),
      1,
      "Library navigation clears hidden filters",
    );
    await nav(p, "home");
    for (let i = 0; i < 12; i++) {
      await p.evaluate(() => scrollTo(0, document.body.scrollHeight));
      await p.waitForTimeout(70);
    }
    assert.ok(
      (await p.locator(".video-card").count()) < 80,
      "DOM stays bounded after long scrolling",
    );
    report.deepScroll = {
      cards: await p.locator(".video-card").count(),
      scroll: await p.evaluate(() => scrollY),
    };
    await p.evaluate(() => scrollTo(0, 0));
    await p.waitForTimeout(100);
    assert.equal(
      await p.locator(".video-card").first().getAttribute("data-code"),
      "FC2-PPV-8000000",
    );
    await p.locator("#q").fill("存在しない検索文字列");
    await p.locator("#searchForm").evaluate((el) => el.requestSubmit());
    assert.equal(await p.locator(".video-card").count(), 0);
    assert.ok(await p.locator("#emptyState").isVisible());
    await nav(p, "home");
    assert.equal(await p.locator(".card-preview-button").count(), 0);
    assert.equal(await p.locator("#previewDialog").count(), 0);
    assert.ok(
      await p.locator(".thumb-link").first().isVisible(),
      "Thumbnail is the inline preview action",
    );
    await p.locator(".thumb-link").first().click();
    await p.waitForTimeout(100);
    assert.ok(
      await p.locator(".inline-preview-state.error").first().isVisible(),
      "Unavailable inline preview has actionable error",
    );
    const mediaBeforeRetry = desktop.media;
    await p.locator(".thumb-link").first().click();
    await p.waitForTimeout(100);
    assert.ok(desktop.media > mediaBeforeRetry, "Inline preview retry requests the media again");
    assert.equal(await p.locator("#previewPlayer").count(), 0);
    assert.deepEqual(desktop.errors, []);
    assert.equal(desktop.blocked, 0);
    await desktop.context.close();
    await browser.close();
    browser = await launch();

    const mobile = await setup(browser, { width: 390, height: 844 });
    const m = mobile.page;
    await waitFeed(m);
    await m.locator("#syncOverview").click();
    assert.match(await m.locator("#syncDetails").innerText(), /過去 11件追加/);
    assert.ok(await m.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Update details fit mobile");
    await m.locator("#infoDialog [data-close]").click();
    assert.ok(await m.locator(".bottom-nav").isVisible());
    assert.ok(
      (await m.locator(".card-preview-button").count()) === 0,
      "Card preview button is removed on mobile",
    );
    assert.ok(
      await m.locator(".thumb-link").first().isVisible(),
      "Thumbnail is easy to tap on mobile",
    );
    assert.equal(await m.locator("#q").isVisible(), false);
    assert.ok(
      await m.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      "No mobile horizontal overflow",
    );
    await m.screenshot({ path: path.join(output, "mobile.png") });
    await m.locator(".quick-later").first().click();
    await nav(m, "library");
    await m.locator('#contextTabs [data-page="later"]').click();
    assert.equal(await m.locator(".video-card").count(), 1);
    await nav(m, "home");
    await m.locator("#mobileSearch").click();
    await m.locator("#q").fill("8000010");
    await m.locator(".search-submit").click();
    assert.equal(await m.locator(".video-card").count(), 1);
    await m.locator("#searchBack").click();
    assert.equal(await m.locator("#q").isVisible(), false);
    await m.locator("[data-more]").first().click();
    assert.ok(await m.locator("#menuDialog").isVisible());
    await m.locator("#menuDialog [data-close]").click();
    await nav(m, "home");
    await m.setViewportSize({ width: 844, height: 390 });
    await m.waitForTimeout(100);
    assert.ok(
      await m.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
      "No landscape overflow",
    );
    assert.deepEqual(mobile.errors, []);
    assert.equal(mobile.blocked, 0);
    report.mobile = { passed: true };
    await mobile.context.close();
    await browser.close();
    browser = await launch();

    const retry = await setup(
      browser,
      { width: 1280, height: 800 },
      false,
      true,
    );
    await retry.page.locator("[data-retry]").waitFor();
    await retry.page.locator("[data-retry]").click();
    await waitFeed(retry.page);
    assert.deepEqual(retry.errors, []);
    await retry.context.close();
    await browser.close();
    browser = await launch();
    const refresh = await setup(browser, { width: 1280, height: 800 }, false, false, true);
    const r = refresh.page;
    await waitFeed(r);
    await r.mouse.move(0, 0);
    const initialCatalog = JSON.parse(fs.readFileSync(path.join(root, "catalog.json")));
    let response = r.waitForResponse((res) => new URL(res.url()).pathname === "/update.json");
    await r.clock.fastForward(5 * 60 * 1000);
    await (await response).finished();
    await r.clock.runFor(50);
    assert.equal(refresh.catalogRequests, 1, "Unchanged manifest does not redownload the full catalog");
    assert.equal(refresh.manifestRequests, 1);
    const nextCatalog = structuredClone(initialCatalog);
    nextCatalog.version = "test-version-two";
    nextCatalog.updated_at = "2026-09-27 20:00:00";
    nextCatalog.items[0].title = "更新済みサンプル";
    nextCatalog.items[0].preview = "https://media.example.test/sample.webm";
    for (const item of nextCatalog.items) delete item.missav_rank_day;
    nextCatalog.items[0].missav_rank_day = 1;
    nextCatalog.items.push({ ...nextCatalog.items[0], code: "FC2-PPV-8999999", code_num: "8999999", missav_rank_day: 2 });
    nextCatalog.update_status.discovery.archive_added = 14;
    nextCatalog.update_status.rankings.day = {status: "ok", count: 2, listed_count: 2, last_success_at: nextCatalog.updated_at};
    refresh.publishCatalog(nextCatalog);
    await r.clock.fastForward(5 * 60 * 1000);
    await r.waitForFunction(() => document.querySelector("[data-updated-at]").textContent === "2026-09-27 20:00:00");
    assert.match(await r.locator("#resultCount").innerText(), /7,065/);
    assert.equal(await r.locator('#grid [data-code="FC2-PPV-8000000"] .card-title').innerText(), "更新済みサンプル");
    assert.ok(await r.locator("#homeRankings").isVisible(), "Ranking remains available after automatic refresh");
    assert.equal(await r.locator("#rankingRail .ranking-card").count(), 2, "Old ranks disappear after a new snapshot");
    assert.equal(await r.locator('#rankingRail [data-code="FC2-PPV-8000049"]').count(), 0, "Previous winner is removed");
    assert.match(await r.locator("#syncOverview").innerText(), /過去 \+14/);
    assert.match(await r.locator("#rankingStatus").innerText(), /取得 2件／掲載 2件/);

    // Keep search, saved items, and a usable feed when a background download fails.
    await r.locator("#q").fill("8000000");
    await r.locator("#searchForm").evaluate((el) => el.requestSubmit());
    await r.locator("[data-more]").first().click();
    await r.locator('[data-action="save"]').click();
    await r.evaluate(() => document.activeElement.blur());
    refresh.publishCatalog({ ...nextCatalog, version: "test-version-three", updated_at: "2026-09-27 21:00:00" });
    refresh.failNextCatalog();
    response = r.waitForResponse((res) => new URL(res.url()).pathname === "/catalog.json" && res.status() === 503);
    await r.clock.fastForward(5 * 60 * 1000);
    await (await response).finished();
    await r.clock.runFor(50);
    assert.equal(await r.locator("#q").inputValue(), "8000000");
    assert.equal(await r.locator("#grid .video-card").count(), 1);
    assert.equal(await r.locator("[data-updated-at]").first().innerText(), "2026-09-27 20:00:00");
    await r.clock.fastForward(5 * 60 * 1000);
    await r.waitForFunction(() => document.querySelector("[data-updated-at]").textContent === "2026-09-27 21:00:00");
    assert.equal(await r.locator("#q").inputValue(), "8000000");
    assert.equal(await r.locator("#savedCount").innerText(), "1");

    // Real playing media defers catalog polling. Pending media has its own
    // timeout and retry checks in preview.cjs.
    await r.route("https://media.example.test/**", (route) => route.fulfill({
      status: 200, contentType: "video/webm",
      body: Buffer.from(fs.readFileSync(path.join(__dirname, "fixtures/preview.webm.base64"), "utf8"), "base64"),
    }));
    await r.locator(".thumb-link").first().click();
    await r.waitForFunction(() => document.querySelector("#grid video")?.currentTime > 0.1);
    assert.equal(await r.locator("#grid video").count(), 1);
    const countBeforePreview = refresh.manifestRequests;
    await r.clock.fastForward(5 * 60 * 1000);
    await r.clock.runFor(50);
    assert.equal(refresh.manifestRequests, countBeforePreview, "Playback defers background refresh");
    assert.equal(await r.locator("#grid video").count(), 1);
    await r.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await r.clock.fastForward(5 * 60 * 1000);
    await r.clock.runFor(50);
    assert.equal(refresh.manifestRequests, countBeforePreview, "Hidden pages do not poll");
    response = r.waitForResponse((res) => new URL(res.url()).pathname === "/update.json");
    await r.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await (await response).finished();
    assert.equal(refresh.manifestRequests, countBeforePreview + 1, "Returning to the page checks for updates");
    assert.deepEqual(refresh.errors, []);
    assert.equal(refresh.blocked, 0);
    await refresh.context.close();
    report.autoRefresh = { passed: true };
    report.completed = [
      "desktop and mobile navigation",
      "numeric FC2 order, mixed digit lengths, URL restore, search/filter combinations, and unchanged ranking",
      "search and full-width ID",
      "persistent saved/later/history",
      "popular ranking",
      "filter reset across navigation",
      "bounded scrolling DOM",
      "escaping and corrupt storage",
      "lazy media/error handling",
      "catalog failure/retry",
      "automatic refresh, lightweight polling, recovery, and preview preservation",
    ];
    fs.writeFileSync(
      path.join(output, "browser-results.json"),
      JSON.stringify(report, null, 2),
    );
    console.log(JSON.stringify(report, null, 2));
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
