// Device page: live state, temperature chart, update timeline and a push form.
"use strict";

const page = document.getElementById("device-page");
const deviceId = page.dataset.deviceId;  // from an escaped data- attribute, not an inline script
const api = (path) => `/api/devices/${encodeURIComponent(deviceId)}${path}`;
const NO_REPLY_S = 60;  // a push with no status after this long is shown as "no reply"
let highlight = null;  // update_id to highlight after a push
let scrolled = false;

// ---------------------------------------------------------------- header

async function refreshHeader() {
  const r = await fetch(api(""), { cache: "no-store" });
  if (r.status === 404) return;  // never seen: keep the server-rendered "never seen"
  if (!r.ok) throw new Error(r.statusText);
  const d = await r.json();
  const state = document.getElementById("d-state");
  state.className = "badge " + (BADGE[d.state] || "grey");
  state.textContent = d.state || "";
  document.getElementById("d-reason").textContent = d.reason || "";
  document.getElementById("d-dot").className = "dot " + (d.online ? "green" : "grey");
  document.getElementById("d-online").textContent = d.online ? "online" : "offline";
  document.getElementById("d-version").textContent = d.fw_version === null ? "v?" : `v${d.fw_version}`;
  document.getElementById("d-temp").textContent = temp(d.last_temp_c) || "–";
  document.getElementById("d-seen").textContent = relTime(d.last_seen);
}

// ---------------------------------------------------------------- chart

const chart = new Chart(document.getElementById("temp-chart"), {
  type: "line",
  data: { labels: [], datasets: [{ label: "temp_c", data: [], borderColor: "#2563eb",
    backgroundColor: "rgba(37,99,235,0.08)", fill: true, pointRadius: 0, borderWidth: 3, tension: 0.25 }] },
  options: {
    animation: false, responsive: true, maintainAspectRatio: false,
    plugins: { legend: { display: false } },
    scales: {
      x: { ticks: { maxTicksLimit: 6, font: { size: 14 } } },
      y: { title: { display: true, text: "°C", font: { size: 16 } }, ticks: { font: { size: 14 } } },
    },
  },
});

async function refreshChart() {
  const rows = (await getJSON(api("/telemetry?limit=200"))).reverse();  // API is newest first
  chart.data.labels = rows.map((r) => clock(r.ts));
  chart.data.datasets[0].data = rows.map((r) => r.temp_c);
  chart.update("none");
  document.getElementById("chart-empty").hidden = rows.length > 0;
}

// ---------------------------------------------------------------- timeline

// Group this device's events by update_id; add the version from the pushes table.
function buildGroups(events, pushes) {
  const groups = new Map();
  for (const p of pushes) {
    groups.set(p.update_id, { id: p.update_id, version: p.version, pushedAt: p.ts, steps: [] });
  }
  for (const e of events.slice().reverse()) {  // oldest first
    if (!e.update_id) continue;  // online/offline are not part of an update
    if (!groups.has(e.update_id)) groups.set(e.update_id, { id: e.update_id, version: null, pushedAt: null, steps: [] });
    groups.get(e.update_id).steps.push(e);
  }
  const start = (g) => g.pushedAt || (g.steps[0] && g.steps[0].ts) || 0;
  return [...groups.values()].sort((a, b) => start(b) - start(a));
}

function groupCard(g) {
  const final = [...g.steps].reverse().find((s) => FINAL_STATES.includes(s.state));
  // A manifest is not retained: if the device was offline it never sees it.
  const noReply = !g.steps.length && g.pushedAt && Date.now() / 1000 - g.pushedAt > NO_REPLY_S;
  const result = final ? badge(final.state)
    : el("span", { class: "badge " + (noReply ? "grey" : "blue"),
                   text: noReply ? "no reply" : (g.steps.length ? "in progress" : "sent") });
  const t0 = g.pushedAt || (g.steps[0] && g.steps[0].ts);

  const steps = g.steps.map((s) =>
    el("li", {}, [
      badge(s.state),
      el("span", { class: "time", text: clock(s.ts, true) }),
      t0 ? el("span", { class: "muted small", text: `+${Math.round((s.ts - t0) * 1000)} ms` }) : null,
      s.reason ? el("span", { class: "reason", text: s.reason }) : null,
    ]));
  if (!g.steps.length) {
    steps.push(el("li", { class: "muted", text: noReply
      ? "the device never answered (it was offline or not subscribed; manifests are not retained)"
      : "waiting for the device…" }));
  }

  const metrics = final && final.metrics ? el("p", { class: "metrics", text: metricsText(final.metrics) }) : null;
  const cls = "update" + (g.id === highlight ? " highlight" : "") +
    (final ? " final-" + (BADGE[final.state] || "grey") : "");
  return el("article", { class: cls, dataset: { updateId: g.id } }, [
    el("header", {}, [
      el("strong", { text: g.version === null ? "v?" : `v${g.version}` }),
      result,
      final && final.reason ? el("span", { class: "reason big", text: final.reason }) : null,
      el("span", { class: "muted small", title: g.id, text: `update ${g.id.slice(0, 8)}` }),
      g.pushedAt ? el("span", { class: "muted small", text: `pushed ${dateTime(g.pushedAt)}` }) : null,
    ]),
    el("ol", { class: "steps" }, steps),
    metrics,
  ]);
}

async function refreshTimeline() {
  const [events, pushes] = await Promise.all([
    getJSON(`/api/events?device_id=${encodeURIComponent(deviceId)}&limit=1000`),
    getJSON(`/api/pushes?device_id=${encodeURIComponent(deviceId)}`),
  ]);
  const groups = buildGroups(events, pushes);
  const box = document.getElementById("timeline");
  box.replaceChildren(...(groups.length ? groups.map(groupCard) : [el("p", { class: "muted", text: "No updates yet." })]));
  if (highlight && !scrolled) {
    const card = box.querySelector("article.highlight");
    if (card) { card.scrollIntoView({ behavior: "smooth", block: "center" }); scrolled = true; }
  }
}

// ---------------------------------------------------------------- push form

const select = document.getElementById("push-version");
const msg = document.getElementById("push-msg");

async function refreshReleases() {
  const releases = await getJSON("/api/releases");
  const keep = select.value;
  select.replaceChildren(...releases.slice().reverse().map((r) =>
    el("option", { value: r.version, text: `v${r.version}` + (r.note ? ` – ${r.note}` : "") })));
  if (keep && releases.some((r) => String(r.version) === keep)) select.value = keep;
  if (!releases.length) select.appendChild(el("option", { value: "", text: "no releases – upload one first" }));
}

document.getElementById("push-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (!select.value) return showMsg(msg, "Upload a release first (Releases page).", "error");
  const version = Number(select.value);
  showMsg(msg, `Pushing v${version}…`, "");
  const res = await send("/api/push", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ version, target: deviceId }),
  });
  if (!res.ok) return showMsg(msg, `Push failed: ${errorText(res)}`, "error");
  highlight = res.data.update_id;
  scrolled = false;
  showMsg(msg, `Pushed v${version} – update ${highlight.slice(0, 8)}. Watch the timeline below.`, "ok");
  refreshTimeline();
});

// ---------------------------------------------------------------- start

poll(refreshHeader);
poll(refreshChart);
poll(refreshTimeline);
refreshReleases();
setInterval(() => refreshReleases().catch(() => {}), 10000);
