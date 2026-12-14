"use strict";
// Merchant view. Shows customer-facing status only. Internal states, gates and complaint text are never sent here.
const mui = { cursor: null, cases: [], simulator: false };

function saveKey() {
  const k = document.getElementById("key").value;
  if (!k.trim()) return toast("Enter your key first", true);
  setKey(k);
  document.getElementById("key").value = "";
  boot();
}
function signOut() { clearKey(); location.reload(); }

function newIdemKey() {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return "m-" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

async function boot() {
  if (!getKey()) return;
  const health = await guard(() => api("/api/health"));
  if (!health) return;
  mui.simulator = !!health.simulator;
  document.getElementById("app").innerHTML = `
    <section class="card">
      <div class="row" style="justify-content:space-between"><h2>Your payments</h2>
        <div class="row"><button data-act="loadCases" data-args="[true]">Refresh</button></div></div>
      <table><thead><tr><th>Payment</th><th>Amount</th><th>Status</th><th>Updated</th></tr></thead>
        <tbody id="rows"></tbody></table>
      <div class="row" style="margin-top:8px"><button id="more" data-act="loadCases" data-args="[false]" style="display:none">Load more</button></div>
    </section>
    <section class="card" id="detail-card" style="display:none"><h2>Payment</h2><div id="detail"></div></section>
    ${mui.simulator ? `
    <section class="card" style="grid-column:1/-1">
      <h2>Create a test payment <span class="chip">simulator only</span></h2>
      <div class="row">
        <input type="text" id="p-vpa" placeholder="Customer VPA" value="customer@upi">
        <input type="number" id="p-amt" placeholder="Amount in paise" value="4000" min="1">
        <select id="p-kind"><option value="MERCHANT">Merchant payment</option><option value="P2P">P2P</option></select>
        <select id="p-out"><option value="success">Succeeds</option><option value="debited_not_credited">Debited, not credited</option><option value="pending">Stays pending</option></select>
        <button class="primary" data-act="createPayment" data-args="[]">Create</button>
      </div>
    </section>` : ""}`;
  loadCases(true);
}

async function loadCases(reset) {
  if (reset) { mui.cases = []; mui.cursor = null; }
  const q = "/api/cases?limit=25" + (mui.cursor && !reset ? "&cursor=" + encodeURIComponent(mui.cursor) : "");
  const page = await guard(() => api(q));
  if (!page) return;
  mui.cases = reset ? page.cases : mui.cases.concat(page.cases);
  mui.cursor = page.next_cursor;
  document.getElementById("rows").innerHTML = mui.cases.map((c) => `
    <tr>
      <td><a class="link" data-act="openCase" data-args="${esc(JSON.stringify([c.case_id]))}">${esc(c.case_id)}</a></td>
      <td>${rupees(c.amount_paise)}</td>
      <td>${esc(c.customer_status)}</td>
      <td class="muted">${esc(when(c.updated_at))}</td>
    </tr>`).join("") || `<tr><td colspan="4" class="muted">No payments yet.</td></tr>`;
  document.getElementById("more").style.display = mui.cursor ? "" : "none";
}

async function openCase(id) {
  const c = await guard(() => api(`/api/cases/${encodeURIComponent(id)}`));
  if (!c) return;
  document.getElementById("detail-card").style.display = "";
  document.getElementById("detail").innerHTML = `
    <div class="banner">${esc(c.customer.message)}</div>
    <dl class="kv">
      <dt>Amount</dt><dd>${rupees(c.amount_paise)} · ${esc(c.kind)}</dd>
      <dt>Paid</dt><dd>${esc(when(c.paid_at))}</dd>
      <dt>Status</dt><dd>${esc(c.customer.label)}</dd>
      <dt>Refund deadline</dt><dd>${esc(when(c.deadline_at))}</dd>
    </dl>
    <h2 style="margin-top:12px">Updates</h2>
    <table><tbody>${(c.updates || []).map((u) => `<tr><td class="muted">${esc(when(u.at))}</td><td>${esc(u.message)}</td></tr>`).join("")}</tbody></table>`;
}

async function createPayment() {
  const body = {
    idem_key: newIdemKey(),
    payer_vpa: document.getElementById("p-vpa").value,
    merchant_id: "ignored-by-server",
    amount_paise: parseInt(document.getElementById("p-amt").value, 10),
    kind: document.getElementById("p-kind").value,
    sim_outcome: document.getElementById("p-out").value,
    sim_reversal_mode: "ok",
  };
  const r = await guard(() => api("/api/payments", "POST", body), "Payment created");
  if (r) loadCases(true);
}

boot();
