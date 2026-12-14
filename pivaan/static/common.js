// Shared helpers for the operations and merchant consoles.
// Every value from the server is escaped before it reaches the DOM.
(function () {
  "use strict";
  const KEY_STORE = "pivaan.key";

  window.esc = function (value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  };
  window.rupees = function (paise) {
    return "Rs " + (Number(paise || 0) / 100).toLocaleString("en-IN", { minimumFractionDigits: 2 });
  };
  window.when = function (iso) {
    return iso ? new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "";
  };
  window.countdown = function (seconds) {
    if (seconds == null) return "";
    if (seconds < 0) return `overdue by ${Math.floor(-seconds / 3600)}h`;
    if (seconds > 86400) return `${Math.floor(seconds / 86400)}d ${Math.floor((seconds % 86400) / 3600)}h left`;
    return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m left`;
  };
  window.getKey = () => sessionStorage.getItem(KEY_STORE) || "";
  window.setKey = (k) => sessionStorage.setItem(KEY_STORE, k.trim());
  window.clearKey = () => sessionStorage.removeItem(KEY_STORE);

  window.toast = function (message, isError) {
    const t = document.getElementById("toast");
    if (!t) return;
    t.textContent = message;
    t.style.borderColor = isError ? "var(--bad)" : "var(--line)";
    t.style.display = "block";
    clearTimeout(window.__toastTimer);
    window.__toastTimer = setTimeout(() => { t.style.display = "none"; }, 4000);
  };

  // One place for the key header, JSON handling, and errors.
  window.api = async function (path, method, body, options) {
    const headers = { "Accept": "application/json" };
    const key = getKey();
    if (key) headers["X-API-Key"] = key;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const res = await fetch(path, {
      method: method || "GET", headers, credentials: "same-origin",
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      const message = (data && (data.error || data.detail)) || res.statusText || "request failed";
      const err = new Error(typeof message === "string" ? message : JSON.stringify(message));
      err.status = res.status;
      throw err;
    }
    return options && options.text ? res.text() : res.json();
  };

  // Delegated actions: elements carry data-act="functionName" and data-args="[...]".
  // Inline handlers are not used, because the content security policy forbids them.
  document.addEventListener("click", function (event) {
    const el = event.target.closest && event.target.closest("[data-act]");
    if (!el) return;
    const fn = window[el.dataset.act];
    if (typeof fn !== "function") return;
    let args = [];
    try { args = JSON.parse(el.dataset.args || "[]"); } catch (_e) { args = []; }
    fn.apply(null, args);
  });

  window.guard = async function (fn, successMessage) {
    try {
      const result = await fn();
      if (successMessage) toast(successMessage);
      return result;
    } catch (e) {
      const hint = e.status === 401 ? " (check your key)"
        : e.status === 403 ? " (this needs a different role)"
        : e.status === 429 ? " (rate limited; wait a minute)" : "";
      toast(e.message + hint, true);
      return undefined;
    }
  };
})();
