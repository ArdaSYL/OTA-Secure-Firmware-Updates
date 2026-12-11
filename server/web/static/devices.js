// Devices page: table of every device, refreshed every 2 s. Click a row -> device page.
"use strict";

const tbody = document.getElementById("devices");

// One delegated click handler (no inline handlers built from data).
tbody.addEventListener("click", (ev) => {
  const row = ev.target.closest("tr[data-href]");
  if (row && !ev.target.closest("a")) window.location.href = row.dataset.href;
});

function deviceRow(d) {
  return el("tr", { dataset: { href: deviceUrl(d.id) } }, [
    el("td", {}, [el("a", { href: deviceUrl(d.id), text: d.id })]),
    el("td", {}, [dot(d.online)]),
    el("td", { text: d.fw_version === null ? "v?" : `v${d.fw_version}` }),
    el("td", {}, [badge(d.state)]),
    el("td", { text: d.reason || "" }),
    el("td", { text: temp(d.last_temp_c) }),
    el("td", { class: "muted", text: relTime(d.last_seen), title: d.last_seen ? dateTime(d.last_seen) : "" }),
  ]);
}

poll(async () => {
  const devices = await getJSON("/api/devices");
  const rows = devices.length
    ? devices.map(deviceRow)
    : [el("tr", { class: "empty" }, [el("td", { colspan: 7, text: "No devices yet." })])];
  tbody.replaceChildren(...rows);
});
