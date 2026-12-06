"use strict";
// Passive tree: drawn on a canvas from /api/tree (static tree) + /api/tree/char (the character's nodes).
// One drawing routine serves the thumbnail and the full-size viewer (#treeview, outside #main so polls don't reset it).
const Tree = (() => {
  let T = null, loading = null, chars = {}, imgs = {}, thumbs = {}, V = null;
  const R = { small: 27, notable: 40, keystone: 58, socket: 36, mastery: 42, start: 70, ascstart: 30 };
  const COL = { on: "#e6c27a", off: "#4a4034", add: "#5fd46a", rem: "#ff5a52" };
  const get = u => fetch(u).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); });

  function load(who, stamp) {
    const c = chars[who]; if (c && c.stamp === stamp && T) return Promise.resolve(c);
    loading = loading || get("/api/tree").then(t => { T = t; return Promise.all([...new Set(Object.values(t.icons).map(i => i.f))].map(f => new Promise(ok => {
      const im = new Image(); im.onload = () => { imgs[f] = im; ok(); }; im.onerror = ok; im.src = "/tree-img/" + f; }))); }).catch(e => { loading = null; throw e; });
    return loading.then(() => get("/api/tree/char?who=" + encodeURIComponent(who))).then(d => {
      d.stamp = stamp; d.set = new Set(d.alloc); return chars[who] = d; });
  }
  // Nodes + edges to draw. mode "main" = the big tree (with clusters), otherwise one ascendancy / bloodline id.
  function scene(c, mode) {
    const nodes = {}, main = mode === "main";
    for (const id in T.nodes) { const n = T.nodes[id]; if (main ? !n.a : n.a === mode) nodes[id] = n; }
    if (main) Object.assign(nodes, c.extra);
    return { nodes, edges: T.edges.concat(main ? c.edges : []).filter(([a, b]) => nodes[a] && nodes[b]) };
  }
  function bounds(sc, ids) {
    let b = [1e9, 1e9, -1e9, -1e9];
    for (const id of ids) { const n = sc.nodes[id]; if (n) b = [Math.min(b[0], n.x), Math.min(b[1], n.y), Math.max(b[2], n.x), Math.max(b[3], n.y)]; }
    return b[0] > b[2] ? [-1000, -1000, 1000, 1000] : b;
  }
  function fit(w, h, b, pad) {
    const k = Math.min(w / (b[2] - b[0] + 2 * pad), h / (b[3] - b[1] + 2 * pad));
    return { k, x: w / 2 - k * (b[0] + b[2]) / 2, y: h / 2 - k * (b[1] + b[3]) / 2 };
  }
  function icon(g, n, on, r) {
    const key = n.k === "mastery" ? (on ? "masteryActiveSelected" : "masteryInactive") : ({ small: "normal", notable: "notable", keystone: "keystone" }[n.k] || "") + (on ? "Active" : "Inactive");
    const sh = T.icons[key], c = sh && sh.c[n.k === "mastery" && on ? n.ia : n.i], im = sh && imgs[sh.f];
    if (!c || !im) return false;
    g.drawImage(im, c[0], c[1], c[2], c[3], n.x - r, n.y - r, 2 * r, 2 * r); return true;
  }
  function draw(g, w, h, dpr, v, sc, c, opt, hover) {
    g.setTransform(dpr, 0, 0, dpr, 0, 0); g.fillStyle = "#0b0a08"; g.fillRect(0, 0, w, h);
    g.setTransform(dpr * v.k, 0, 0, dpr * v.k, dpr * v.x, dpr * v.y);
    const add = new Set((opt && opt.add || []).map(String)), rem = new Set((opt && opt.remove || []).map(String));
    const will = id => (c.set.has(id) && !rem.has(id)) || add.has(id);
    const tone = (a, b) => c.set.has(a) && c.set.has(b) ? (rem.has(a) || rem.has(b) ? "rem" : "on") : (add.has(a) || add.has(b)) && will(a) && will(b) ? "add" : "off";
    const min = px => px / v.k;                                   // never thinner than px on screen
    for (const pass of ["off", "on", "rem", "add"]) {
      g.beginPath(); g.strokeStyle = COL[pass]; g.lineWidth = pass === "off" ? Math.max(8, min(.6)) : Math.max(20, min(2.2));
      for (const [a, b] of sc.edges) {
        if (tone(a, b) !== pass) continue;
        const p = sc.nodes[a], q = sc.nodes[b];
        if (p.g === q.g && p.o === q.o && p.o > 0) {               // same orbit: follow the circle
          const a1 = Math.atan2(p.y - p.cy, p.x - p.cx); let d = Math.atan2(q.y - p.cy, q.x - p.cx) - a1;
          while (d > Math.PI) d -= 2 * Math.PI; while (d < -Math.PI) d += 2 * Math.PI;
          g.moveTo(p.x, p.y); g.arc(p.cx, p.cy, T.radii[p.o], a1, a1 + d, d < 0);
        } else { g.moveTo(p.x, p.y); g.lineTo(q.x, q.y); }
      }
      g.stroke();
    }
    const detail = v.k > .045;
    for (const id in sc.nodes) {
      const n = sc.nodes[id], on = c.set.has(id), t = rem.has(id) && on ? "rem" : add.has(id) && !on ? "add" : on ? "on" : "off";
      const sx = n.x * v.k + v.x, sy = n.y * v.k + v.y; if (sx < -60 || sy < -60 || sx > w + 60 || sy > h + 60) continue;
      if (n.k === "start" && n.c !== c.cls) continue;
      let r = R[n.k]; if (t !== "off") r = Math.max(r, min(n.k === "small" ? 2 : 3.2));
      if (n.k === "mastery") { if (!detail && t === "off") continue; if (!(detail && icon(g, n, on || t === "add", r * 1.3))) dot(g, n, r * .6, COL[t]); if (t === "rem" || t === "add") ring(g, n, r * 1.25, COL[t], 10); continue; }
      const iconOk = detail && (g.save(), g.beginPath(), g.arc(n.x, n.y, r, 0, 7), g.clip(), icon(g, n, t !== "off", r)); if (detail) g.restore();
      if (!iconOk) dot(g, n, n.k === "socket" ? r * .8 : r, t === "off" ? "#2c261f" : COL[t]);
      if (n.k === "socket") { ring(g, n, r, t === "off" ? "#6a5c48" : COL[t], 9); if (t !== "off") dot(g, n, r * .5, "#59a7e8"); }
      else if (detail || t !== "off") ring(g, n, r, COL[t], t === "off" ? 5 : Math.max(8, min(1)));
      if (t === "add" || t === "rem") ring(g, n, r + Math.max(16, min(4)), COL[t], Math.max(10, min(2)));
      if (hover === id) ring(g, n, r + 10, "#fff", min(2));
    }
  }
  const dot = (g, n, r, col) => { g.beginPath(); g.arc(n.x, n.y, r, 0, 7); g.fillStyle = col; g.fill(); };
  const ring = (g, n, r, col, lw) => { g.beginPath(); g.arc(n.x, n.y, r, 0, 7); g.strokeStyle = col; g.lineWidth = lw; g.stroke(); };

  // ---------- thumbnail (cached as an image, so dashboard re-renders are free)
  function thumb(img, who, stamp) {
    const w = img.clientWidth || 480, h = img.clientHeight || 300, key = [who, stamp, w, h].join();
    if (thumbs[who] && thumbs[who].key === key) { img.src = thumbs[who].url; return Promise.resolve(); }
    return load(who, stamp).then(c => {
      const cv = document.createElement("canvas"), sc = scene(c, "main"); cv.width = w * 2; cv.height = h * 2;
      draw(cv.getContext("2d"), w, h, 2, fit(w, h, bounds(sc, c.alloc), 500), sc, c);
      thumbs[who] = { key, url: cv.toDataURL("image/png") };
      const el = document.querySelector(`img[data-treeopen="${CSS.escape(who)}"]`); if (el) el.src = thumbs[who].url;   // the page may have re-rendered meanwhile
    });
  }

  // ---------- full-size viewer
  const box = () => document.getElementById("treeview");
  function open(who, stamp, title, options, opt, mode) {
    load(who, stamp).then(c => {
      V = { c, title, options: options || [], opt: opt || null, mode: mode || "main", hover: null };
      box().style.display = "flex"; document.body.style.overflow = "hidden"; view();
    }).catch(() => alert("The tree data could not be loaded. If the app was just updated, press Restart app."));
  }
  function close() { if (!V) return; V = null; box().style.display = "none"; box().innerHTML = ""; document.body.style.overflow = ""; }
  function view() {
    const c = V.c, o = V.options.find(x => x.id === V.opt), isBlood = T.bloodlines.some(b => b.id === V.mode);
    const btn = (attr, val, on, label) => `<button data-${attr}="${esc(val)}" class="${on ? "primary" : ""}">${label}</button>`;
    box().innerHTML = `<div class="tvbar"><b>${esc(V.title)}</b>
        ${btn("tvmode", "main", V.mode === "main", "Passive tree")}${c.asc ? btn("tvmode", c.asc, V.mode === c.asc, esc(c.asc)) : ""}
        <select data-tvblood><option value="">Bloodlines…</option>${T.bloodlines.map(b => `<option value="${esc(b.id)}" ${b.id === V.mode ? "selected" : ""}>${esc(b.name)}${c.bloodline && c.bloodline.id === b.id ? " (yours)" : ""}</option>`).join("")}</select>
        ${V.mode === "main" && V.options.length ? `<span class="tvsep"></span>${btn("tvopt", "", !o, "Current")}${V.options.map(x => btn("tvopt", x.id, x === o, esc(x.title))).join("")}` : ""}
        <span class="spacer"></span><button data-tvfit>Fit</button><button data-tvclose>✕ Close</button></div>
      <div class="tvwrap"><canvas></canvas><div class="tvtip"></div><div class="tvlegend">${o && V.mode === "main" ? `<span style="color:${COL.add}">● take</span> <span style="color:${COL.rem}">● refund</span> ` : ""}<span style="color:${COL.on}">● allocated</span>
        · scroll to zoom, drag to move, hover a node${isBlood && !(c.bloodline && c.bloodline.id === V.mode) ? " · <b>not taken: preview only</b>" : ""}</div></div>`;
    V.sc = scene(c, V.mode); V.cv = box().querySelector("canvas"); fitView(); paint();
  }
  function fitView() {
    const w = V.cv.clientWidth, h = V.cv.clientHeight, o = V.options.find(x => x.id === V.opt), main = V.mode === "main";
    const ids = o && main ? [...(o.add || []), ...(o.remove || [])].map(String) : main ? V.c.alloc : Object.keys(V.sc.nodes);
    V.v = fit(w, h, bounds(V.sc, ids), main ? 500 : 150);
  }
  function paint() {
    if (!V || V.raf) return;
    V.raf = requestAnimationFrame(() => {
      if (!V) return; V.raf = 0;
      const w = V.cv.clientWidth, h = V.cv.clientHeight, dpr = window.devicePixelRatio || 1;
      if (V.cv.width !== Math.round(w * dpr) || V.cv.height !== Math.round(h * dpr)) { V.cv.width = Math.round(w * dpr); V.cv.height = Math.round(h * dpr); }
      draw(V.cv.getContext("2d"), w, h, dpr, V.v, V.sc, V.c, V.mode === "main" ? V.options.find(x => x.id === V.opt) : null, V.hover);
    });
  }
  function tip(ev) {
    const r = V.cv.getBoundingClientRect(), px = ev.clientX - r.left, py = ev.clientY - r.top, x = (px - V.v.x) / V.v.k, y = (py - V.v.y) / V.v.k;
    let hit = null, best = 1e9;
    for (const id in V.sc.nodes) { const n = V.sc.nodes[id]; if (n.k === "start") continue; const d = Math.hypot(n.x - x, n.y - y); if (d < Math.max(R[n.k], 7 / V.v.k) && d < best) { best = d; hit = id; } }
    if (hit !== V.hover) { V.hover = hit; paint(); }
    const el = box().querySelector(".tvtip"); if (!hit) { el.style.display = "none"; return; }
    const n = V.sc.nodes[hit], stats = V.c.masteries[hit] || n.s;
    el.innerHTML = `<b>${esc(n.n)}</b> <small>${V.c.set.has(hit) ? "allocated" : "not allocated"}</small>${stats.map(s => `<div>${esc(s)}</div>`).join("")}`;
    el.style.display = "block"; el.style.left = Math.min(px + 16, r.width - el.offsetWidth - 8) + "px"; el.style.top = Math.max(4, Math.min(py + 16, r.height - el.offsetHeight - 8)) + "px";
  }
  document.addEventListener("click", ev => {
    if (!V) return; const b = ev.target.closest("#treeview button"); if (!b) return;
    if ("tvclose" in b.dataset) return close();
    if ("tvfit" in b.dataset) { fitView(); return paint(); }
    if ("tvmode" in b.dataset) { V.mode = b.dataset.tvmode; V.hover = null; return view(); }
    if ("tvopt" in b.dataset) { V.opt = b.dataset.tvopt || null; return view(); }
  });
  document.addEventListener("change", ev => { if (V && ev.target.matches("[data-tvblood]")) { V.mode = ev.target.value || "main"; V.hover = null; view(); } });
  document.addEventListener("keydown", ev => { if (ev.key === "Escape") close(); });
  document.addEventListener("wheel", ev => {
    if (!V || ev.target !== V.cv) return; ev.preventDefault();
    const r = V.cv.getBoundingClientRect(), px = ev.clientX - r.left, py = ev.clientY - r.top, k = Math.max(.015, Math.min(1.5, V.v.k * Math.exp(-ev.deltaY * .0015))), f = k / V.v.k;
    V.v = { k, x: px - (px - V.v.x) * f, y: py - (py - V.v.y) * f }; paint();
  }, { passive: false });
  document.addEventListener("pointerdown", ev => { if (V && ev.target === V.cv) { V.drag = [ev.clientX - V.v.x, ev.clientY - V.v.y]; V.cv.setPointerCapture(ev.pointerId); } });
  document.addEventListener("pointermove", ev => { if (!V) return; if (V.drag) { V.v.x = ev.clientX - V.drag[0]; V.v.y = ev.clientY - V.drag[1]; paint(); } else if (ev.target === V.cv) tip(ev); });
  document.addEventListener("pointerup", () => { if (V) V.drag = null; });
  window.addEventListener("resize", () => { if (V) paint(); });
  return { thumb, open };
})();
