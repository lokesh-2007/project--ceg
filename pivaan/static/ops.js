"use strict";
// Operations console. Each panel maps to a procedure in docs/RUNBOOK.md.
const ui = { cursor: null, cases: [], selected: null };

function saveKey() {
  const k = document.getElementById("key").value;
  if (!k.trim()) return toast("Enter a key first", true);
  setKey(k);
  document.getElementById("key").value = "";
  boot();
}
function signOut() { clearKey(); location.reload(); }

async function boot() {
  if (!getKey()) return;
  const ok = await guard(() => api("/api/controls"));
  if (ok === undefined) return;
  const app = document.getElementById("app");
  app.innerHTML = `
    <div style="grid-column:1/-1" id="banner"></div>
    <section class="card" style="grid-column:1/-1">
      <div class="row" style="justify-content:space-between">
        <h2>Cases</h2>
        <div class="row">
          <button data-act="sweep" data-args="[]">Run sweep</button>
          <button data-act="verifyAudit" data-args="[]">Verify audit</button>
          <button data-act="loadCases" data-args="[true]">Refresh</button>
        </div>
      </div>
      <table>
        <thead><tr><th>Case</th><th>Merchant</th><th>Amount</th><th>State</th><th>Deadline</th></tr></thead>
        <tbody id="case-rows"></tbody>
      </table>
      <div class="row" style="margin-top:8px"><button id="more" data-act="loadCases" data-args="[false]" style="display:none">Load more</button></div>
    </section>
    <section class="card" id="detail-card" style="display:none"><h2>Case</h2><div id="detail"></div></section>
    <section class="card" id="controls-card"><h2>Automation</h2><div id="controls"></div></section>
    <section class="card" style="grid-column:1/-1"><h2>Unconfirmed payments (intents)</h2><div id="intents"></div></section>
    <section class="card"><h2>Compensation owed</h2><div id="comp"></div></section>
    <section class="card"><h2>Reconciliation findings</h2><div id="findings"></div></section>
    <section class="card" style="grid-column:1/-1"><h2>Metrics</h2><pre class="body" id="metrics">Loading…</pre></section>`;
  await loadCases(true);
  await loadPanels();
}

async function loadCases(reset) {
  if (reset) { ui.cases = []; ui.cursor = null; }
  const q = "/api/cases?limit=25" + (ui.cursor && !reset ? "&cursor=" + encodeURIComponent(ui.cursor) : "");
  const page = await guard(() => api(q));
  if (!page) return;
  ui.cases = reset ? page.cases : ui.cases.concat(page.cases);
  ui.cursor = page.next_cursor;
  const rows = ui.cases.map((c) => `
    <tr>
      <td><a class="link" data-act="openCase" data-args="${esc(JSON.stringify([c.id]))}">${esc(c.id)}</a></td>
      <td>${esc(c.merchant_id)}<div class="muted">${esc(c.kind)}</div></td>
      <td>${rupees(c.amount_paise)}</td>
      <td><span class="chip ${stateClass(c.state)}">${esc(c.state)}</span></td>
      <td>${esc(countdown(c.seconds_to_deadline))}</td>
    </tr>`).join("");
  document.getElementById("case-rows").innerHTML = rows || `<tr><td colspan="5" class="muted">No cases yet.</td></tr>`;
  document.getElementById("more").style.display = ui.cursor ? "" : "none";
}

function stateClass(s) {
  if (["SETTLED", "CLOSED", "REVERSED"].includes(s)) return "st-ok";
  if (["OVERDUE", "ESCALATED"].includes(s)) return "st-bad";
  return "st-warn";
}

