"use strict";
let S = null, tab = location.hash.slice(1) || localStorage.getItem("tab") || "items", lastV = null, seen = new Set(JSON.parse(localStorage.getItem("seen") || "[]"));
let locFilter = localStorage.getItem("locFilter") || "all", itemSort = localStorage.getItem("itemSort") || "new", itemView = localStorage.getItem("itemView") || "list", editRule = null;
const $ = (q, el = document) => el.querySelector(q);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ago = t => { if (!t) return "never"; const s = Date.now() / 1000 - t; if (s < 60) return "just now"; if (s < 3600) return Math.floor(s / 60) + "m ago"; if (s < 86400) return Math.floor(s / 3600) + "h ago"; return Math.floor(s / 86400) + "d ago"; };
const key = k => String(k || "").replace(/<(\w+)>/g, "$1+").replace(/\+(\w)$/, (_, c) => "+" + c.toUpperCase());
const fmt = n => n == null ? "–" : Number(n).toLocaleString(undefined, { maximumFractionDigits: 1 });
const post = (url, body) => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }).then(r => r.json()).then(() => poll(true));

// ---------- tiny markdown renderer (escapes everything first)
function inline(s) {
  s = esc(s);
  s = s.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, a, u) => `<img alt="${a}" src="${u}">`);
  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, a, u) => `<a href="${u}" target="_blank">${a}</a>`);
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*([^*]+)\*/g, "$1<i>$2</i>");
  return s;
}
function md(src) {
  const L = String(src || "").replace(/\r/g, "").split("\n"); let out = [], i = 0;
  while (i < L.length) {
    let l = L[i];
    if (/^```/.test(l)) { let b = []; i++; while (i < L.length && !/^```/.test(L[i])) b.push(esc(L[i++])); i++; out.push(`<pre>${b.join("\n")}</pre>`); continue; }
    if (/^\s*\|/.test(l)) {
      let rows = []; while (i < L.length && /^\s*\|/.test(L[i])) rows.push(L[i++]);
      const cells = r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
      let html = "<table>", body = rows;
      if (rows.length > 1 && /^[\s|:-]+$/.test(rows[1])) { html += "<tr>" + cells(rows[0]).map(c => `<th>${inline(c)}</th>`).join("") + "</tr>"; body = rows.slice(2); }
      html += body.map(r => "<tr>" + cells(r).map(c => `<td>${inline(c)}</td>`).join("") + "</tr>").join("") + "</table>";
      out.push(html); continue;
    }
    let h = l.match(/^(#{1,4})\s+(.*)/); if (h) { out.push(`<h${h[1].length + 2}>${inline(h[2])}</h${h[1].length + 2}>`); i++; continue; }
    if (/^\s*[-*]\s+/.test(l)) { let b = []; while (i < L.length && /^\s*[-*]\s+/.test(L[i])) b.push(`<li>${inline(L[i++].replace(/^\s*[-*]\s+/, ""))}</li>`); out.push(`<ul>${b.join("")}</ul>`); continue; }
    if (/^\s*\d+\.\s+/.test(l)) { let b = []; while (i < L.length && /^\s*\d+\.\s+/.test(L[i])) b.push(`<li>${inline(L[i++].replace(/^\s*\d+\.\s+/, ""))}</li>`); out.push(`<ol>${b.join("")}</ol>`); continue; }
    if (/^>\s?/.test(l)) { let b = []; while (i < L.length && /^>\s?/.test(L[i])) b.push(inline(L[i++].replace(/^>\s?/, ""))); out.push(`<blockquote>${b.join("<br>")}</blockquote>`); continue; }
    if (!l.trim()) { i++; continue; }
    let p = []; while (i < L.length && L[i].trim() && !/^(#|```|\s*\||\s*[-*]\s|\s*\d+\.\s|>)/.test(L[i])) p.push(inline(L[i++])); out.push(`<p>${p.join("<br>")}</p>`);
  }
  return out.join("");
}

// ---------- item text -> coloured sections
function itemBody(text) {
  const secs = String(text || "").replace(/\r/g, "").split(/\n--------\n/).slice(1);
  return `<div class="mods">` + secs.map(sec => {
    const lines = sec.split("\n").filter(Boolean);
    return `<div class="sec">` + lines.map(l => {
      let cls = "dim";
      if (/\(implicit\)$/.test(l)) cls = "implicit";
      else if (/\(crafted\)$/.test(l)) cls = "crafted";
      else if (/^Corrupted$/.test(l)) cls = "corrupted";
      else if (/^(\{|[+\-]?\d|Adds|Grants|Has|Gain|Regenerate|Socketed|\d|[A-Z][a-z]+ .*(increased|reduced|more|less|chance|to |Damage|Resistance))/.test(l) && !/^(Requires|Item Level|Quality|Sockets|Level|Stack Size|Armour|Energy Shield|Evasion|Rarity)/.test(l)) cls = "mod";
      return `<div class="${cls}">${esc(l)}</div>`;
    }).join("") + `</div>`;
  }).join("") + `</div>`;
}
const rarityClass = e => "r-" + (e.rarity || "normal").toLowerCase().split(" ")[0];

// ---------- renderers
function renderItems() {
  const ses = S.session || {}, runs = (ses.runs || []).slice(), cur = runs[runs.length - 1];
  const rate = (S.items.find(e => e.div_rate) || {}).div_rate;
  const V = e => (e.price_c || 0) * (e.qty || 1);
  const money = c => c >= 1 ? Math.round(c) + "c" : c > 0 ? c.toFixed(1) + "c" : "0c";
  const val = c => money(c) + (rate && c >= rate * 0.1 ? ` <small>(${(c / rate).toFixed(2)} div)</small>` : "");
  const hk = (S.hotkeys || {}).run;
  const inSes = S.items.filter(e => e.session === ses.id && e.kind === "item").length;
  const tools = `<div class="itools">
    <button class="primary" data-newrun title="Close this run and start the next one${hk ? " (" + key(hk) + ")" : ""}">▶ New run${hk ? ` <kbd>${esc(key(hk))}</kbd>` : ""}</button>
    <span class="hint">Loot session started ${ago(ses.started)} · ${inSes} item${inSes === 1 ? "" : "s"}</span>
    <button data-sellcheck ${inSes ? "" : "disabled"} title="Claude reviews this session's items and posts a sell/vendor/keep card + filter suggestions">💰 What's worth selling?</button>
    <button data-newsession title="Archive everything not 📌 kept (saved to disk so Claude can spot junk you keep copying), start a new session">🧹 New session</button>
    <button data-clearitems title="Delete everything not 📌 kept (no archive), start a new session">🗑 Clear</button>
    <span class="spacer"></span>
    <label class="hint" title="Which economy poe.ninja prices come from">League <select data-league>${[...new Set([...(S.leagues || []), S.league].filter(Boolean))].map(l => `<option ${l === S.league ? "selected" : ""}>${esc(l)}</option>`).join("")}<option value="__other">Other…</option></select></label>
    <button data-view title="Switch between cards and a compact list">${itemView === "list" ? "▦ Cards" : "☰ List"}</button></div>`;
  if (!S.items.length) return tools + `<div class="empty"><b>No items yet.</b><br><br>Turn on <b>Capture</b>, then hover items in game and press <b>Ctrl+C</b>.<br>Press <b>▶ New run</b>${hk ? ` (<kbd>${esc(key(hk))}</kbd>)` : ""} between maps: each run gets its own group and total.</div>`;

  // groups: this session's runs (newest first), then everything else (kept / older)
  const ids = new Set(runs.map(r => r.id)), groups = runs.slice().reverse().map(r => ({ r, items: [] })), other = { r: null, items: [] };
  const byId = Object.fromEntries(groups.map(g => [g.r.id, g]));
  S.items.forEach(e => (e.session === ses.id && ids.has(e.run) ? byId[e.run] : (e.session === ses.id && !e.run && cur ? byId[runs[0].id] : other)).items.push(e));
  if (other.items.length) groups.push(other);
  const order = (a, b) => (a.kind === "shot") - (b.kind === "shot") || (b.price_c == null ? -1 : V(b)) - (a.price_c == null ? -1 : V(a)) || b.time - a.time;
  const sesTotal = S.items.filter(e => e.session === ses.id).reduce((t, e) => t + V(e), 0);
  const done = runs.filter(r => r !== cur && S.items.some(e => e.run === r.id));
  const avg = done.length ? done.reduce((t, r) => t + S.items.filter(e => e.run === r.id).reduce((a, e) => a + V(e), 0), 0) / done.length : null;
  const summary = runs.length ? `<div class="runsum">Session ≈ <b>${val(sesTotal)}</b> over ${runs.length} run${runs.length === 1 ? "" : "s"}${avg != null ? ` · finished runs average <b>${val(avg)}</b>` : ""}</div>` : "";

  const cnt = e => e.kind !== "item" ? "" : `<span class="qty" title="How many you have (counts in the run total)${(e.count || 1) > 1 ? ` · copied ${e.count}×` : ""}"><button data-qty="-1" ${(e.qty || 1) <= 1 ? "disabled" : ""}>−</button><b>${e.qty || 1}</b><button data-qty="1">+</button></span>`;
  const pin = e => `<button class="pin ${e.pinned ? "on" : ""}" data-pin title="${e.pinned ? "Kept: survives New session" : "Keep this item across sessions"}">📌</button>`;
  const hideBtn = e => e.kind === "item" && e.klass !== "Viscera" ? `<button data-hideitem title="Add a loot-filter rule that hides this item (Filter tab)">🚫 Hide in filter</button>` : "";
  const locBadge = e => e.loc && e.loc !== "other" ? `<span class="loc loc-${esc(e.loc.replace(" ", "-"))}">${esc(e.loc)}</span>` : "";
  const verdict = e => { if (e.price_c == null) return ""; const v = V(e); return `<span class="vd vd-${v >= 5 ? "keep" : v >= 1 ? "mid" : "junk"}">${v >= 5 ? "KEEP" : v >= 1 ? "MID" : "JUNK"}</span>`; };
  const row = e => `<div class="irow ${e.kind === "shot" ? "" : rarityClass(e)}" data-id="${e.id}">
      ${pin(e)}<span class="pv" title="${e.price_how && e.price_how !== "exact" ? "Approximate: " + esc(e.price_how) : ""}">${e.price_c != null ? (e.price_how && e.price_how !== "exact" ? "≈" : "") + money(V(e)) : e.kind === "shot" ? "" : "?"}</span><span>${verdict(e)}</span><span class="name">${e.kind === "shot" ? "📷 Screenshot" : esc(e.name)}</span><span class="base">${e.base && e.base !== e.name && e.kind !== "shot" ? esc(e.base) : ""}</span>
      <span>${cnt(e)}</span><span>${locBadge(e)}</span><span class="price">${esc(e.price || "")}</span><span class="t hint">${ago(e.time)}</span>
      <span class="acts"><button data-ask title="Ask Claude">💬</button>${e.kind === "item" && e.klass !== "Viscera" ? `<button data-hideitem title="Hide in filter">🚫</button>` : ""}<button data-del title="Delete">🗑</button></span></div>`;
  const card = e => {
    const isNew = !seen.has(e.id);
    if (e.kind === "shot") return `<div class="card shot ${isNew ? "new" : ""}" data-id="${e.id}">
      <div class="head"><div class="name">📷 Screenshot</div><div class="meta"><span>${ago(e.time)}</span><span>${esc(e.base)}</span></div></div>
      <div class="body"><img src="/shots/${esc(e.id)}.png" loading="lazy" data-zoom></div>
      <div class="actions"><input type="text" placeholder="Question for Claude (optional)" data-q><button class="primary" data-ask>Ask Claude</button><button data-del title="Delete">🗑</button></div></div>`;
    return `<div class="card ${rarityClass(e)} ${isNew ? "new" : ""} ${e.pinned ? "pinned" : ""}" data-id="${e.id}">
      <div class="head">${pin(e)}<div class="name">${esc(e.name)} ${cnt(e)}</div>${e.base && e.base !== e.name ? `<div class="base">${esc(e.base)}</div>` : ""}
        <div class="meta"><span>${esc(e.rarity || "")}${e.klass ? " · " + esc(e.klass) : ""}</span><span>${ago(e.time)}</span>${locBadge(e)}${e.price ? `<span class="price" title="${esc(e.price_src || "")}">${verdict(e)} ${esc(e.price)}</span>` : ""}</div></div>
      <div class="body">${itemBody(e.text)}${e.klass === "Viscera" && S.chars ? `<div class="wick">Save as Wickerman part for: ${Object.values(S.chars).map(c => `<button data-wick="${c.who}">${esc(c.who)}</button>`).join(" ")}</div>` : ""}</div>
      <div class="actions"><input type="text" placeholder="Question for Claude (optional)" data-q><button class="primary" data-ask>Ask Claude</button>
        ${["Unique", "Currency", "Gem", "Divination Card", "Normal"].includes(e.rarity) || /Map/.test(e.klass || "") ? `<button data-price title="poe.ninja (not GGG)">Price</button>` : ""}
        ${hideBtn(e)}<button data-copy title="Copy item text">⧉</button><button data-del title="Delete">🗑</button></div></div>`;
  };
  const head = g => {
    const its = g.items.filter(e => e.kind === "item"), tot = its.reduce((t, e) => t + V(e), 0), unp = its.filter(e => e.price_c == null).length;
    const title = g.r ? `Run ${g.r.n}${g.r === cur ? ' <span class="now">current</span>' : ""}` : "Kept / earlier";
    const when = g.r ? `started ${ago(g.r.started)}` : "";
    return `<div class="runhead ${g.r === cur ? "cur" : ""}"><span class="rt">${title}</span><span class="rv">≈ ${val(tot)}</span>
      <span class="hint">${its.length} item${its.length === 1 ? "" : "s"}${unp ? ` · ${unp} unpriced` : ""}${when ? " · " + when : ""}</span></div>`;
  };
  return tools + summary + groups.filter(g => g.items.length || g.r === cur).map(g => {
    const its = g.items.slice().sort(order);
    const body = !its.length ? `<div class="hint runempty">Nothing captured in this run yet: Ctrl+C items in game.</div>`
      : itemView === "list" ? `<div class="ilist">${its.map(row).join("")}</div>` : `<div class="grid">${its.map(card).join("")}</div>`;
    return `<section class="run">${head(g)}${body}</section>`;
  }).join("");
}

// ---------- visual rule editor
const RARS = ["Normal", "Magic", "Rare", "Unique"];
let draft = null, META = null, metaBase = null;
function loadMeta() {
  const base = (S.filter || {}).base;
  if (!base || metaBase === base) return;
  metaBase = base;
  fetch("/api/filter/meta").then(r => r.json()).then(m => { META = m; if (tab === "filter") render(); });
}
function draftFrom(r) {
  const p = parseConds(r.conds), d = { kind: r.kind, names: [...p.names], classes: [...p.classes], rar: [], stack: "any", stackN: 10,
    style_from: r.style_from || "", note: r.note || "", other: [] };
  if (p.rarity) {
    const i = RARS.indexOf(p.rarity.vals[0]), op = p.rarity.op;
    d.rar = op === "<" ? RARS.slice(0, i) : op === "<=" ? RARS.slice(0, i + 1) : op === ">" ? RARS.slice(i + 1) : op === ">=" ? RARS.slice(i) : p.rarity.vals.filter(v => RARS.includes(v));
  }
  if (p.single) d.stack = "single";
  for (const c of p.other) {
    const m = c.match(/^StackSize\s*(>=|>)\s*(\d+)$/);
    if (m) { d.stack = "atleast"; d.stackN = +m[2] + (m[1] === ">" ? 1 : 0); } else d.other.push(c);
  }
  return d;
}
function draftConds(d) {
  const q = v => `"${v.replace(/"/g, "")}"`, out = [];
  if (d.names.length) out.push("BaseType == " + d.names.map(q).join(" "));
  if (d.classes.length) out.push("Class == " + d.classes.map(q).join(" "));
  if (d.rar.length && d.rar.length < 4) out.push("Rarity == " + RARS.filter(r => d.rar.includes(r)).join(" "));
  if (d.stack === "single") out.push("StackSize == 1");
  if (d.stack === "atleast") out.push(`StackSize >= ${Math.max(1, +d.stackN || 1)}`);
  return out.concat(d.other.filter(c => c.trim()));
}
function tierName(t) { return `${t.type.replace(/->/g, " › ")} · ${t.tier}`; }
function renderEditor(d) {
  const M = META || { tiers: [] }, styleT = M.tiers.find(t => t.tag === d.style_from);
  const chips = (arr, kind) => arr.map((v, i) => `<span class="echip">${esc(v)}<button data-drm="${kind}:${i}" title="Remove">✕</button></span>`).join("");
  const byType = {}; M.tiers.forEach(t => (byType[t.type.split("->")[0]] = byType[t.type.split("->")[0]] || []).push(t));
  const preview = ruleBody({ kind: d.kind, conds: draftConds(d), tag: "" }, parseConds(draftConds(d)),
    d.kind === "show" ? { style: styleT && styleT.style } : { looks: Object.fromEntries(d.names.map(n => [n, null])) });
  return `<div class="redit">
    <div class="erow"><span class="elab">Items</span><div class="evals">${chips(d.names, "names")}
      <span class="eadd"><input type="text" list="fnames" data-keep="dname" data-dadd="names" placeholder="add an item name…"><button data-daddbtn="names">+</button></span>
      ${d.names.length ? "" : `<span class="hint">any item</span>`}</div></div>
    <div class="erow"><span class="elab">Item type</span><div class="evals">${chips(d.classes, "classes")}
      <span class="eadd"><input type="text" list="fclasses" data-keep="dclass" data-dadd="classes" placeholder="add a type (Rings, Stackable Currency…)"><button data-daddbtn="classes">+</button></span>
      ${d.classes.length ? "" : `<span class="hint">any type</span>`}</div></div>
    <div class="erow"><span class="elab">Rarity</span><div class="evals">${RARS.map(r => `<button class="seg r-${r.toLowerCase()} ${d.rar.includes(r) ? "on" : ""}" data-drar="${r}">${r}</button>`).join("")}
      <span class="hint">${d.rar.length && d.rar.length < 4 ? "" : "any rarity"}</span></div></div>
    <div class="erow"><span class="elab">Stack size</span><div class="evals"><select data-dstack>${[["any", "any"], ["single", "single only (1)"], ["atleast", "at least…"]].map(([k, l]) => `<option value="${k}" ${d.stack === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      ${d.stack === "atleast" ? `<input type="number" min="1" class="enum" data-dstackn data-keep="dstackn" value="${esc(d.stackN)}">` : ""}</div></div>
    ${d.kind === "show" ? `<div class="erow"><span class="elab">Looks like</span><div class="evals"><select data-dstyle class="estyle"><option value="">— pick a tier from your base filter —</option>
      ${Object.entries(byType).map(([g, ts]) => `<optgroup label="${esc(g)}">${ts.map(t => `<option value="${esc(t.tag)}" ${t.tag === d.style_from ? "selected" : ""}>${esc(tierName(t))}</option>`).join("")}</optgroup>`).join("")}</select>
      ${styleT ? poeLabel(d.names[0] || "Sample item", styleT.style) : ""}</div></div>` : ""}
    <div class="erow"><span class="elab">Note</span><div class="evals"><input type="text" data-dnote data-keep="dnote" value="${esc(d.note)}" placeholder="why (optional)" style="flex:1"></div></div>
    ${d.other.length ? `<div class="erow"><span class="elab">Also</span><div class="evals">${d.other.map((c, i) => `<span class="echip raw"><code>${esc(c)}</code><button data-drm="other:${i}" title="Remove">✕</button></span>`).join("")}</div></div>` : ""}
    <div class="erow eprev"><span class="elab">Result</span><div class="evals">${draftConds(d).length ? preview : `<span class="warn">Pick at least an item, a type or a rarity.</span>`}</div></div>
    <div class="eacts"><button class="primary" data-dsave ${draftConds(d).length && (d.kind !== "show" || d.style_from) ? "" : "disabled"}>Save</button><button data-dcancel>Cancel</button></div>
  </div>`;
}
function openEditor(id, rule) { editRule = id; draft = draftFrom(rule); loadMeta(); render(); }
function draftAdd(kind) {
  const inp = $(`[data-dadd="${kind}"]`), v = (inp && inp.value || "").trim();
  if (v && !draft[kind].includes(v)) draft[kind].push(v);
  if (inp) inp.value = "";
  render(); const again = $(`[data-dadd="${kind}"]`); again && again.focus();
}
function saveDraft() {
  const conds = draftConds(draft), body = editRule.startsWith("new-")
    ? { op: "add", kind: draft.kind, conds, note: draft.note, style_from: draft.kind === "show" ? draft.style_from : undefined, source: "manual" }
    : { op: "edit", id: editRule, conds, note: draft.note, style_from: draft.kind === "show" ? draft.style_from : undefined };
  editRule = null; draft = null;
  return fetch("/api/filter", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(r => r.json()).then(r => { if (!r.ok) alert(r.error); poll(true); });
}
// ---------- tier sliders (FilterBlade-style quick settings)
const sliderTmp = {};
const tierLabel = t => t.startsWith("hideable") ? (t === "hideable" ? "Lowest" : "Low") : t.replace(/^t(\d+)(.*)$/, (m, n, rest) => "T" + n + (rest ? " " + rest : ""));
function followCut(L) { const off = (S.filter || {}).strictness || 0, o = L.steps.map(s => s.tier), i = o.indexOf(L.default); return i < 0 ? L.default : o[Math.max(0, Math.min(o.length - 1, i - off))]; }
function stackPreview(F) {
  const st = (F.rules || []).filter(r => r.kind === "stack" && r.state === "on").sort((a, b) => a.name.localeCompare(b.name));
  if (!st.length) return "";
  return `<div class="sstep stackrow"><span class="stier">Stacks</span>${st.map(r => `<span class="stkprev">${poeLabel(r.name, ((F.previews || {})[r.id] || {}).style)}<span class="stkbadge" title="shows when the stack is ${r.min} or more">×${r.min}+</span></span>`).join("")}</div>`;
}
function renderStacks(F, L, ci) {
  // every currency item that is hidden right now (by the tier cut or a custom hide rule), plus any with a stack rule
  const rules = F.rules || [], items = new Map();
  L.steps.forEach((st, i) => { if (i > ci) (st.names || []).forEach(n => items.set(n, st.style)); });
  rules.filter(r => r.state === "on" && r.kind === "hide" && ruleCat(r, parseConds(r.conds)) === "currency").forEach(r => {
    const p = parseConds(r.conds); if (p.single || p.other.length) return;
    p.names.forEach(n => items.set(n, ((F.previews || {})[r.id] || {}).looks?.[n] || items.get(n))); });
  const stackR = {}; rules.filter(r => r.kind === "stack" && r.state === "on").forEach(r => { stackR[r.name] = r; if (!items.has(r.name)) items.set(r.name, ((F.previews || {})[r.id] || {}).style); });
  const list = [...items.entries()].sort((a, b) => (stackR[b[0]] ? 1 : 0) - (stackR[a[0]] ? 1 : 0) || a[0].localeCompare(b[0]));
  return `<div class="stacks">
    <div class="stk-head"><b>Stacks</b> <span class="hint">show hidden currency again when it drops in a bigger stack</span>
      <span class="stk-all">set all to ≥ <input type="number" min="2" class="enum" data-keep="stackall" placeholder="5"> <button class="mini" data-stackall>apply</button>
      <button class="mini" data-stackclear title="Remove all stack rules">clear</button></span></div>
    ${list.length ? `<div class="stk-list">${list.map(([n, st]) => `<div class="stk ${stackR[n] ? "set" : ""}">${poeLabel(n, st, !stackR[n])}
      <span class="stk-in">${stackR[n] ? "shows at" : "show at"} ≥ <input type="number" min="2" class="enum" data-stackname="${esc(n)}" value="${stackR[n] ? stackR[n].min : ""}" placeholder="never"></span></div>`).join("")}</div>`
      : `<div class="hint">No currency is hidden right now.</div>`}</div>`;
}
function renderSliders(F) {
  const lads = (META || {}).ladders || [];
  if (!lads.length) return `<div class="hint">Loading tiers…</div>`;
  const rules = F.rules || [], off = F.strictness || 0, LV = { "-2": "Much looser", "-1": "Looser", "0": "Base", "1": "Stricter", "2": "Much stricter", "3": "Extreme" };
  const open = new Set(JSON.parse(localStorage.getItem("sopen") || "[]"));
  const follow = L => { const o = L.steps.map(s => s.tier), i = o.indexOf(L.default); return i < 0 ? L.default : o[Math.max(0, Math.min(o.length - 1, i - off))]; };
  const cutOf = L => { const r = rules.find(r => r.kind === "tiers" && r.cat === L.key && r.state === "on"); return sliderTmp[L.key] ?? (r ? r.cut : follow(L)); };
  const hiddenOf = (L, cut) => { const ci = L.steps.findIndex(s => s.tier === cut); return L.steps.filter((s, i) => i > ci).reduce((a, s) => a + s.count, 0); };
  const extra = lads.reduce((a, L) => a + hiddenOf(L, cutOf(L)) - hiddenOf(L, L.default), 0);
  const hero = `<div class="hero card">
    <div class="hero-top"><div><div class="hero-t">Overall strictness</div>
      <div class="hint">Moves every category at once, one tier per step, relative to your base filter (<b>${esc((META || {}).strictness_name || "base")}</b>). Categories you set yourself below keep their own setting.</div></div>
      <div class="hero-v">${esc(off === 0 ? "Base · " + ((META || {}).strictness_name || "") : LV[off])}<div class="hint">${extra > 0 ? `hiding ${extra} more items than base` : extra < 0 ? `showing ${-extra} more items than base` : "same as your base filter"}</div></div></div>
    <input type="range" class="slider big" data-strict min="-2" max="3" value="${off}" style="--pct:${(off + 2) / 5 * 100}%">
    <div class="sticks big">${[-2, -1, 0, 1, 2, 3].map(v => `<span class="${v === off ? "on" : ""} ${v === 0 ? "dft" : ""}">${LV[v]}</span>`).join("")}</div></div>`;
  return hero + `<div class="srows">${lads.map(L => {
    const rule = rules.find(r => r.kind === "tiers" && r.cat === L.key && r.state === "on");
    const cut = cutOf(L), fol = follow(L), ci = L.steps.findIndex(s => s.tier === cut), hiddenN = hiddenOf(L, cut), isOpen = open.has(L.key);
    const own = !!rule || (sliderTmp[L.key] != null && sliderTmp[L.key] !== fol);
    const ccat = { uniques: "uniques", divination: "cards", currency: "currency" }[L.key];
    const custom = ccat ? rules.filter(r => r.state === "on" && r.kind !== "tiers" && ruleCat(r, parseConds(r.conds)) === ccat) : [];
    return `<div class="srow card ${own ? "changed" : ""} ${isOpen ? "open" : ""}" data-scard="${L.key}">
      <div class="shead" data-stoggle="${L.key}"><span class="chev">${isOpen ? "▾" : "▸"}</span><b>${esc(L.label)}</b>
        <span class="strip">${L.steps.map((s, i) => `<i class="${i <= ci ? "on" : ""}" title="${esc(tierLabel(s.tier))}: ${s.count} items"></i>`).join("")}</span>
        <span class="hint">showing ${esc(tierLabel(L.steps[0].tier))}–${esc(tierLabel(L.steps[Math.max(0, ci)].tier))}${hiddenN ? ` · hiding ${hiddenN}` : ""}</span>
        ${own ? `<span class="badge own">set here</span>` : `<span class="badge fol">follows overall</span>`}
        ${custom.length ? `<span class="badge warn" title="Custom rules below also affect this category">+${custom.length} custom</span>` : ""}</div>
      ${isOpen ? `<div class="sbody">
        <div class="frow"><input type="range" class="slider" data-slider="${L.key}" min="0" max="${L.steps.length - 1}" value="${Math.max(0, ci)}" style="--pct:${L.steps.length > 1 ? Math.max(0, ci) / (L.steps.length - 1) * 100 : 100}%">
          ${own ? `<button class="mini" data-sreset="${L.key}" title="Drop this category's own setting and follow the overall strictness">↺ follow overall</button>` : ""}</div>
        <div class="sticks">${L.steps.map((s, i) => `<span class="${i <= ci ? "on" : ""} ${s.tier === L.default ? "dft" : ""}" title="${s.count} items${s.tier === L.default ? " · base filter default" : ""}">${esc(tierLabel(s.tier))}</span>`).join("")}</div>
        <div class="sprev">${L.steps.map((s, i) => `<div class="sstep ${i <= ci ? "" : "off"}"><span class="stier">${esc(tierLabel(s.tier))}</span>
          ${s.sample.slice(0, 4).map(n => poeLabel(n, s.style, i > ci)).join("")}${s.count > 4 ? `<span class="hint">+${s.count - 4}</span>` : ""}</div>`).join("")}
          ${L.key === "currency" ? stackPreview(F) : ""}</div>
        ${L.key === "currency" ? renderStacks(F, L, ci) : ""}
      </div>` : ""}</div>`;
  }).join("")}</div>`;
}
// ---------- loot filter tab
const rgba = c => c ? `rgba(${c[0]},${c[1]},${c[2]},${((c[3] ?? 255) / 255).toFixed(2)})` : null;
const ICON = { Circle: "●", Diamond: "◆", Hexagon: "⬢", Square: "■", Star: "★", Triangle: "▲", Cross: "✚", Moon: "☾", Raindrop: "💧", Kite: "◆", Pentagon: "⬟", UpsideDownHouse: "⌂" };
const COL = { Red: "#ff4d4d", Green: "#5fd35f", Blue: "#5f9fff", Brown: "#b8864b", White: "#f2f2f2", Yellow: "#ffe14d", Cyan: "#4dffff", Grey: "#a0a0a0", Orange: "#ff9d3d", Pink: "#ff7ad9", Purple: "#b57aff" };
function poeLabel(text, st, struck) {
  st = st || {};
  const fs = st.size ? Math.round(10 + (Math.min(45, Math.max(18, st.size)) - 18) * 0.26) : 12;
  const css = `color:${rgba(st.text) || "#c8c8c8"};background:${rgba(st.background) || "rgba(0,0,0,.7)"};border-color:${rgba(st.border) || "transparent"};font-size:${fs}px`;
  const extras = (st.icon ? `<span class="ico" style="color:${COL[st.icon[1]] || "#ddd"}" title="minimap icon">${ICON[st.icon[2]] || "●"}</span>` : "") +
    (st.beam ? `<span class="beam" style="background:${COL[st.beam] || "#ddd"}" title="${esc(st.beam)} light beam"></span>` : "") + (st.sound ? `<span class="snd" title="drop sound">🔊</span>` : "");
  return `<span class="plabel ${struck ? "struck" : ""}"><span class="pl" style="${css}">${esc(text)}</span>${extras}</span>`;
}
function parseConds(conds) {
  const p = { names: [], classes: [], rarity: null, other: [] };
  for (const c of conds || []) {
    const vals = [...c.matchAll(/"([^"]*)"/g)].map(m => m[1]), key = c.trim().split(/\s+/)[0];
    if (key === "BaseType") p.names.push(...vals);
    else if (key === "Class") p.classes.push(...vals);
    else if (key === "Rarity") { const m = c.trim().match(/^Rarity\s*(==|<=|>=|<|>|=)?\s*(.*)$/); p.rarity = { op: m[1] || "", vals: m[2].split(/\s+/) }; }
    else if (/^StackSize\s*==\s*1$/.test(c.trim())) p.single = true;
    else p.other.push(c.trim());
  }
  return p;
}
const CATS = [["currency", "💰", "Currency"], ["uniques", "★", "Uniques"], ["gear", "⚔", "Gear"], ["jewels", "💎", "Jewels"], ["flasks", "⚗", "Flasks"],
  ["cards", "🃏", "Divination cards"], ["maps", "🗺", "Maps & fragments"], ["gems", "◆", "Gems"], ["other", "•", "Other"]];
function ruleCat(r, p) {
  const cls = p.classes.join(" "), rar = p.rarity ? p.rarity.vals.join(" ") : "";
  if (r.kind === "copy") return /unique/i.test(r.tag) ? "uniques" : "other";
  if (/Unique/.test(rar) && p.rarity.op !== "<") return "uniques";
  if (/Jewel/.test(cls)) return "jewels";
  if (/Flask/.test(cls)) return "flasks";
  if (/Divination/.test(cls)) return "cards";
  if (/Map/.test(cls)) return "maps";
  if (/Gem/.test(cls)) return "gems";
  if (/Currency|Delirium|Oil|Fossil|Essence|Catalyst/.test(cls)) return "currency";
  if (p.classes.length) return "gear";
  if (p.names.some(n => /Orb|Scrap|Whetstone|Gold|Ichor|Shard|Catalyst|Oil$|Essence|Fossil|Scroll|Bauble|Chisel|Lens|Splinter|Coin/.test(n))) return "currency";
  return "other";
}
function rarityWords(p) {
  if (!p.rarity) return "";
  const v = p.rarity.vals.join("/"), op = p.rarity.op;
  return op === "<" ? `non-${v.toLowerCase()}` : op === ">" ? `better than ${v.toLowerCase()}` : op === "<=" ? `${v.toLowerCase()} or lower` : op === ">=" ? `${v.toLowerCase()} or better` : v.toLowerCase();
}
function ruleBody(r, p, pv) {
  pv = pv || {};
  if (r.kind === "copy") {
    const b = pv.bases || [];
    return `<div class="rtext">Keep ${poeLabel("Top-tier items", pv.style)} <span class="hint">${pv.blocks || 0} base tiers copied as-is · tag <code>${esc(r.tag)}</code></span></div>
      ${b.length ? `<details class="rbases"><summary class="hint">${b.length} item bases</summary>${b.map(n => `<span class="tag">${esc(n)}</span>`).join("")}</details>` : ""}`;
  }
  const hide = r.kind === "hide", rw = rarityWords(p);
  const lead = `<span class="verb ${r.kind}">${hide ? "Hide" : "Show"}</span>`;
  const quals = [p.single ? "single (stack of 1)" : "", rw && p.names.length ? rw : ""].filter(Boolean);
  if (p.names.length) {
    const look = n => hide ? (pv.looks || {})[n] : pv.style;
    return `<div class="rtext">${lead} ${p.names.map(n => poeLabel(n, look(n), hide)).join(" ")}${quals.length ? ` <span class="qual">${esc(quals.join(", "))}</span>` : ""}</div>` + (p.other.length ? `<div class="hint">only if: ${p.other.map(esc).join(", ")}</div>` : "");
  }
  const what = p.classes.length > 4 ? `${p.classes.length} gear types` : p.classes.length ? p.classes.join(", ") : "items";
  return `<div class="rtext">${lead} <b>${esc(rw ? (p.rarity && /Unique/.test(rw) && !p.classes.length ? "all " + rw : rw) : "")}</b> ${esc(p.rarity && /Unique/.test(rw) && !p.classes.length ? "items" : what)}${quals.filter(q => q !== rw).length ? ` <span class="qual">${esc(quals.filter(q => q !== rw).join(", "))}</span>` : ""}</div>`
    + (p.classes.length > 4 ? `<details class="rbases"><summary class="hint">which types</summary>${p.classes.map(c => `<span class="tag">${esc(c)}</span>`).join("")}</details>` : "")
    + (p.other.length ? `<div class="hint">only if: ${p.other.map(esc).join(", ")}</div>` : "");
}
function ruleRow(r, F, suggested) {
  const p = parseConds(r.conds), pv = (F.previews || {})[r.id], open = editRule === r.id;
  return `<div class="frule ${r.state} ${open ? "open" : ""} ${r.kind === "copy" ? "" : "clickable"}" data-rule="${esc(r.id)}" title="${r.kind === "copy" ? "" : "Click to edit"}">
    ${suggested ? `<div class="sugg-acts"><button class="primary" data-racc>✓ Accept</button><button data-rdel title="Dismiss">✕</button></div>` :
      `<label class="switch" title="${r.state === "on" ? "On: in the filter" : "Off: ignored"}"><input type="checkbox" data-rtoggle ${r.state === "on" ? "checked" : ""}><span></span></label>`}
    <div class="what">${ruleBody(r, p, pv)}${r.note ? `<div class="note">${esc(r.note)}</div>` : ""}</div>
    <div class="racts"><span class="hint src" title="added ${esc(r.added || "")}">${esc(r.source === "item" ? "from item" : r.source === "claude" ? "Claude" : r.source || "")}</span>${suggested ? "" : `<button data-rdel title="Delete rule">🗑</button>`}</div>
    ${open && draft ? renderEditor(draft) : ""}
  </div>`;
}
function renderFilter() {
  const F = S.filter || {};
  loadMeta();
  if (F.error) return `<div class="empty">Filter config problem: ${esc(F.error)}</div>`;
  const q = (($('[data-keep="fsearch"]') || {}).value || "").toLowerCase().trim();
  const rules = (F.rules || []).filter(r => !q || JSON.stringify([r.conds, r.note, r.tag, ((F.previews || {})[r.id] || {}).bases]).toLowerCase().includes(q));
  const sugg = rules.filter(r => r.state === "suggested"), main = rules.filter(r => r.state !== "suggested" && r.kind !== "tiers" && r.kind !== "stack");
  const built = F.built || {}, on = (F.rules || []).filter(r => r.state === "on").length;
  const groups = CATS.map(([k, ic, name]) => [k, ic, name, main.filter(r => ruleCat(r, parseConds(r.conds)) === k)]).filter(g => g[3].length);
  const status = F.dirty ? `<span class="fstat dirty">● Unbuilt changes</span>` : built.time ? `<span class="fstat ok">✓ Up to date · built ${ago(built.time)}</span>` : `<span class="fstat dirty">Never built</span>`;
  return `<div class="fbar card"><div class="fbar-l">
        <div class="fout">📜 <b>${esc((F.output || "").split(/[\\/]/).pop())}</b> ${status}</div>
        <div class="hint">Base: <select data-fbase>${(F.bases || []).map(b => `<option value="${esc(b.path)}" ${b.path === F.base ? "selected" : ""}>${esc(b.name)}${b.kind === "saved" ? "" : " · " + b.kind}</option>`).join("")}
          ${(F.bases || []).some(b => b.path === F.base) ? "" : `<option selected>${esc(F.base)}</option>`}</select> · kept as-is (styles, sounds, tiers); ${on} rules on top</div></div>
      <div class="fbar-r"><input type="text" data-keep="fsearch" placeholder="🔍 Search rules" data-fsearch>
        <button class="primary big ${F.dirty ? "pulse" : ""}" data-fbuild ${S.busy.filter ? "disabled" : ""} title="Write the filter. Then reload it in game: Options → Game → Item Filter">⚙ Rebuild filter</button></div>
      ${(built.problems || []).length ? `<div class="warn" style="flex-basis:100%">${built.problems.map(esc).join("<br>")}</div>` : ""}</div>
    ${F.dirty ? `<div class="hint" style="margin:-6px 0 10px">After rebuilding, reload in game: <b>Options → Game → Item Filter</b>.</div>` : ""}
    ${sugg.length ? `<div class="fgroup sugg card"><div class="ghead">💡 Suggested by Claude <span class="hint">not in the filter until you accept</span></div>${sugg.map(r => ruleRow(r, F, true)).join("")}</div>` : ""}
    <h3 class="fh">Quick settings <small class="hint">uses your base filter's own tiers · click a category to fine-tune it</small></h3>
    ${renderSliders(F)}
    <h3 class="fh">Custom rules <small class="hint">specific items · click a rule to edit</small></h3>
    <div class="fgrid">${groups.map(([k, ic, name, rs]) => {
      const h = rs.filter(r => r.kind === "hide" && r.state === "on").length, sh = rs.filter(r => r.kind !== "hide" && r.state === "on").length;
      return `<div class="fgroup card"><div class="ghead"><span class="gic">${ic}</span> ${name} <span class="hint">${[h ? h + " hidden" : "", sh ? sh + " kept/shown" : ""].filter(Boolean).join(" · ") || "all off"}</span></div>${rs.map(r => ruleRow(r, F, false)).join("")}</div>`;
    }).join("") || `<div class="hint">${q ? "No rules match." : "No rules yet."}</div>`}</div>
    <div class="fnew card">${editRule && editRule.startsWith("new-") && draft ? `<div class="ghead">${draft.kind === "hide" ? "New hide rule" : "New show rule"}</div>${renderEditor(draft)}` :
      `<button class="primary" data-newrule="hide">+ Hide something</button><button class="primary" data-newrule="show">+ Show something</button>
       <span class="hint">or press 🚫 Hide in filter on a captured item, or just ask Claude in the terminal</span>`}</div>
    <datalist id="fnames">${((META || {}).names || []).map(n => `<option value="${esc(n)}">`).join("")}</datalist>
    <datalist id="fclasses">${((META || {}).classes || []).map(n => `<option value="${esc(n)}">`).join("")}</datalist>`;
}

function renderBoard() {
  if (!S.board.length) return `<div class="empty">Nothing on the board yet. Ask Claude in the terminal (e.g. "post the upgrade options to the board").</div>`;
  return `<div class="board"><div class="grid">` + S.board.map(c => `<div class="card" data-card="${esc(c.id)}">
    <div class="head"><div class="name" style="color:var(--gold2)">${c.pinned ? '<span class="pin">📌</span> ' : ""}${esc(c.title)}</div>
      <div class="meta"><span>${ago(c.time)}</span>${c.tag ? `<span class="tag">${esc(c.tag)}</span>` : ""}</div></div>
    <div class="body">${c.html != null ? c.html : md(c.md)}</div>
    <div class="actions"><input type="text" placeholder="Reply to Claude about this card" data-q><button class="primary" data-reply>Reply</button><button data-delcard title="Remove card">🗑</button></div></div>`).join("") + `</div></div>`;
}

function renderResv() {
  const chars = Object.values(S.chars);
  const anyBusy = chars.some(c => S.busy["refresh_" + c.who] || S.busy["recalc_" + c.who]);
  return `<details class="resv card" ${localStorage.getItem("resvOpen") === "1" ? "open" : ""}>
    <summary class="head"><span class="name" style="color:var(--gold2)">Reservation skills</span>
      <span class="hint">click to switch on/off in PoB (match what's active in game)</span></summary>
    <div class="body resv-grid">${chars.map(c => {
      const list = (c.stats && c.stats.Reservable) || [], busy = S.busy["refresh_" + c.who] || S.busy["recalc_" + c.who];
      return `<div><div class="resv-who">${esc(c.char)} <small>(${esc(c.who)})</small></div>
        ${list.length ? list.map(r => `<button class="chip ${r.on ? "on" : "off"}" data-togglegem="${esc(r.name)}" data-who="${c.who}" data-on="${r.on ? 1 : 0}" ${busy ? "disabled" : ""}
          title="${esc(r.slot || "")}">${r.on ? "●" : "○"} ${esc(r.name)}${r.on && r.reserved ? ` <small>${fmt(r.reserved)}</small>` : ""}</button>`).join("")
        : `<div class="hint">No data yet. Press <b>PoB recalc</b>.</div>`}</div>`;
    }).join("")}</div>${anyBusy ? `<div class="busy" style="padding:0 12px 8px">recalculating…</div>` : ""}</details>`;
}

function renderChars() {
  return renderResv() + `<div class="chars">` + Object.values(S.chars).map(c => {
    const st = c.stats || {}, busy = S.busy["refresh_" + c.who] || S.busy["recalc_" + c.who];
    const res = (k, cls, label) => `<div class="stat ${cls}"><div class="k">${label}</div><div class="v">${fmt(st[k])}%${st[k + "Total"] != null && st[k + "Total"] !== st[k] ? ` <small>(${fmt(st[k + "Total"])})</small>` : ""}</div></div>`;
    const stat = (k, label, extra = "") => `<div class="stat"><div class="k">${label}</div><div class="v">${fmt(st[k])}${extra}</div></div>`;
    return `<div class="card">
      <div class="head"><div class="name" style="color:var(--gold2)">${esc(c.char)} <span style="color:var(--muted);font-weight:400">(${esc(c.who)})</span></div>
        <div class="meta"><span>L${esc(c.level)} ${esc(c.klass || "")}</span><span>${esc(c.league || "")}</span><span>profile ${ago(c.pulled)}</span><span>PoB ${ago(c.stats_time)}</span>
        ${c.wickerman ? "" : `<span class="warn" title="The public API doesn't include Wickerman parts">no Wickerman parts on file</span>`}</div></div>
      <div class="body">
        ${c.stats ? `<div class="stats">
          ${stat("Mana", "Mana")}${stat("ManaReserved", "Reserved")}${stat("ManaUnreserved", "Unreserved")}
          ${stat("EnergyShield", "Energy shield")}${stat("Armour", "Armour")}${stat("Life", "Life")}
          ${res("FireResist", "res-fire", "Fire")}${res("ColdResist", "res-cold", "Cold")}${res("LightningResist", "res-light", "Lightning")}
          ${res("ChaosResist", "res-chaos", "Chaos")}${stat("BlockChance", "Block", "%")}${stat("SpellBlockChance", "Spell block", "%")}
          <div class="stat" style="grid-column: span 3"><div class="k">Highest DPS skill (PoB)</div><div class="v">${esc(st.MainSkill || "–")} <small>${fmt(st.DPS)} DPS</small></div></div>
        </div>` : `<div class="hint">No PoB stats yet. Press <b>Refresh</b>.</div>`}
        <div class="gear">${(c.gear || []).map(g => `<details class="f${g.frame}"><summary><span class="slot">${esc(g.slot)}</span><span class="name">${esc(g.name)}</span></summary>
          ${g.mods.map(m => `<div class="gm">${esc(m)}</div>`).join("")}${g.gems.length ? `<div class="gg">${g.gems.map(esc).join(" · ")}</div>` : ""}</details>`).join("")}</div>
      </div>
      <div class="actions">
        <button class="primary" data-refresh="${c.who}" ${busy ? "disabled" : ""} title="One request to pathofexile.com, then PoB">↻ Refresh</button>
        <button data-recalc="${c.who}" ${busy ? "disabled" : ""} title="Recalculate PoB stats only (no network)">PoB recalc</button>
        <button data-askchar="${c.who}">Ask Claude about ${esc(c.char)}</button>
        ${busy ? `<span class="busy">${esc(busy)}…</span>` : ""}
      </div></div>`;
  }).join("") + `</div>`;
}

function renderLog() {
  const hk = S.hotkeys, ok = S.hotkeys_ok || {};
  return `<div class="card"><div class="head"><div class="name" style="color:var(--gold2)">Hotkeys</div></div><div class="body">
    ${Object.entries({ toggle: "Toggle capture", run: "New run (closes this map's group, shows its total)", shot: "Screenshot", ask: "Ask Claude about the last capture" }).filter(([k]) => hk[k]).map(([k, l]) =>
      `<div>${ok[k] ? "✅" : "⚠️"} <kbd>${esc(key(hk[k]))}</kbd> ${l}${ok[k] ? "" : ' <span class="warn">(could not be grabbed; something else uses it)</span>'}</div>`).join("")}
  </div></div><br><div class="card"><div class="head"><div class="name" style="color:var(--gold2)">Activity</div></div><div class="body log">
    ${S.log.length ? S.log.map(l => `<div><span class="t">${new Date(l.t * 1000).toLocaleTimeString()}</span>${esc(l.msg)}</div>`).join("") : '<div class="hint">Nothing yet.</div>'}</div></div>`;
}

// ---------- overlay (the KEEP/MID/JUNK toast): drag its box on a model of the screen
let ovDrag = null, ovTmp = {};
const OV_W = 640;
function ovModel() {
  const O = S.overlay, mons = O.monitors || [], i = Math.min(+(localStorage.getItem("ovMon") || -1), mons.length - 1);
  const m = mons[i] || mons.find(x => x.primary) || mons[0] || { w: 1920, h: 1080 };
  const c = Object.assign({}, O.conf, ovTmp), base = O.size || [400, 80], k = OV_W / m.w;
  const tw = base[0] * c.scale, th = base[1] * c.scale, M = O.margin;
  return { m, c, k, tw, th, M, left: (M + c.x * Math.max(0, m.w - tw - 2 * M)) * k, top: (M + c.y * Math.max(0, m.h - th - 2 * M)) * k };
}
function ovPlace() {
  const box = $("#ovbox"); if (!box) return;
  const v = ovModel();
  Object.assign(box.style, { left: v.left + "px", top: v.top + "px", width: v.tw * v.k + "px", height: v.th * v.k + "px", fontSize: (v.c.scale * v.k * 13 * 1.333) + "px" });
  const sz = $("#ov-scale-v"), sc = $("#ov-secs-v");
  if (sz) sz.textContent = Math.round(v.c.scale * 100) + "%";
  if (sc) sc.textContent = v.c.secs + " s";
}
function renderOverlay() {
  const v = ovModel(), O = S.overlay, mons = O.monitors || [];
  const shot = S.items.find(e => e.kind === "shot" && e.base === `${v.m.w}x${v.m.h}`);
  return `<div class="card ovcard"><div class="head"><div class="name" style="color:var(--gold2)">Price overlay</div></div><div class="body">
    <p class="hint">Drag the box to where the KEEP / MID / JUNK popup should appear. It shows on the monitor under your mouse (PoE's), so a test from here appears on this monitor.
    ${shot ? "Background is your latest screenshot of that screen." : "Take a 📷 screenshot in game to see it here as the background."}</p>
    ${mons.length > 1 ? `<label>Screen <select data-ovmon>${mons.map((m, i) => `<option value="${i}" ${m === v.m ? "selected" : ""}>${esc(m.name)} · ${m.w}×${m.h}${m.primary ? " (primary)" : ""}</option>`).join("")}</select></label>` : ""}
    <div class="ovscreen" style="width:${OV_W}px;height:${v.m.h * v.k}px;${shot ? `background-image:url('/shots/${shot.id}.png')` : ""}">
      <div id="ovbox" class="ovbox" title="Drag me"><b>KEEP</b><span><i>Headhunter</i><small>312.0c (2.10 div) · poe.ninja</small></span></div>
    </div>
    <div class="ovctl">
      <label>Size <input type="range" data-ov="scale" min="0.5" max="2.5" step="0.05" value="${v.c.scale}"> <span id="ov-scale-v"></span></label>
      <label>Stays for <input type="range" data-ov="secs" min="1" max="15" step="0.5" value="${v.c.secs}"> <span id="ov-secs-v"></span></label>
      <button data-ovtest>Show test popup</button>
      <button data-ovreset>Reset (top-right, 100%, 5 s)</button>
    </div>
  </div></div>`;
}

function render() {
  if (ovDrag) return;
  // keep typed text + focus across re-renders
  const typed = {}; document.querySelectorAll("[data-q]").forEach(i => { const k = i.closest("[data-id],[data-card]"); if (k && i.value) typed[k.dataset.id || k.dataset.card] = i.value; });
  const focusKey = document.activeElement?.matches?.("[data-q]") ? (document.activeElement.closest("[data-id],[data-card]")?.dataset.id || document.activeElement.closest("[data-card]")?.dataset.card) : null;
  const open = new Set([...document.querySelectorAll(".gear details[open] summary .name")].map(n => n.textContent));
  const y = window.scrollY;
  const kept = {}; document.querySelectorAll("[data-keep]").forEach(i => kept[i.dataset.keep] = i.value);
  const keptFocus = document.activeElement?.dataset?.keep;

  const F = Object.assign({ claude: true, chars: true, location: true }, S.features || {});
  document.body.classList.toggle("no-claude", !F.claude); document.body.classList.toggle("no-chars", !F.chars); document.body.classList.toggle("no-loc", !F.location);
  if ((tab === "board" && !F.claude) || (tab === "chars" && !F.chars)) tab = "items";
  $("#capture").classList.toggle("on", S.capture);
  $("#capture-label").textContent = S.capture ? "Capturing — Ctrl+C items" : "Capture off";
  $("#n-items").textContent = S.items.length; { const f = S.filter || {}, n = (f.rules || []).filter(r => r.state === "suggested").length, el = $("#n-filter"); if (el) { el.textContent = n ? n + " new" : (f.dirty ? "!" : ""); el.style.display = (n || f.dirty) ? "" : "none"; } } $("#n-board").textContent = S.board.length;
  $("#busy").textContent = Object.values(S.busy).map(b => b + "…").join("  ");
  const hk = S.hotkeys; $("#hotkeys").innerHTML = [["toggle", "capture"], ["run", "new run"], ["shot", "screenshot"], ["ask", "ask Claude"]].filter(([k]) => hk[k]).map(([k, l]) => `<kbd>${esc(key(hk[k]))}</kbd> ${l}`).join(" · ");
  document.querySelectorAll("nav button").forEach(b => b.classList.toggle("active", b.dataset.tab === tab));
  $("#main").innerHTML = ({ items: renderItems, board: renderBoard, chars: renderChars, filter: renderFilter, overlay: renderOverlay, log: renderLog }[tab] || renderItems)();
  if (tab === "overlay") ovPlace();

  document.querySelectorAll("[data-q]").forEach(i => { const k = i.closest("[data-id],[data-card]"); const key = k && (k.dataset.id || k.dataset.card); if (typed[key]) i.value = typed[key]; if (key && key === focusKey) i.focus(); });
  document.querySelectorAll(".gear details").forEach(d => { if (open.has(d.querySelector(".name").textContent)) d.open = true; });
  document.querySelectorAll("[data-keep]").forEach(i => { if (kept[i.dataset.keep] != null) i.value = kept[i.dataset.keep]; if (i.dataset.keep === keptFocus) i.focus(); });
  window.scrollTo(0, y);
  if (tab === "items") setTimeout(() => { S.items.forEach(e => seen.add(e.id)); localStorage.setItem("seen", JSON.stringify([...seen].slice(-500))); }, 4000);
}

async function poll(force) {
  try {
    const v = await (await fetch("/api/version")).json();
    if (window.__w == null) window.__w = v.w; else if (v.w !== window.__w) { location.reload(); return; }
    const key = v.v + ":" + v.b;
    if (force || key !== lastV) { lastV = key; S = await (await fetch("/api/state")).json(); render(); }
  } catch (e) { /* server restarting */ }
}

// ---------- events
document.addEventListener("click", ev => {
  const t = ev.target, card = t.closest("[data-id]"), bcard = t.closest("[data-card]");
  if (t.closest("nav button")) { tab = t.closest("nav button").dataset.tab; localStorage.setItem("tab", tab); render(); return; }
  if (t.closest("#capture")) return post("/api/capture", { on: !S.capture });
  if (t.closest("#shot")) return post("/api/shot");
  if (t.matches("[data-zoom]")) { $("#lightbox img").src = t.src; $("#lightbox").style.display = "flex"; return; }
  if (t.closest("#lightbox")) { $("#lightbox").style.display = "none"; return; }
  if (t.closest("[data-ask]") && card) return post("/api/ask", { id: card.dataset.id, question: ($("[data-q]", card) || {}).value || "" }).then(() => { $("[data-q]", card) && ($("[data-q]", card).value = ""); });
  if (t.matches("[data-price]") && card) return post("/api/price", { id: card.dataset.id });
  if (t.matches("[data-copy]") && card) { const e = S.items.find(x => x.id === card.dataset.id); navigator.clipboard?.writeText(e.text); return; }
  if (t.matches("[data-del]") && card) return post("/api/delete", { id: card.dataset.id });
  if (t.matches("[data-delcard]") && bcard) return post("/api/board/delete", { id: bcard.dataset.card });
  if (t.matches("[data-reply]") && bcard) { const c = S.board.find(x => x.id === bcard.dataset.card), q = $("[data-q]", bcard).value.trim(); if (!q) return; return post("/api/ask", { text: `[companion] About your board card "${c.title}" (data/companion/board/${c.id}.json): ${q}` }); }
  if (t.dataset.refresh) return post("/api/refresh", { who: t.dataset.refresh });
  if (t.closest("[data-pin]") && card) { const e = S.items.find(x => x.id === card.dataset.id); return post("/api/item/pin", { id: card.dataset.id, on: !e.pinned }); }
  if (t.closest("[data-hideitem]") && card) return post("/api/filter", { op: "hide_item", item: card.dataset.id });
  if (t.closest("[data-clearitems]")) { const del = S.items.filter(e => !e.pinned);
    if (!del.length || !confirm(`Delete ${del.length} item(s) that aren't 📌 kept? This can't be undone.`)) return;
    return Promise.all(del.map(e => fetch("/api/delete", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: e.id }) })))
      .then(() => post("/api/session/new")); }
  if (t.closest("[data-qty]") && card) { const e = S.items.find(x => x.id === card.dataset.id); return post("/api/item/qty", { id: e.id, qty: (e.qty || 1) + +t.closest("[data-qty]").dataset.qty }); }
  if (t.closest("[data-newrun]")) return post("/api/run/new", { toast: true });
  if (t.closest("[data-newsession]")) { if (confirm("Start a new loot session? Items not 📌 kept are archived (kept on disk, removed from this page).")) return post("/api/session/new"); return; }
  if (t.closest("[data-sellcheck]")) return post("/api/ask", { text: `[companion] Loot check: review this loot session's items (data/companion/items/*.json with "session": "${S.session.id}"; item text in the .txt files). Post ONE board card: what to sell (with price), what to vendor, what to keep for our characters. Then suggest loot-filter rules for junk he keeps copying (tools/filter_build.py add ... --suggest).` });
  if (t.closest("[data-view]")) { itemView = itemView === "list" ? "cards" : "list"; localStorage.setItem("itemView", itemView); render(); return; }
  const rr = t.closest("[data-rule]"), rid = rr && rr.dataset.rule, rule = rid && (S.filter.rules || []).find(x => x.id === rid);
  if (rule && t.matches("[data-rtoggle]")) return post("/api/filter", { op: "state", id: rid, state: t.checked ? "on" : "off" });
  if (rule && t.closest("[data-racc]")) return post("/api/filter", { op: "state", id: rid, state: "on" });
  if (rule && t.closest("[data-rdel]")) { if (rule.state === "suggested" || confirm("Delete this rule?")) return post("/api/filter", { op: "delete", id: rid }); return; }
  if (draft && t.closest(".redit")) {   // visual editor controls
    const rm = t.closest("[data-drm]"), rar = t.closest("[data-drar]"), add = t.closest("[data-daddbtn]");
    if (rm) { const [k, i] = rm.dataset.drm.split(":"); draft[k].splice(+i, 1); render(); return; }
    if (rar) { const v = rar.dataset.drar; draft.rar = draft.rar.includes(v) ? draft.rar.filter(x => x !== v) : draft.rar.concat(v); render(); return; }
    if (add) { draftAdd(add.dataset.daddbtn); return; }
    if (t.closest("[data-dsave]")) return saveDraft();
    if (t.closest("[data-dcancel]")) { editRule = null; draft = null; render(); return; }
    return;
  }
  if (t.closest("[data-sreset]")) { const k = t.closest("[data-sreset]").dataset.sreset, L = META.ladders.find(l => l.key === k); delete sliderTmp[k]; return post("/api/filter", { op: "tiers", cat: k, cut: followCut(L), default: followCut(L) }); }
  if (t.closest("[data-stackall]") || t.closest("[data-stackclear]")) {
    const clear = !!t.closest("[data-stackclear]"), n = clear ? "" : (($('[data-keep="stackall"]') || {}).value || "5");
    const names = [...document.querySelectorAll("[data-stackname]")].map(i => i.dataset.stackname);
    const send = b => fetch("/api/filter", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });
    return names.reduce((pr, name) => pr.then(() => send({ op: "stack", name, min: n })), Promise.resolve()).then(() => poll(true));
  }
  if (t.closest("[data-stoggle]")) { const k = t.closest("[data-stoggle]").dataset.stoggle, o = new Set(JSON.parse(localStorage.getItem("sopen") || "[]"));
    o.has(k) ? o.delete(k) : o.add(k); localStorage.setItem("sopen", JSON.stringify([...o])); render(); return; }
  if (t.closest("[data-newrule]")) { const k = t.closest("[data-newrule]").dataset.newrule; openEditor("new-" + k, { kind: k, conds: [], note: "" }); return; }
  if (rule && rule.kind !== "copy" && !t.closest("input, button, label, select, textarea, summary, a")) {
    if (editRule === rid) { editRule = null; draft = null; render(); } else openEditor(rid, rule);
    return;
  }
  if (t.closest("[data-fbuild]")) return post("/api/filter/build");
  if (t.closest("[data-ovtest]")) return post("/api/overlay", { test: true });
  if (t.closest("[data-ovreset]")) { ovTmp = {}; return post("/api/overlay/reset"); }
  if (t.closest("[data-loc]")) { locFilter = t.closest("[data-loc]").dataset.loc; localStorage.setItem("locFilter", locFilter); render(); return; }
  if (t.matches("[data-wick]") && card) return post("/api/wickerman", { id: card.dataset.id, who: t.dataset.wick });
  if (t.closest("[data-togglegem]")) { const b = t.closest("[data-togglegem]"); return post("/api/skill_toggle", { who: b.dataset.who, gem: b.dataset.togglegem, on: b.dataset.on !== "1" }); }
  if (t.dataset.recalc) return post("/api/recalc", { who: t.dataset.recalc });
  if (t.dataset.askchar) { const c = S.chars[t.dataset.askchar]; return post("/api/ask", { text: `[companion] Look at ${c.char}'s current gear and PoB stats (data/${c.char}_summary.md, data/companion/stats_${c.char}.json) and post your top 3 cheapest upgrades to the board.` }); }
});
document.addEventListener("toggle", ev => { if (ev.target.matches?.("details.resv")) localStorage.setItem("resvOpen", ev.target.open ? "1" : "0"); }, true);
document.addEventListener("input", ev => {
  if (ev.target.matches("[data-strict]")) { ev.target.style.setProperty("--pct", (+ev.target.value + 2) / 5 * 100 + "%"); return; }
  if (ev.target.matches("[data-slider]")) {   // live preview of just this card, without re-rendering (keeps the drag going)
    const L = META.ladders.find(l => l.key === ev.target.dataset.slider); sliderTmp[L.key] = L.steps[+ev.target.value].tier;
    const tmp = document.createElement("div"); tmp.innerHTML = renderSliders(S.filter);
    const fresh = tmp.querySelector(`[data-scard="${L.key}"]`), card = $(`[data-scard="${L.key}"]`);
    if (fresh && card) { for (const sel of [".shead", ".sticks", ".sprev"]) { const a = $(sel, card), b = $(sel, fresh); if (a && b) a.innerHTML = b.innerHTML; }
      card.className = fresh.className; ev.target.style.setProperty("--pct", fresh.querySelector("[data-slider]").style.getPropertyValue("--pct")); }
    return; }
  if (ev.target.matches("[data-ov]")) { ovTmp[ev.target.dataset.ov] = +ev.target.value; ovPlace(); return; }
  if (ev.target.matches("[data-fsearch]")) render();
  if (draft && ev.target.matches("[data-dnote]")) draft.note = ev.target.value;
  if (draft && ev.target.matches("[data-dstackn]")) draft.stackN = ev.target.value;
  // picking a suggestion from the list adds it straight away
  if (draft && ev.target.matches("[data-dadd]") && (!ev.inputType || ev.inputType === "insertReplacementText") && ev.target.value) draftAdd(ev.target.dataset.dadd);
});
document.addEventListener("change", ev => {
  if (ev.target.matches("[data-league]")) { let l = ev.target.value; if (l === "__other") l = (prompt("League name exactly as on poe.ninja (e.g. Hardcore Covens):", S.league) || "").trim(); if (l && l !== S.league) post("/api/settings", { league: l }); else render(); return; }
  if (ev.target.matches("[data-sort]")) { itemSort = ev.target.value; localStorage.setItem("itemSort", itemSort); render(); }
  if (ev.target.matches("[data-ov]")) { const k = ev.target.dataset.ov, val = +ev.target.value; post("/api/overlay", { [k]: val, test: true }).then(() => { delete ovTmp[k]; }); }
  if (ev.target.matches("[data-ovmon]")) { localStorage.setItem("ovMon", ev.target.value); render(); }
  if (ev.target.matches("[data-fbase]")) post("/api/filter", { op: "config", base: ev.target.value });
  if (ev.target.matches("[data-slider]")) { const L = META.ladders.find(l => l.key === ev.target.dataset.slider), cut = L.steps[+ev.target.value].tier;
    post("/api/filter", { op: "tiers", cat: L.key, cut, default: followCut(L) }).then(() => { delete sliderTmp[L.key]; }); }
  if (ev.target.matches("[data-stackname]")) post("/api/filter", { op: "stack", name: ev.target.dataset.stackname, min: ev.target.value });
  if (ev.target.matches("[data-strict]")) post("/api/filter", { op: "strictness", value: +ev.target.value });
  if (draft && ev.target.matches("[data-dstack]")) { draft.stack = ev.target.value; render(); }
  if (draft && ev.target.matches("[data-dstyle]")) { draft.style_from = ev.target.value; render(); }
  if (draft && ev.target.matches("[data-dstackn]")) { draft.stackN = ev.target.value; render(); }
});
document.addEventListener("keydown", ev => {
  if (draft && ev.key === "Enter" && ev.target.matches("[data-dadd]")) { ev.preventDefault(); draftAdd(ev.target.dataset.dadd); return; }
  if (ev.key === "Enter" && ev.target.matches("[data-q]")) { const c = ev.target.closest("[data-id],[data-card]"); $(c.dataset.id ? "[data-ask]" : "[data-reply]", c)?.click(); }
  if (ev.key === "Escape") $("#lightbox").style.display = "none";
});
document.addEventListener("pointerdown", ev => {
  const box = ev.target.closest("#ovbox"); if (!box) return;
  ev.preventDefault(); box.setPointerCapture(ev.pointerId);
  const r = box.getBoundingClientRect(); ovDrag = { dx: ev.clientX - r.left, dy: ev.clientY - r.top };
});
document.addEventListener("pointermove", ev => {
  if (!ovDrag) return;
  const scr = $(".ovscreen").getBoundingClientRect(), v = ovModel();
  const fx = v.m.w - v.tw - 2 * v.M, fy = v.m.h - v.th - 2 * v.M;
  const px = (ev.clientX - scr.left - ovDrag.dx) / v.k - v.M, py = (ev.clientY - scr.top - ovDrag.dy) / v.k - v.M;
  ovTmp.x = fx > 0 ? Math.max(0, Math.min(1, px / fx)) : 0;
  ovTmp.y = fy > 0 ? Math.max(0, Math.min(1, py / fy)) : 0;
  ovPlace();
});
document.addEventListener("pointerup", () => {
  if (!ovDrag) return;
  ovDrag = null;
  post("/api/overlay", { x: ovTmp.x, y: ovTmp.y, test: true }).then(() => { delete ovTmp.x; delete ovTmp.y; });
});
poll(true); setInterval(poll, 1500);
