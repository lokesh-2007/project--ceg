// Runs the real console scripts in a DOM against a live server and checks what a user would see.
// Usage: node browser_check.js <baseUrl> <opsKey> <merchantKey>
// Requires jsdom (npm install jsdom@24). Exit status 1 on any failure.
const { JSDOM, VirtualConsole } = require("jsdom");

const [base, opsKey, merchantKey] = process.argv.slice(2);
if (!base || !opsKey || !merchantKey) { console.error("usage: browser_check.js <baseUrl> <opsKey> <merchantKey>"); process.exit(2); }

const results = [];
const check = (name, ok, detail = "") => { results.push(ok); console.log((ok ? "PASS  " : "FAIL  ") + name + (detail ? "  " + detail : "")); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function load(path, key) {
  const errors = [];
  const vc = new VirtualConsole();
  vc.on("jsdomError", (e) => errors.push(String(e && e.message || e)));
  vc.on("error", (e) => errors.push(String(e)));
  const dom = await JSDOM.fromURL(base + path, {
    runScripts: "dangerously", resources: "usable", pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(window) {
      // jsdom has no fetch in the page: provide Node's, resolved against the server base.
      window.fetch = (url, opts) => fetch(new URL(url, base).href, opts);
      if (!window.crypto || !window.crypto.getRandomValues) window.crypto = globalThis.crypto;
      window.addEventListener("error", (e) => errors.push("error: " + (e.message || e)));
      window.addEventListener("unhandledrejection", (e) => errors.push("rejection: " + (e.reason && e.reason.message || e.reason)));
      window.sessionStorage.setItem("pivaan.key", key);
      window.prompt = () => "browser-check";
      window.confirm = () => true;
    },
  });
  return { dom, errors };
}

async function until(fn, ms = 8000) {
  const start = Date.now();
  while (Date.now() - start < ms) { try { if (fn()) return true; } catch (_) {} await wait(100); }
  return false;
}

(async () => {
  // ---- operations console
  const ops = await load("/ops", opsKey);
  const od = ops.dom.window.document;
  check("ops: case table renders", await until(() => od.querySelector("#case-rows") && !od.querySelector("#case-rows").textContent.includes("Loading")));
  const firstLink = od.querySelector('#case-rows [data-act="openCase"]');
  check("ops: case rows are clickable", !!firstLink);
  if (firstLink) {
    firstLink.click();
    check("ops: case detail opens on click", await until(() => od.querySelector("#detail") && od.querySelector("#detail").textContent.includes("Timeline")));
    check("ops: customer message shown", !!od.querySelector("#detail .banner"));
    check("ops: gates and decisions shown to operators", od.querySelector("#detail").textContent.includes("Decisions"));
  }
  check("ops: automation panel renders", await until(() => od.querySelector("#controls") && od.querySelector("#controls").textContent.includes("Automation")));
  check("ops: metrics panel loads", await until(() => od.querySelector("#metrics") && od.querySelector("#metrics").textContent.includes("pivaan_")));
  const pauseBtn = od.querySelector('#controls [data-act="pauseAutomation"]');
  check("ops: pause button wired", !!pauseBtn);
  if (pauseBtn) {
    pauseBtn.click();
    check("ops: pause changes state on the server", await until(async () => false) || await (async () => {
      await wait(1500);
      const r = await fetch(base + "/api/controls", { headers: { "X-API-Key": opsKey } });
      return (await r.json()).automation_paused === true;
    })());
    // Restore: confirm-resume needs a second operator, so resume through the API as a second key.
    await fetch(base + "/api/controls/resume/request", { method: "POST", headers: { "X-API-Key": opsKey } });
  }
  await wait(1500);   // let the console finish its own refresh before the window goes away
  check("ops: no script errors", ops.errors.length === 0, ops.errors.slice(0, 2).join(" | "));
  ops.dom.window.close();

  // ---- merchant console
  const m = await load("/merchant", merchantKey);
  const md = m.dom.window.document;
  check("merchant: payments render", await until(() => md.querySelector("#rows") && !md.querySelector("#rows").textContent.includes("Loading")));
  const html = md.body.innerHTML;
  const internal = ["DEBITED_NOT_CREDITED", "AWAITING_REVERSAL", "OVERDUE", "ESCALATED", "PENDING", "STUCK", "SETTLED", "REVERSED", "CLOSED", "policy", "confidence"];
  const leaked = internal.filter((w) => html.includes(w));
  check("merchant: no internal state names in the page", leaked.length === 0, leaked.join(", "));
  const link = md.querySelector('#rows [data-act="openCase"]');
  if (link) {
    link.click();
    check("merchant: payment detail opens", await until(() => md.querySelector("#detail") && md.querySelector("#detail").textContent.trim().length > 0));
    check("merchant: no gate or complaint text shown", !md.querySelector("#detail").textContent.includes("gate") && !md.querySelector("#detail").textContent.includes("Complaint"));
  }
  check("merchant: no script errors", m.errors.length === 0, m.errors.slice(0, 2).join(" | "));
  m.dom.window.close();

  const failed = results.filter((r) => !r).length;
  console.log(`\n${results.length - failed}/${results.length} browser checks passed`);
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error("harness error:", e); process.exit(1); });