async function openCase(id) {
  ui.selected = id;
  const c = await guard(() => api(`/api/cases/${encodeURIComponent(id)}`));
  if (!c) return;
  document.getElementById("detail-card").style.display = "";
  const gates = (d) => (d.gates || []).map((g) => `
    <div class="gate"><span>${esc(g.name)}</span>
      <span class="${g.passed ? "st-ok" : g.needs_approval ? "st-warn" : "st-bad"}">${g.passed ? "pass" : g.needs_approval ? "needs approval" : "fail"}</span></div>
    <div class="muted">${esc(g.detail)}</div>`).join("");
  const timeline = (c.events || []).map((e) => `
    <tr><td class="muted">${esc(when(e.at))}</td>
    <td>${esc(e.from_state || "start")} → <b>${esc(e.to_state)}</b><div class="muted">${esc(e.reason)}</div></td></tr>`).join("");
  const decisions = (c.decisions || []).map((d) => `
    <div style="margin-bottom:10px"><b>${esc(d.action)}</b> <span class="v-${esc(d.verdict)}">${esc(d.verdict)}</span>
      <span class="muted">confidence ${Number(d.confidence).toFixed(2)} · policy ${esc(d.policy_version)}</span>${gates(d)}</div>`).join("")
    || `<span class="muted">No decisions yet.</span>`;
  const actions = (c.actions || []).map((a) => `<div class="muted">${esc(a.type)}: ${esc(a.status)} (attempts ${Number(a.attempts)})${a.last_error ? " — " + esc(a.last_error) : ""}</div>`).join("")
    || `<span class="muted">No actions.</span>`;
  const complaint = c.complaint
    ? `<h2 style="margin-top:14px">Complaint draft ${c.complaint.withdrawn_at ? '<span class="chip">withdrawn</span>' : ""}</h2><pre class="body">${esc(c.complaint.body)}</pre>`
    : "";
  document.getElementById("detail").innerHTML = `
    <div class="banner">${esc(c.customer.message)}</div>
    <dl class="kv">
      <dt>State</dt><dd>${esc(c.state)}</dd>
      <dt>Amount</dt><dd>${rupees(c.amount_paise)} · ${esc(c.kind)} · ${esc(c.merchant_id)}</dd>
      <dt>Partner ref</dt><dd>${esc(c.psp_ref)}</dd>
      <dt>Paid</dt><dd>${esc(when(c.paid_at))}</dd>
      <dt>Deadline</dt><dd>${esc(when(c.deadline_at))} (${esc(countdown(c.seconds_to_deadline))})</dd>
      <dt>Compensation</dt><dd>${rupees(c.compensation_paise)}</dd>
      <dt>Approved</dt><dd>${c.approved ? "yes" : "no"}</dd>
    </dl>
    <div class="row" style="margin:12px 0">
      <button data-act="tickCase" data-args="${esc(JSON.stringify([c.case_id]))}">Re-evaluate</button>
      <button class="primary" data-act="approveCase" data-args="${esc(JSON.stringify([c.case_id]))}">Approve flagged action</button>
    </div>
    <h2>Timeline</h2><table><tbody>${timeline}</tbody></table>
    <h2 style="margin-top:12px">Decisions</h2>${decisions}
    <h2 style="margin-top:12px">Actions</h2>${actions}
    ${complaint}`;
}

async function tickCase(id) {
  await guard(() => api(`/api/cases/${encodeURIComponent(id)}/tick`, "POST"), "Re-evaluated");
  await loadCases(true); openCase(id);
}
async function approveCase(id) {
  const approver = prompt("Your name (recorded in the audit log):");
  if (!approver) return;
  await guard(() => api(`/api/cases/${encodeURIComponent(id)}/approve`, "POST", { approver }), "Approved and re-evaluated");
  await loadCases(true); openCase(id);
}
async function sweep() {
  const r = await guard(() => api("/api/sweep", "POST"));
  if (r) toast(`Swept ${r.ticked} cases`);
  await loadCases(true);
}
async function verifyAudit() {
  const r = await guard(() => api("/api/audit/verify"));
  if (r) toast(r.ok ? `Audit chain intact (${r.checked} records)` : `Audit broken at record ${r.broken_at_seq}`, !r.ok);
}

