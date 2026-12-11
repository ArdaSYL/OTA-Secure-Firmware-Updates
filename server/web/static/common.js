// Shared helpers for every dashboard page.
// SECURITY: device data may be hostile. We never use innerHTML with data:
// el() only sets textContent and known attributes.
"use strict";

const POLL_MS = 2000;

// State -> badge colour. Unknown states fall back to grey, so data never picks a CSS class.
const BADGE = {
  online: "green", updated: "green",
  downloading: "blue", verifying: "blue", installing: "blue", rebooting: "blue",
  rejected: "red", failed: "red",
  rolled_back: "orange",
  offline: "grey",
};
const FINAL_STATES = ["updated", "rejected", "rolled_back", "failed"];

// el("td", {text: "hi", class: "x", href: "/a"}, [children]) -> element
function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined) continue;
    if (k === "text") node.textContent = String(v);
    else if (k === "class") node.className = v;
    else if (k === "dataset") Object.assign(node.dataset, v);
    else node.setAttribute(k, String(v));
  }
  for (const c of children) if (c) node.appendChild(c);
  return node;
}

function badge(state) {
  return el("span", { class: "badge " + (BADGE[state] || "grey"), text: state || "" });
}

function dot(on) {
  return el("span", { class: "dot " + (on ? "green" : "grey") });
}

function deviceUrl(id) {
  return "/devices/" + encodeURIComponent(id);
}

async function getJSON(url) {
  const r = await fetch(url, { cache: "no-store" });
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
  return r.json();
}

// POST and return {ok, status, data}; data.detail holds FastAPI's error message.
async function send(url, options) {
  const r = await fetch(url, options);
  let data = null;
  try { data = await r.json(); } catch (_) { /* not JSON */ }
  return { ok: r.ok, status: r.status, data };
}

function errorText(res) {
  const d = res.data && res.data.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => x.msg).join("; ");  // 422 validation errors
  return `HTTP ${res.status}`;
}

function showMsg(node, text, kind) {
  node.textContent = text;
  node.className = "msg " + (kind || "");
}

// ---------------------------------------------------------------- time / size formatting

function relTime(ts) {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 5) return "just now";
  if (s < 60) return `${Math.floor(s)} s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

function clock(ts, ms = false) {
  const d = new Date(ts * 1000);
  const t = d.toLocaleTimeString([], { hour12: false });
  return ms ? `${t}.${String(d.getMilliseconds()).padStart(3, "0")}` : t;
}

function dateTime(ts) {
  return new Date(ts * 1000).toLocaleString([], { hour12: false });
}

function bytes(n) {
  if (n === null || n === undefined) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KiB`;
  return `${(n / 1024 / 1024).toFixed(2)} MiB`;
}

function temp(t) {
  return t === null || t === undefined ? "" : `${Number(t).toFixed(1)} °C`;
}

function metricsText(m) {
  if (!m) return "";
  return `verify ${m.verify_ms} ms · download ${m.download_ms} ms · total ${m.total_ms} ms · ${bytes(m.bytes)}`;
}

// ---------------------------------------------------------------- polling

// Run fn now and every POLL_MS; never two at once; errors only mark the health light.
function poll(fn) {
  let running = false;
  const tick = async () => {
    if (running) return;
    running = true;
    try { await fn(); } catch (e) { console.warn("poll failed:", e); }
    finally { running = false; }
  };
  tick();
  return setInterval(tick, POLL_MS);
}

// Top bar: server reachable? broker connected?
poll(async () => {
  const dotNode = document.getElementById("health-dot");
  const text = document.getElementById("health-text");
  try {
    const h = await getJSON("/api/health");
    const ok = h.mqtt_connected !== false;
    dotNode.className = "dot " + (ok ? "green" : "red");
    text.textContent = (ok ? "broker connected" : "broker DOWN") +
      ` · ${h.online}/${h.devices} online`;
  } catch (e) {
    dotNode.className = "dot red";
    text.textContent = "server unreachable";
  }
});
