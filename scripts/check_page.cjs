// Load a staged build of the page in Chromium and fail on what a reader would hit.
//
//     node scripts/check_page.cjs _site
//
// The page's own ?selftest=1 checks the payload against the scrape, but until Oct 2026
// nothing ran it: the selftest, the search and the keyboard paths were checked by hand
// or not at all, so a page that threw on load would have deployed green. This serves the
// staged directory on 127.0.0.1 and checks, in order:
//
//   1. ?selftest=1 ends "all checks passed", with no page error on the way;
//   2. the page loads with no page error and asks for nothing off this server, on a
//      desktop and a phone viewport;
//   3. a space typed into the empty search box leaves the table where the reader
//      scrolled it, and a search made after scrolling halfway down the full list narrows
//      the count and shows its first rows (fixed in Nov 2026: it drew from the old scroll
//      position, past the end of the result, so the table stayed empty under the count;
//      only a new list goes back to the top), and Tab and
//      Enter open a row without dropping focus on the body (fixed in Oct 2026: every
//      scroll re-rendered the focused row away);
//   4. axe-core finds no WCAG 2.1 A or AA violation with a record, the explainer or the
//      filters open, on both viewports, and Escape shuts the record and returns to its row;
//   5. the search finds a vendor however its name is punctuated, spaced or ordered, the
//      Agency box answers to "dot", and a "Began or ends" preset narrows the table, goes
//      into the address and comes back out of it with Reset (added in Nov 2026, when
//      "j.e. dunn" and "je dunn" found two different sets of records), and the list of
//      agencies opens inside the screen on both viewports.
//   6. "Totals by agency" adds up to the status bar's total, one line per agency; clicking
//      an agency shows exactly that line's records and amount; the download has every
//      line; and axe finds nothing in the totals view on either viewport (added in Dec
//      2026 with the totals, which readers quote, so a sum that disagrees with the
//      records it came from must not deploy).
//   7. at fourteen window sizes from 320x568 to 1920x1080 the list is at least 220px tall
//      with whole rows clear of everything else on the page, no amount, document number or
//      begin date is cut, and nothing scrolls sideways (added with the Dec 2026 side rail,
//      in place of the test that the filter bar was only sticky where it fit).
//
// Each failure is a ::error line, and any of them exits 1. Needs playwright and
// axe-core: pages.yml and ci.yml install pinned versions outside the checkout for the
// run, rather than into a package.json, because the page itself has no build step and
// no dependencies -- the same reasoning as lint_page.py running eslint through npx.

"use strict";

const fs = require("fs");
const http = require("http");
const path = require("path");
const { chromium } = require("playwright");

const AXE = fs.readFileSync(require.resolve("axe-core/axe.min.js"), "utf8");
const ROOT = path.resolve(process.argv[2] || ".");
const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".json": "application/json",
  ".js": "text/javascript",
  ".bin": "application/octet-stream",
};
// The selftest fetches every block it samples; on a runner that is about a minute.
const SELFTEST_MS = 10 * 60 * 1000;
const LOAD_MS = 3 * 60 * 1000;
const VIEWPORTS = { desktop: { width: 1366, height: 900 }, phone: { width: 390, height: 844 } };

let failures = 0;
function fail(what, detail) {
  failures++;
  const text = String(detail || "").replace(/%/g, "%25").replace(/\r/g, "%0D").replace(/\n/g, "%0A");
  console.log(`::error title=Page check: ${what}::${text}`);
}