async function loadPanels() {
  const c = await guard(() => api("/api/controls"));
  if (c) {
    const paused = c.automation_paused;
    document.getElementById("banner").innerHTML = paused
      ? `<div class="banner warn"><b>Automation is paused.</b> Automatic reversals and escalations wait for approval.</div>` : "";
    document.getElementById("controls").innerHTML = `
      <p>Automation: <span class="chip ${paused ? "st-warn" : "st-ok"}">${paused ? "paused" : "active"}</span></p>
      <div class="row">
        ${paused ? "" : `<button class="danger" data-act="pauseAutomation" data-args="[]">Pause automation</button>`}
        ${paused ? `<button data-act="requestResume" data-args="[]">Request resume</button><button class="primary" data-act="confirmResume" data-args="[]">Confirm resume</button>` : ""}
      </div>
      <p class="muted">Resuming needs two different operators. Requests expire after one hour.</p>`;
  }
  const intents = await guard(() => api("/api/intents/stale"));
  document.getElementById("intents").innerHTML = intents && intents.stale.length
    ? `<table><thead><tr><th>Payment</th><th>Merchant</th><th>Amount</th><th>Created</th><th>Resolve</th></tr></thead><tbody>
       ${intents.stale.map((i) => `<tr><td>${esc(i.payment_id)}</td><td>${esc(i.merchant_id)}</td><td>${rupees(i.amount_paise)}</td><td>${esc(when(i.created_at))}</td>
       <td><textarea id="note-${esc(i.payment_id)}" placeholder="Evidence: partner statement line showing no record"></textarea>
       <button class="danger" data-act="voidIntent" data-args="${esc(JSON.stringify([i.payment_id]))}">Void with evidence</button></td></tr>`).join("")}</tbody></table>`
    : `<span class="muted">No unconfirmed payments.</span>`;

  const comp = await guard(() => api("/api/compensation?status=OWED"));
  document.getElementById("comp").innerHTML = comp && comp.entries.length
    ? comp.entries.map((e) => `<div style="margin-bottom:8px">${rupees(e.amount_paise)} · case ${esc(e.case_id)}
        <div class="row"><input type="text" id="ref-${esc(e.id)}" placeholder="Bank transfer reference">
        <button data-act="creditComp" data-args="${esc(JSON.stringify([e.id]))}">Mark credited</button></div></div>`).join("")
    : `<span class="muted">Nothing owed.</span>`;

  const findings = await guard(() => api("/api/reconciliation/findings"));
  document.getElementById("findings").innerHTML = findings && findings.findings.length
    ? findings.findings.map((f) => `<div style="margin-bottom:10px"><span class="chip">${esc(f.category)}</span>
        <div class="muted">${esc(f.psp_ref)} — ${esc(f.detail)}</div>
        <div class="row"><input type="text" id="fnote-${esc(f.id)}" placeholder="What was found and done (10+ characters)" style="flex:1">
        <button data-act="resolveFinding" data-args="${esc(JSON.stringify([f.id]))}">Resolve</button></div></div>`).join("")
    : `<span class="muted">No open findings.</span>`;

  const metrics = await guard(() => api("/api/metrics", "GET", undefined, { text: true }));
  document.getElementById("metrics").textContent = metrics || "Metrics need an ops key.";
}

async function pauseAutomation() { await guard(() => api("/api/controls/automation", "POST", { paused: true }), "Automation paused"); boot(); }
async function requestResume() { await guard(() => api("/api/controls/resume/request", "POST"), "Resume requested. A second operator must confirm."); loadPanels(); }
async function confirmResume() { await guard(() => api("/api/controls/resume/confirm", "POST"), "Automation resumed"); boot(); }
async function voidIntent(pid) {
  const note = document.getElementById("note-" + pid)?.value || "";
  await guard(() => api(`/api/intents/${encodeURIComponent(pid)}/void`, "POST", { note }), "Intent voided and case closed");
  loadPanels(); loadCases(true);
}
async function creditComp(id) {
  const reference = document.getElementById("ref-" + id)?.value || "";
  await guard(() => api(`/api/compensation/${encodeURIComponent(id)}/credit`, "POST", { reference }), "Compensation marked credited");
  loadPanels();
}
async function resolveFinding(id) {
  const note = document.getElementById("fnote-" + id)?.value || "";
  await guard(() => api(`/api/reconciliation/findings/${encodeURIComponent(id)}/resolve`, "POST", { note }), "Finding resolved");
  loadPanels();
}

boot();
