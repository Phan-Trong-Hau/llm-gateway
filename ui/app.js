"use strict";
// Everything from the server is inserted with textContent: policy bodies may contain markup.
const $ = id => document.getElementById(id);
const call = async (method, path, body) => {
  const r = await fetch(path, {method, headers: {"Authorization": "Bearer " + $("key").value,
    "Content-Type": "application/json"}, body: body ? JSON.stringify(body) : undefined});
  const j = await r.json().catch(() => ({}));
  $("msg").textContent = r.ok ? "" : `${r.status} ${(j.error || {}).code || ""}`;
  return r.ok ? j : null;
};
const cell = (tr, text) => { const td = tr.insertCell(); td.textContent = String(text); return td; };
$("load").onclick = async () => {
  const j = await call("GET", "/admin/v1/policies"); if (!j) return;
  const t = $("list"); t.replaceChildren();
  for (const p of j.policies) {
    const tr = t.insertRow();
    cell(tr, p.version); cell(tr, p.state); cell(tr, p.author); cell(tr, p.approver || "");
    const b = document.createElement("button"); b.textContent = "Duyệt";
    b.onclick = async () => { if (await call("POST", `/admin/v1/policies/${p.version}/approve`))
      $("load").onclick(); };
    tr.insertCell().append(b);
  }
};
const lines = o => JSON.stringify(o, null, 1).split("\n");
$("diff").onclick = async () => {
  const [a, b] = await Promise.all([$("a").value, $("b").value].map(
    v => call("GET", `/admin/v1/policies/${encodeURIComponent(v)}`)));
  if (!a || !b) return;
  const la = lines(a.body), lb = lines(b.body), out = $("out"); out.replaceChildren();
  for (const l of la) if (!lb.includes(l)) { const s = document.createElement("div");
    s.className = "del"; s.textContent = "- " + l; out.append(s); }
  for (const l of lb) if (!la.includes(l)) { const s = document.createElement("div");
    s.className = "add"; s.textContent = "+ " + l; out.append(s); }
};
$("rb").onclick = async () => {
  const j = await call("POST", "/admin/v1/policies/rollback", {reason: $("reason").value});
  if (j) $("msg").textContent = `active ${j.active} (${j.seconds}s)`;
};
