// Events page: the raw status log (newest first), filters, CSV download.
"use strict";

const tbody = document.getElementById("events");
const fDevice = document.getElementById("f-device");
const fState = document.getElementById("f-state");
const csv = document.getElementById("csv-link");
const count = document.getElementById("ev-count");
const LIMIT = 500;

// Filters can come from the URL, e.g. /events?device_id=dev01&state=rejected
const initial = new URLSearchParams(window.location.search);

function filterParams() {
  const p = new URLSearchParams();
  if (fDevice.value) p.set("device_id", fDevice.value);
  if (fState.value) p.set("state", fState.value);
  return p;
}

function onFilterChange() {
  const p = filterParams();
  history.replaceState(null, "", p.toString() ? `?${p}` : window.location.pathname);
  csv.href = `/api/events.csv${p.toString() ? `?${p}` : ""}`;
  refresh();
}
fDevice.addEventListener("change", onFilterChange);
fState.addEventListener("change", onFilterChange);

async function refreshDevices() {
  const devices = await getJSON("/api/devices");
  const want = fDevice.value || initial.get("device_id") || "";
  const ids = devices.map((d) => d.id);
  if (want && !ids.includes(want)) ids.push(want);
  fDevice.replaceChildren(el("option", { value: "", text: "all" }),
    ...ids.map((id) => el("option", { value: id, text: id })));
  fDevice.value = want;
}

function eventRow(e) {
  return el("tr", {}, [
    el("td", { class: "nowrap", text: clock(e.ts, true), title: dateTime(e.ts) }),
    el("td", {}, [el("a", { href: deviceUrl(e.device_id), text: e.device_id })]),
    el("td", {}, [e.update_id ? el("code", { title: e.update_id, text: e.update_id.slice(0, 8) }) : null]),
    el("td", {}, [badge(e.state)]),
    el("td", { text: e.reason || "" }),
    el("td", { class: "small", text: metricsText(e.metrics) }),
  ]);
}

async function refresh() {
  const p = filterParams();
  p.set("limit", LIMIT);
  const events = await getJSON(`/api/events?${p}`);
  tbody.replaceChildren(...(events.length ? events.map(eventRow)
    : [el("tr", { class: "empty" }, [el("td", { colspan: 6, text: "No events match." })])]));
  count.textContent = events.length >= LIMIT ? `newest ${LIMIT} shown (CSV has all)` : `${events.length} events`;
}

(async () => {
  if (initial.get("state")) fState.value = initial.get("state");
  await refreshDevices().catch(() => {});
  onFilterChange();
  poll(refresh);
  setInterval(() => refreshDevices().catch(() => {}), 10000);
})();