function serve() {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    let file = path.join(ROOT, decodeURIComponent(url.pathname));
    if (file !== ROOT && !file.startsWith(ROOT + path.sep)) {
      res.writeHead(403);
      res.end();
      return;
    }
    if (url.pathname.endsWith("/")) file = path.join(file, "index.html");
    fs.readFile(file, (err, body) => {
      if (err) {
        res.writeHead(404);
        res.end();
        return;
      }
      res.writeHead(200, { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream" });
      res.end(body);
    });
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

async function open(browser, base, viewport, query, forAxe) {
  // bypassCSP only where axe-core is injected: the page's own policy (see
  // scripts/page_csp.py) rightly refuses any script but its own. The selftest
  // runs under the policy, so a page it would block fails there.
  const context = await browser.newContext({ viewport, bypassCSP: !!forAxe });
  const page = await context.newPage();
  const errors = [];
  const external = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("requestfailed", (r) => {
    if (r.url().startsWith(base)) errors.push(`${r.url()}: ${r.failure() && r.failure().errorText}`);
  });
  // Nothing off this server: the page promises no third-party requests, and a check
  // that let them through would pass or fail on someone else's uptime.
  await page.route("**/*", (route) => {
    if (route.request().url().startsWith(base)) return route.continue();
    external.push(route.request().url());
    return route.abort();
  });
  await page.goto(base + "index.html" + (query || ""));
  return { context, page, errors, external };
}

async function checkSelftest(browser, base) {
  const { context, page, errors } = await open(browser, base, VIEWPORTS.desktop, "?selftest=1");
  // The script starts at once or never: a Content-Security-Policy whose hash is
  // stale blocks it, and the page then sits on "Loading…" for every later wait.
  const ran = await page.waitForFunction(() => document.getElementById("load-text").textContent !== "Loading…",
    null, { timeout: 30000 }).then(() => true, () => false);
  if (!ran) {
    fail("the page's script never ran", errors.join("\n") ||
      "still 'Loading…' after 30 s; is the Content-Security-Policy hash stale? (scripts/page_csp.py)");
    await context.close();
    return false;
  }
  const done = await page.waitForFunction(() => {
    const r = document.getElementById("report");
    return r && /\n(all checks passed|\d+ CHECK\(S\) FAILED)\n/.test(r.textContent);
  }, null, { timeout: SELFTEST_MS }).then(() => true, () => false);
  const report = await page.$eval("#report", (r) => r.textContent).catch(() => "");
  console.log("selftest:\n" + report.split("\n").map((l) => "  " + l).join("\n"));
  if (!done) fail("selftest did not finish", report.split("\n").slice(-5).join("\n") || "no report at all");
  for (const line of report.split("\n").filter((l) => l.startsWith("FAIL"))) fail("selftest", line);
  await checkSearch(page);
  for (const e of errors) fail("page error during the selftest", e);
  await context.close();
  return true;
}

// What a vendor search must and must not find. Names are ones the state publishes; each
// "false" is a match an earlier draft of the rule made. Run against the page's own
// functions, which ?selftest=1 publishes on window.neContracts.
const VENDOR_CASES = [
  ["je dunn", "J.E. DUNN CONSTRUCTION COMPANY", true],
  ["j.e. dunn", "JE DUNN CONSTRUCTION CO", true],
  ["jedunn", "J.E DUNN CONSTRUCTION COMPANY", true],
  ["je dunn const", "J.E. DUNN CONSTRUCTION COMPANY", true],
  ["u.s. bank", "US BANK NATIONAL ASSOCIATION", true],
  ["o'neill", "ONEILL AUTO SUPPLY INC", true],
  ["oneill", "O NEILL, JESSICA JANAE", true],
  ["hy-vee", "HYVEE, OMAHA", true],
  ["john smith", "SMITH, JOHN W", true],
  ["blue cross blue shield", "BLUE CROSS AND BLUE SHIELD OF NEBRASKA", true],
  ["roche diagnostics", "ROCHEDIAGNOSTICSCORPORATION", true],
  ["at&t", "AT & T", true],
  ["mart", "WALMART STORE 2432", true],
  ["at&t", "ATTORNEY GENERAL", false],
  ["at&t", "AT HOME TILE", false],
  ["3m", "OPTION 3 MATERIAL HANDLING LLC", false],
  ["hdr", "T & H DRYWALL SERVICES INC", false],
  ["mcdonald's", "MCDONALD, STEPHANIE", false],
  ["d & d", "R & D SYST INC", false],
  ["blue blue", "BLUE CROSS", false],
  ["wal mart", "MARTHA WALLACE", false],
  ["art supply", "MEDSUPPLY PARTNERS", false],
];
const MARK_CASES = [
  ["john smith", "SMITH, JOHN W", "<mark>SMITH</mark>, <mark>JOHN</mark> W"],
  ["je dunn", "J.E. DUNN & CO", "<mark>J.E. DUNN</mark> &amp; CO"],
  ["dunn", "J.E. DUNN & CO", "J.E. <mark>DUNN</mark> &amp; CO"],
];
// [agency, typed, answer]: "" for its own name, the alias when only that matches.
const AGENCY_CASES = [
  ["Roads, Department of", "roads", ""],
  ["Roads, Department of", "dot", "DOT"],
  ["Roads, Department of", "department of transportation", "Transportation, Department of"],
  ["Roads, Department of", "dhhs", null],
  ["Health & Human Services, Department of", "health and human", ""],
  ["Workers' Compensation Court", "workers comp", ""],
  ["Attorney General", "ag", "AG"],
  ["Educational Telecommunications Commission", "ag", null],
];
const WHEN_CASES = [
  ["began30", 20261109, { ends: false, from: 20261010, to: 20261109 }],
  ["ends90", 20261109, { ends: true, from: 20261109, to: 20270207 }],
  ["ends30", 20240215, { ends: true, from: 20240215, to: 20240316 }],
  ["began365", 20261109, null],
];

// [typed, the other words it finds whole]: plurals find singulars and -y finds -ies.
// Each empty list is a word that only looks plural, or is too short to tell.
const TERM_CASES = [
  ["tasers", ["taser"]], ["batteries", ["battery"]], ["battery", ["batteries"]],
  ["boxes", ["box"]], ["churches", ["church"]], ["bridges", ["bridge"]],
  ["news", []], ["cars", []], ["glass", []], ["status", []], ["key", []],
];

// [typed, bound]: null where the box's value is not a whole number this can read.
const AMOUNT_CASES = [
  ["50000", 50000], ["$50,000", 50000], ["1e6", 1000000], ["2.5E3", 2500],
  ["-10", -10], [".5", 0.5], ["50k", null], ["1e", null], ["", null],
];
// [status index, raw end date, shown]: the placeholder reads differently once ended.
const END_CASES = [
  [false, 20991231, "open-ended"], [true, 20990101, "ended, date not recorded"],
  [true, 20250630, "06/30/2025"],
];

async function checkSearch(page) {
  const wrong = await page.evaluate(([vendors, marks, agencies, whens, amounts, ends, terms]) => {
    const t = window.neContracts, out = [];
    for (const name of ["vendorPlan", "vendorRanges", "markRanges", "agencyMatch", "whenRange",
                        "amountBound", "endShown", "termForms"]) {
      if (!t || typeof t[name] !== "function") return [`window.neContracts.${name} is not there`];
    }
    for (const [typed, name, want] of vendors) {
      const got = t.vendorRanges(name.toLowerCase(), t.vendorPlan(typed)) !== null;
      if (got !== want) out.push(`"${typed}" ${got ? "finds" : "does not find"} ${name}`);
    }
    for (const [typed, name, want] of marks) {
      const got = t.markRanges(name, t.vendorRanges(name.toLowerCase(), t.vendorPlan(typed)));
      if (got !== want) out.push(`"${typed}" marks ${name} as ${got}, not ${want}`);
    }
    for (const [name, typed, want] of agencies) {
      const got = t.agencyMatch(name, typed);
      if (got !== want) out.push(`agency "${typed}" against ${name}: ${JSON.stringify(got)}, not ${JSON.stringify(want)}`);
    }
    for (const [name, day, want] of whens) {
      const got = JSON.stringify(t.whenRange(name, day));
      if (got !== JSON.stringify(want)) out.push(`${name} from ${day}: ${got}, not ${JSON.stringify(want)}`);
    }
    for (const [typed, want] of amounts) {
      const n = t.amountBound(typed), got = isNaN(n) ? null : n;
      if (got !== want) out.push(`amount "${typed}" reads as ${got}, not ${want}`);
    }
    for (const [expired, raw, want] of ends) {
      const got = t.endShown(raw, expired);
      if (got !== want) out.push(`end ${raw} (${expired ? "Expired" : "Active"}) shows "${got}", not "${want}"`);
    }
    for (const [typed, want] of terms) {
      const got = JSON.stringify(t.termForms(typed));
      if (got !== JSON.stringify(want)) out.push(`"${typed}" also finds ${got}, not ${JSON.stringify(want)}`);
    }
    return out;
  }, [VENDOR_CASES, MARK_CASES, AGENCY_CASES, WHEN_CASES, AMOUNT_CASES, END_CASES, TERM_CASES]);
  for (const w of wrong) fail("search matching", w);
  console.log(`search: ${VENDOR_CASES.length + MARK_CASES.length + AGENCY_CASES.length + WHEN_CASES.length +
    AMOUNT_CASES.length + END_CASES.length + TERM_CASES.length} ` +
    `known answers, ${wrong.length} wrong`);

  // The same thing through the page: the functions being right is no use if the filter
  // does not call them. Take a vendor from the table and look for it two other ways.
  const count = () => page.$eval("#count", (e) => e.textContent.split(" of ")[0]);
  const search = async (text) => {
    const was = await count();
    await page.fill("#q", text);
    await page.waitForFunction((old) => document.getElementById("count").textContent.split(" of ")[0] !== old,
      was, { timeout: 5000 }).catch(() => {});
    return page.$$eval("#rows tr[data-row] td.vendor", (cells) => cells.map((c) => ({
      name: c.textContent, marked: !!c.querySelector("mark") })));
  };
  const picked = (await search("kiewit")).find((r) => /[a-z0-9]{3}[^a-z0-9]+[a-z0-9]{3}/i.test(r.name));
  if (!picked) {
    console.log("search: no two-word vendor under \"kiewit\" to look for another way");
  } else {
    const parts = picked.name.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
    for (const [how, typed] of [["run together", parts.join("")], ["in reverse", parts.slice().reverse().join(" ")]]) {
      const rows = await search(typed);
      const hit = rows.find((r) => r.name === picked.name);
      console.log(`search: "${typed}" (${picked.name}, ${how}): ${await count()} record(s)`);
      if (!hit) fail("search", `"${typed}" did not find ${picked.name}, which "kiewit" does`);
      else if (!hit.marked) fail("search", `"${typed}" found ${picked.name} but marked nothing in it`);
    }
  }
  await page.fill("#q", "");
  await checkTextSearch(page, search, count);

  const hasRoads = await page.$$eval("#entity option", (os) => os.some((o) => o.textContent === "Roads, Department of"));
  if (hasRoads) {
    await page.fill("#entity-q", "dot");
    const offered = await page.$$eval("#entity-list li[role=option]", (ls) => ls.map((l) => l.textContent));
    if (offered.length !== 1 || !/^Roads, Department of/.test(offered[0])) {
      fail("agency box", `"dot" offered ${JSON.stringify(offered)}, not Roads, Department of alone`);
    }
    await page.keyboard.press("Enter");
    const chosen = await page.$eval("#entity", (s) => s.options[s.selectedIndex].textContent);
    console.log(`agency: "dot" then Enter chose ${chosen}`);
    if (chosen !== "Roads, Department of") fail("agency box", `"dot" then Enter chose "${chosen}"`);
  }

  const all = await count();
  await page.selectOption("#when", "began90");
  await page.waitForFunction((old) => document.getElementById("count").textContent.split(" of ")[0] !== old,
    all, { timeout: 5000 }).catch(() => {});
  const recent = await count();
  const linked = new URL(page.url()).searchParams.get("when");
  console.log(`when: began90 leaves ${recent} of ${all} (address says when=${linked})`);
  if (recent === all) fail("began or ends", `"Began, last 90 days" left the count at ${all}`);
  if (linked !== "began90") fail("began or ends", `the address carries when=${linked}, not began90`);
  await checkChanges(page, count);
  await page.selectOption("#sort", "3:1");
  // Type is a pair of radio buttons over a hidden select since the Dec 2026 side rail:
  // the button has to filter, and Reset has to move the button back, not only the select.
  await page.check('#type-set input[value="Contract"]');
  const typed = new URL(page.url()).searchParams;
  if (typed.get("type") !== "Contract" || typed.get("sort") !== "begins") {
    fail("filters", `the address carries type=${typed.get("type")}, sort=${typed.get("sort")}, not Contract, begins`);
  }
  await page.click("#reset");
  if (!(await page.isChecked('#type-set input[value=""]'))) fail("reset", "Reset left the Type button on Contract");
  if ((await page.inputValue("#sort")) !== "2:-1") fail("reset", "Reset left the Sort box off Amount, largest first");
  await page.waitForFunction(() => !/[?&](when|sort|agency|type)=/.test(location.search), null, { timeout: 5000 }).catch(() => {});
  const left = new URL(page.url()).searchParams;
  for (const key of ["when", "sort", "agency", "type"]) {
    if (left.has(key)) fail("reset", `Reset left ${key}=${left.get(key)} in the address`);
  }
}

// Vendor and topic words together, and the AI-summary box. Only where the build
// carries the text: CI's weekly rebuild has no descriptions. The counts are the
// state's data, so what must hold is relative: a plural finds at least what its
// singular does, and every row found only through a summary says so.
async function checkTextSearch(page, search, count) {
  const has = await page.evaluate(() => ({
    desc: document.body.classList.contains("has-descriptions"),
    ai: !document.getElementById("inai-field").hidden,
  }));
  if (!has.desc) {
    console.log("text search: this build has no descriptions to search");
    return;
  }
  const tick = async (box) => {
    await page.check(box);
    await page.waitForFunction((b) => !document.getElementById(b).parentNode.classList.contains("busy"),
      box.slice(1), { timeout: LOAD_MS }).catch(() => {});
  };
  const number = async () => +(await count()).replace(/\D/g, "");
  await tick("#indesc");
  const pair = await search("kiewit bridge");
  const pairs = await number();
  console.log(`text search: "kiewit bridge" with descriptions: ${pairs} record(s)`);
  if (!pairs) fail("text search", `"kiewit bridge" found nothing with descriptions ticked`);
  else if (!pair.every((r) => r.marked)) fail("text search", `"kiewit bridge" drew a row with no vendor word marked`);
  await search("taser");
  const one = await number();
  await search("tasers");
  const many = await number();
  console.log(`text search: "taser" ${one}, "tasers" ${many}`);
  // Not many >= one: "taser" also finds the vendor TASER INTERNATIONAL by its name,
  // which "tasers" does not. What the plural must do is find the singular's text.
  if (one && !many) fail("text search", `"tasers" found nothing, though "taser" found ${one}`);

  if (!has.ai) {
    console.log("text search: this build has no AI summary index");
  } else {
    const before = await number();
    await tick("#inai");
    await page.waitForFunction((old) => +document.getElementById("count").textContent.split(" of ")[0]
      .replace(/\D/g, "") !== old, before, { timeout: 5000 }).catch(() => {});
    const after = await number();
    const marks = await page.$$eval("#rows tr[data-row] .aimatch", (m) => m.length);
    const note = await page.$eval("#count", (e) => (/([\d,]+) found only in AI summaries/.exec(e.textContent) || [])[1] || "0");
    console.log(`text search: "tasers" with AI summaries: ${after} record(s), ${note} only through one, ${marks} marked on screen`);
    if (after < before) fail("text search", `ticking AI summaries took "tasers" from ${before} to ${after}`);
    if (+note.replace(/,/g, "") !== after - before) {
      fail("text search", `${after - before} rows were added by AI summaries but the count says ${note}`);
    }
    // The table draws only the rows on screen, so an AI row further down carries its
    // mark unseen; but no row may carry one the count does not account for.
    if (marks > after - before) fail("text search", `${marks} rows marked AI, but only ${after - before} were found through one`);
    const linked = new URL(page.url()).searchParams.get("inai");
    if (linked !== "1") fail("text search", `the address carries inai=${linked}, not 1`);
    await page.uncheck("#inai");
  }
  await page.uncheck("#indesc");
  await page.fill("#q", "");
}

// The page's own totals against the page's own records: the same rows, added two ways.
async function checkTotals(browser, base, name) {
  const { context, page, errors, external } = await open(browser, base, VIEWPORTS[name], "?by=agency", true);
  const ready = await page.waitForFunction(() => document.querySelector("#totals table"),
    null, { timeout: LOAD_MS }).then(() => true, () => false);
  if (!ready) {
    fail(`${name}: totals`, "?by=agency never drew its table " + errors.join("\n"));
    await context.close();
    return;
  }
  const money = (t) => Number(String(t).replace(/[^0-9.-]/g, ""));
  const got = await page.evaluate(() => {
    const count = document.getElementById("count").textContent;
    const lines = [...document.querySelectorAll("#totals tbody tr")].map((tr) => ({
      agency: tr.cells[0].textContent, total: tr.cells[1].textContent, records: tr.cells[3].textContent }));
    return { count, lines, tableHidden: document.getElementById("scroller").hidden };
  });
  const records = got.lines.reduce((n, l) => n + money(l.records), 0);
  const total = got.lines.reduce((n, l) => n + money(l.total), 0);
  const shownRecords = money(got.count.split(" of ")[0]);
  const shownTotal = money((got.count.split(" · ")[1] || "").split(" in ")[0]);
  console.log(`${name}: totals by agency: ${got.lines.length} lines, ${records} records, $${total} ` +
    `(status bar: ${shownRecords} records, $${shownTotal})`);
  if (!got.tableHidden) fail(`${name}: totals`, "the records table is still shown under the totals");
  if (records !== shownRecords) fail(`${name}: totals`, `the lines add up to ${records} records, the status bar says ${shownRecords}`);
  // Each line is rounded to the dollar, so the sum of the lines may be off by under $1 a line.
  if (Math.abs(total - shownTotal) > got.lines.length) {
    fail(`${name}: totals`, `the lines add up to $${total}, the status bar says $${shownTotal}`);
  }
  await axe(page, `${name}: totals`);
  if (name === "desktop" && got.lines.length > 1) {
    const [download] = await Promise.all([page.waitForEvent("download", { timeout: 30000 }), page.click("#totals-csv")]);
    const text = fs.readFileSync(await download.path(), "utf8");
    const lines = text.split("\n").length - 1;
    console.log(`${name}: totals download ${download.suggestedFilename()}: ${lines} line(s)`);
    if (lines !== got.lines.length) fail("totals download", `${lines} line(s) for ${got.lines.length} agencies on the page`);
    const second = got.lines[1];
    await page.click("#totals tbody tr:nth-child(2) button[data-agency]");
    await page.waitForFunction(() => !document.getElementById("scroller").hidden, null, { timeout: 5000 }).catch(() => {});
    const after = await page.$eval("#count", (e) => e.textContent);
    const n = money(after.split(" of ")[0]), amt = money((after.split(" · ")[1] || "").split(" in ")[0]);
    console.log(`${name}: totals: ${second.agency} shows ${n} records, $${amt}`);
    if (n !== money(second.records) || amt !== money(second.total)) {
      fail("totals drill-down", `${second.agency} says ${second.records} records, ${second.total}; ` +
        `clicking it shows ${n} records, $${amt}`);
    }
    if (new URL(page.url()).searchParams.has("by")) fail("totals drill-down", "the address still says by=");
  }
  for (const e of errors) fail(`${name}: totals: page error`, e);
  for (const u of new Set(external)) fail(`${name}: totals: request off this server`, u);
  await context.close();
}

// What changed (Dec 2026): the When box's "new" and "amount changed" presets and the First
// seen sort, on a build that carries firstseen.bin and changes.json. A build without them
// offers neither, and this says so rather than failing.
async function checkChanges(page, count) {
  const offered = await page.$eval("#when-seen", (g) => !g.disabled);
  if (!offered) {
    console.log("changes: this build has no first-seen dates; the presets are not offered");
    return;
  }
  const plan = await page.evaluate(() => {
    const t = window.neContracts;
    return [JSON.stringify(t.seenPlan("new7", t.isoDay("2026-12-23"))),
            JSON.stringify(t.seenPlan("seen-2026-11-08", 0)), t.dayYmd(t.isoDay("2026-03-01"))];
  });
  const want = [JSON.stringify({ from: 20804, to: 20810, wantNew: true, wantAmt: false }),
                JSON.stringify({ from: 20765, to: 20765, wantNew: true, wantAmt: true }), 20260301];
  plan.forEach((got, i) => {
    if (got !== want[i]) fail("changes", `seenPlan/dayYmd case ${i}: ${got}, not ${want[i]}`);
  });
  for (const preset of ["new7", "amt30"]) {
    const was = await count();
    await page.selectOption("#when", preset);
    await page.waitForFunction((old) => document.getElementById("count").textContent.split(" of ")[0] !== old,
      was, { timeout: 5000 }).catch(() => {});
    const got = await count(), linked = new URL(page.url()).searchParams.get("when");
    console.log(`changes: ${preset} leaves ${got} (address says when=${linked})`);
    if (got === "0" || got === was) fail("changes", `${preset} left the count at ${got}`);
    if (linked !== preset) fail("changes", `the address carries when=${linked}, not ${preset}`);
  }
  // Newest first by First seen: the top row carries a date, and no row below it a later one.
  await page.selectOption("#when", "");
  await page.selectOption("#sort", "8:-1");
  const dates = await page.$$eval("#rows tr[data-row] td.seen", (cells) => cells.map((c) => c.textContent));
  const key = (d) => d ? d.slice(6) + d.slice(0, 2) + d.slice(3, 5) : "";
  const sorted = dates.length > 0 && dates[0] !== "" &&
    dates.every((d, i) => i === 0 || key(d) <= key(dates[i - 1]));
  console.log(`changes: First seen, newest first, opens on ${dates[0] || "(blank)"}`);
  if (!sorted) fail("changes", `First seen newest first drew ${JSON.stringify(dates.slice(0, 5))}`);
}

// axe-core over the page as it stands, for what WCAG 2.1 A and AA ask.
async function axe(page, what) {
  if (!(await page.evaluate(() => !!window.axe))) await page.addScriptTag({ content: AXE });
  const found = await page.evaluate(() => window.axe.run(document, {
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] },
  }));
  for (const v of found.violations) {
    fail(`${what}: axe ${v.id}`, `${v.help} (${v.nodes.length} element(s)), e.g. ` +
      v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join("; "));
  }
  console.log(`${what}: axe: ${found.violations.length} violation(s), ${found.passes.length} rule(s) passed`);
}

// The list can be brought on screen whole, with nothing laid over it, at every size. Sep
// 2026: a filter bar pinned to the top of a phone was taller than the phone, and not one
// row could be scrolled out from under it, while the data and the selftest were right.
const SIZES = [[320, 568], [375, 667], [390, 664], [430, 932], [667, 375], [844, 390], [932, 430],
               [768, 1024], [861, 541], [1024, 768], [1279, 800], [1280, 600], [1366, 657], [1920, 1080]];
async function checkSizes(browser, base) {
  const { context, page } = await open(browser, base, VIEWPORTS.desktop);
  await page.waitForFunction(() => !document.getElementById("scroller").hidden, null, { timeout: LOAD_MS });
  for (const [width, height] of SIZES) {
    await page.setViewportSize({ width, height });
    const got = await page.evaluate(async () => {
      const s = document.getElementById("scroller");
      s.scrollIntoView({ block: "start" });
      await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
      const box = s.getBoundingClientRect(), clear = [];
      const rows = [...document.querySelectorAll("#rows tr[data-row]")];
      for (const tr of rows) {
        const r = tr.getBoundingClientRect();
        if (r.top < box.top - 1 || r.bottom > box.bottom + 1 || r.bottom > innerHeight) continue;
        const at = [r.top + 2, r.bottom - 2].map((y) => document.elementFromPoint(r.left + r.width / 2, y));
        if (at.every((e) => e && tr.contains(e))) clear.push(tr.dataset.row);
      }
      const cut = rows.filter((tr) => ["amt", "doc", "begin"].some((c) => {
        const td = tr.querySelector("td." + c), a = td.querySelector("a") || td;
        return a.scrollWidth > a.clientWidth + 1 && a.clientWidth > 0;
      })).length;
      return { height: Math.round(box.height), clear: clear.length, cut, drawn: rows.length,
               sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth };
    });
    console.log(`${width}x${height}: list ${got.height} px, ${got.clear} whole rows clear, ` +
      `${got.cut} of ${got.drawn} with a cut value, ${got.sideways} px sideways`);
    if (got.height < 219 || got.clear < 2) fail(`list at ${width}x${height}`, `${got.height} px tall with ${got.clear} rows clear of everything else`);
    if (got.cut) fail(`list at ${width}x${height}`, `${got.cut} rows cut an amount, a document number or a date`);
    if (got.sideways > 0) fail(`page at ${width}x${height}`, `it scrolls ${got.sideways} px sideways`);
  }
  await context.close();
}

async function checkPage(browser, base, name) {
  const { context, page, errors, external } = await open(browser, base, VIEWPORTS[name], undefined, true);
  const loaded = await page.waitForFunction(() => !document.getElementById("scroller").hidden,
    null, { timeout: LOAD_MS }).then(() => true, () => false);
  if (!loaded) {
    fail(`${name}: the table never appeared`, errors.join("\n"));
    await context.close();
    return;
  }

  const count = () => page.$eval("#count", (e) => e.textContent);
  const before = await count();
  // The very end of the full list must be reachable: until Dec 2026 the script
  // assumed 33px rows that drew at 37.5, and the last 3-7 records sat below the
  // bottom of the scroll range (audit F3).
  const bottom = await page.evaluate(async () => {
    const s = document.getElementById("scroller");
    for (let i = 0; i < 4; i++) {
      s.scrollTop = s.scrollHeight;
      await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    }
    const rows = [...document.querySelectorAll("#rows tr[data-row]")];
    const last = rows[rows.length - 1];
    const edge = s.getBoundingClientRect().top + s.clientTop + s.clientHeight;
    const gap = last ? last.getBoundingClientRect().bottom - edge : null;
    s.scrollTop = 0;
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    return gap;
  });
  console.log(`${name}: last row ends ${bottom === null ? "?" : bottom.toFixed(1)} px from the bottom edge`);
  if (bottom === null || bottom > 1.5) {
    fail(`${name}: end of the list`, `the last drawn row ends ${bottom} px below the scroller's bottom edge`);
  }
  // Halfway down the full list first: a reader who drags the scrollbar and then searches.
  const from = await page.$eval("#scroller", (s) => {
    s.scrollTop = Math.floor((s.scrollHeight - s.clientHeight) / 2);
    return s.scrollTop;
  });
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
  // The same list again must not move: a space trims to the empty search the table already shows.
  await page.fill("#q", " ");
  await page.waitForTimeout(600);
  const stayed = await page.$eval("#scroller", (s) => s.scrollTop);
  if (stayed !== from) {
    fail(`${name}: unchanged search`, `a space in the empty search box moved the table from ${from} px to ${stayed} px; ` +
      "only a new list should start at its top");
  }
  await page.fill("#q", "kiewit");
  await page.waitForFunction((was) => document.getElementById("count").textContent !== was,
    before, { timeout: 30000 }).catch(() => {});
  const after = await count();
  const shown = await page.$$eval("#rows tr[data-row]", (rows) => rows.length);
  console.log(`${name}: search "kiewit" from ${from} px down: ${after}`);
  if (after === before || !shown) fail(`${name}: search`, `"kiewit" left the count at "${after}" with ${shown} rows drawn`);
  // Drawn is not enough: the rows have to be on screen, and they have to be the first.
  const visible = await page.waitForFunction(() => {
    const box = document.getElementById("scroller").getBoundingClientRect();
    return Array.prototype.some.call(document.querySelectorAll("#rows tr[data-row]"), (tr) => {
      const r = tr.getBoundingClientRect();
      return r.height > 0 && r.bottom > box.top && r.top < box.bottom;
    });
  }, null, { timeout: 2000 }).then(() => true, () => false);
  const top = await page.$eval("#scroller", (s) => s.scrollTop);
  if (!visible || top !== 0) {
    fail(`${name}: search after scrolling`, `"kiewit" from ${from} px down left ${visible ? "rows on screen" : "no row on screen"} ` +
      `at scroll position ${top} px; a new result should start at its top`);
  }

  const opens = await page.$("#rows tr[data-row][tabindex]");
  if (opens) {
    await page.focus("#rows tr[data-row][tabindex]");
    // Where focus was before each Tab and what the table looked like when it fell, so a
    // failure says which row was lost and how, not only that one was.
    const where = () => page.evaluate(() => {
      const a = document.activeElement, s = document.getElementById("scroller");
      const drawn = Array.prototype.map.call(document.querySelectorAll("#rows tr[data-row]"), (t) => t.dataset.row);
      return `focus ${a.tagName}${a.id ? "#" + a.id : ""}${a.dataset && a.dataset.row ? " row " + a.dataset.row : ""}, ` +
        `scrollTop ${s.scrollTop}, ${drawn.length} rows drawn (${drawn[0]}..${drawn[drawn.length - 1]})`;
    });
    // The row each Tab should land on: the next one in the list, which is the next
    // drawn row whenever one is drawn. Over the 15M px cap the browser's own
    // scrolling used to move the list two to four rows per Tab, so rows were skipped.
    const focusedRow = () => page.evaluate(() => {
      const tr = document.activeElement && document.activeElement.closest &&
        document.activeElement.closest("#rows tr[data-row]");
      return tr ? tr.dataset.row : null;
    });
    const nextDrawn = () => page.evaluate(() => {
      const tr = document.activeElement && document.activeElement.closest &&
        document.activeElement.closest("#rows tr[data-row]");
      const next = tr && tr.nextElementSibling;
      return next && next.dataset && next.dataset.row ? next.dataset.row : null;
    });
    let dropped = 0, skipped = 0, left = 0;
    const lost = [];
    for (let i = 0; i < 30; i++) {
      const before = await where();
      const expect = await nextDrawn();
      await page.keyboard.press("Tab");
      if (await page.evaluate(() => document.activeElement === document.body)) {
        dropped++;
        lost.push(`Tab ${i + 1}: before ${before}; after ${await where()}`);
        continue;
      }
      const got = await focusedRow();
      if (got === null) {
        left++;
        lost.push(`Tab ${i + 1}: left the table; before ${before}; after ${await where()}`);
      } else if (expect !== null && got !== expect) {
        skipped++;
        lost.push(`Tab ${i + 1}: landed on row ${got}, not the next row ${expect}; before ${before}`);
      }
    }
    lost.forEach((l) => console.log(`${name}: keyboard: ${l}`));
    if (dropped) fail(`${name}: keyboard`, `focus fell to the body ${dropped} times in 30 Tabs through the rows`);
    if (left) fail(`${name}: keyboard`, `focus left the table ${left} times in 30 Tabs through the rows`);
    if (skipped) fail(`${name}: keyboard`, `Tab skipped past the next record ${skipped} times in 30 Tabs`);
    await page.focus("#rows tr[data-row][tabindex]");
    await page.keyboard.press("Enter");
    const panel = await page.waitForFunction(() => !document.getElementById("detail").hidden,
      null, { timeout: 30000 }).then(() => true, () => false);
    const focus = await page.evaluate(() => {
      const a = document.activeElement;
      return a === document.body ? "the body" : a.tagName.toLowerCase() + (a.dataset.row ? " " + a.dataset.row : "");
    });
    console.log(`${name}: Enter on a row: panel ${panel ? "open" : "NOT open"}, focus on ${focus}`);
    if (!panel) fail(`${name}: keyboard`, "Enter on a focused row did not open its panel");
    if (focus === "the body") fail(`${name}: keyboard`, "Enter on a row dropped focus on the body");
  } else {
    console.log(`${name}: no row opens (this build has no descriptions or AI summaries)`);
  }

  // On a phone the record covers the list: what is behind it must be out of reach, and
  // Escape must give the list back with focus on the row that opened it.
  const phone = await page.isVisible("#filters-toggle");
  if (opens) {
    await axe(page, `${name}: record open`);
    const behind = await page.$eval("#list", (l) => l.inert);
    if (behind !== phone) fail(`${name}: record`, `the list behind an open record is ${behind ? "" : "not "}inert`);
    await page.keyboard.press("Escape");
    const back = await page.evaluate(() => ({ shut: document.getElementById("detail").hidden,
      row: !!document.activeElement.dataset.row, inert: document.getElementById("list").inert }));
    console.log(`${name}: Escape: record ${back.shut ? "shut" : "NOT shut"}, focus ${back.row ? "on its row" : "lost"}`);
    if (!back.shut || !back.row || back.inert) fail(`${name}: record`, `Escape left ${JSON.stringify(back)}`);
  }
  // The explainer carries the disclaimers, so its button has to reach it at every size.
  await page.click("#about-open");
  if (!(await page.isVisible("#about h2"))) fail(`${name}: about`, "How this page works did not show the explainer");
  await axe(page, `${name}: about open`);
  await page.keyboard.press("Escape");

  // The agency list has to open on the screen. Until Nov 2026 a phone showed it 135px
  // off the left edge: it is wider than the box and was hung off the box's right side.
  // On a phone the filters sit behind one button since Dec 2026; open it the way a reader would.
  if (phone) {
    await page.click("#filters-toggle");
    if (!(await page.isVisible("#entity-q"))) fail(`${name}: filters`, "the Filters button did not show the filters");
  }
  await page.focus("#entity-q");
  const list = await page.$eval("#entity-list", (l) => {
    const r = l.getBoundingClientRect();
    return { hidden: l.hidden, left: Math.round(r.left), right: Math.round(r.right),
             wide: document.documentElement.clientWidth, sideways: l.scrollWidth - l.clientWidth };
  });
  console.log(`${name}: agency list spans ${list.left} to ${list.right} px of ${list.wide}`);
  if (list.hidden) fail(`${name}: agency list`, "focusing the Agency box did not open the list");
  else if (list.left < 0 || list.right > list.wide || list.sideways > 0) {
    fail(`${name}: agency list`, `it spans ${list.left} to ${list.right} px of a ${list.wide} px screen` +
      (list.sideways > 0 ? `, and scrolls ${list.sideways} px sideways` : ""));
  }
  await page.keyboard.press("Escape");

  await axe(page, `${name}: filters`);
  for (const e of errors) fail(`${name}: page error`, e);
  for (const u of new Set(external)) fail(`${name}: request off this server`, u);
  await context.close();
}

(async () => {
  if (!fs.existsSync(path.join(ROOT, "index.html")) || !fs.existsSync(path.join(ROOT, "manifest.json"))) {
    fail("nothing to check", `${ROOT} has no index.html and manifest.json`);
    process.exit(1);
  }
  const server = await serve();
  const base = `http://127.0.0.1:${server.address().port}/`;
  const browser = await chromium.launch();
  try {
    if (await checkSelftest(browser, base)) {
      for (const name of Object.keys(VIEWPORTS)) await checkPage(browser, base, name);
      for (const name of Object.keys(VIEWPORTS)) await checkTotals(browser, base, name);
      await checkSizes(browser, base);
    }
  } catch (e) {
    fail("the check itself failed", e && e.stack || e);
  } finally {
    await browser.close();
    server.close();
  }
  console.log(failures ? `${failures} problem(s)` : "page check: all clear");
  process.exit(failures ? 1 : 0);
})();
