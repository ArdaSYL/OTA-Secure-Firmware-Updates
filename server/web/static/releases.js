// Releases page: list + upload form (POST /api/releases). Shows the API's 409 message.
"use strict";

const tbody = document.getElementById("releases");
const form = document.getElementById("upload-form");
const msg = document.getElementById("upload-msg");
const versionInput = document.getElementById("up-version");
let userTypedVersion = false;
versionInput.addEventListener("input", () => { userTypedVersion = true; });

function releaseRow(r) {
  return el("tr", {}, [
    el("td", {}, [el("strong", { text: `v${r.version}` })]),
    el("td", { text: bytes(r.size) }),
    el("td", {}, [el("code", { title: r.sha256, text: r.sha256.slice(0, 12) + "…" })]),
    el("td", { text: dateTime(r.created_at), title: relTime(r.created_at) }),
    el("td", { text: r.note || "" }),
  ]);
}

async function refresh() {
  const releases = await getJSON("/api/releases");
  const rows = releases.slice().reverse().map(releaseRow);  // newest first
  tbody.replaceChildren(...(rows.length ? rows
    : [el("tr", { class: "empty" }, [el("td", { colspan: 5, text: "No releases yet." })])]));
  if (!userTypedVersion) {  // suggest the next version number
    const latest = releases.length ? releases[releases.length - 1].version : 0;
    versionInput.value = latest + 1;
  }
}

form.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  showMsg(msg, "Uploading…", "");
  const res = await send("/api/releases", { method: "POST", body: new FormData(form) });
  if (!res.ok) {
    // 409: version not increasing / already exists; 422: empty file or bad version
    return showMsg(msg, `Upload refused: ${errorText(res)}`, "error");
  }
  showMsg(msg, `Release v${res.data.version} stored (${bytes(res.data.size)}, sha256 ${res.data.sha256.slice(0, 12)}…).`, "ok");
  form.reset();
  userTypedVersion = false;
  refresh();
});

poll(refresh);
