"use strict";
// First-run setup (Windows app). Says what it will do before doing it; every search is a button, and shows where it looked.
const Setup = (() => {
  const STEPS = ["welcome", "league", "pob", "filter", "finish"], NAMES = ["Welcome", "League", "Character", "Loot filter", "Finish"];
  let have = "", step = "welcome", reopened = false, pob = null, fil = null, busy = "", err = "", built = "", level = "2-SEMI-STRICT", capture = true;
  const active = () => !!(S && S.setup && (S.setup.needed || reopened));
  const call = (body, label) => { busy = label || "Working…"; err = ""; render();
    return fetch("/api/setup", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(r => r.json())
      .catch(() => ({ ok: false, error: "The app didn't answer." })).then(r => { busy = ""; if (!r.ok) err = r.error || "That didn't work."; return poll(true).then(() => r); }); };
  const looked = r => `<details class="looked" open><summary>Where it looked</summary>${r.looked.map(l => `<div class="${l.found ? "yes" : "no"}">${l.found ? "✓ found" : "– nothing"} <code>${esc(l.path)}</code></div>`).join("")}</details>`;
  const pathRow = (keep, hint, kinds) => `<div class="suin"><input type="text" data-keep="${keep}" placeholder="${esc(hint)}">${kinds.map(([k, l]) => `<button data-su="browse" data-kind="${k}" data-for="${keep}">${l}</button>`).join("")}<button data-su="use" data-for="${keep}">Use this path</button></div>`;
  const levelName = l => l.slice(2).toLowerCase().replace(/(^|-)(\w)/g, (_, a, b) => (a ? " " : "") + b.toUpperCase()).replace("Semi Strict", "Semi-Strict");
  const val = k => (($(`[data-keep="${k}"]`) || {}).value || "").trim();

  const mb = n => `${Math.round(n / 1e6)} MB`;
  const progress = K => `<p><b>Downloading…</b> ${mb(K.job.done)} of ${mb(K.job.size)}</p><progress max="${K.job.size}" value="${K.job.done}"></progress>`;

  const PAGES = {
    welcome: () => `<h2>Welcome to PoE Companion</h2>
      <p>It prices the items you copy in game, keeps track of your map loot and tunes your loot filter. This setup takes about a minute, and <b>it won't search your PC, download prices or capture items until you say so</b>.</p>
      <h4>What it will ask you for</h4>
      <ul><li><b>Your league</b>, so prices are right.</li>
        <li><b>Path of Building</b>, if you have it, to read your character from a build you saved there. If you don't, you can use the app's own calculator.</li>
        <li><b>A loot filter</b> to start from: one you already use, or a free one from NeverSink.</li></ul>
      <h4>What it does on your PC</h4>
      <ul><li>It only reads your Path of Building files and filters. It never changes them. Your tuned filter is written as a separate file, <code>PoE Companion.filter</code>.</li>
        <li>Its own data stays in <code>${esc(S.setup.data_dir)}</code>.</li>
        <li>It goes online for poe.ninja prices, for app updates on GitHub (checked each time it starts), for NeverSink's filter or the calculator if you want them, and for the AI chat if you set that up.</li>
        <li>It never asks for your Path of Exile login, and it doesn't touch the game.</li></ul>`,
    league: () => `<h2>Which league do you play?</h2><p>Used for prices from poe.ninja. You can change it any time on the Items tab.</p>
      <div class="suopts">${[...new Set([...S.leagues, S.league])].map(l => `<button data-su="league" data-v="${esc(l)}" class="${l === S.league ? "primary" : ""}">${l === S.league ? "✓ " : ""}${esc(l)}</button>`).join("")}</div>
      <div class="suin"><input type="text" data-keep="suleague" placeholder="Another league, spelled as on poe.ninja"><button data-su="leagueother">Use this</button></div>`,
    pob: () => { const cs = S.setup.characters, has = p => cs.some(x => x.path === p), c = cs.find(x => x.league && x.league !== S.league), K = S.calc, core = K.files.core;
      const mode = have || (S.setup.pob ? "yes" : K.source === "own" || K.job ? "own" : "");
      const back = `<p><button class="mini" data-su="have" data-v="ask">← Back to the question</button></p>`;
      const paste = `<h4>Paste a PoB code</h4><p>A PoB code is a build as a block of text. You can copy one from your character's page on <a href="https://poe.ninja/poe1/builds" target="_blank">poe.ninja</a>, if it's listed there ("Copy PoB code"), or from Path of Building on any PC (Import/Export Build → Generate → Copy).</p>
        <textarea data-keep="sucode" rows="3" class="sucode" placeholder="Paste the code here" spellcheck="false"></textarea>
        <div class="suin"><input type="text" data-keep="suname" maxlength="60" placeholder="Character name (optional)"><button data-su="code" class="primary">Add this character</button></div>
        <div class="hint">The code is read on your PC and kept in the app's own folder. Nothing is uploaded. It's a snapshot, so paste a new one when your character changes.</div>`;
      const added = cs.length ? `<h4>Added</h4>${cs.map(x => `<p class="suok">✓ <b>${esc(x.name)}</b> level ${esc(x.level)} ${esc(x.klass)}</p>`).join("")}` : "";
      const league = c ? `<p><b>${esc(c.name)}</b> was imported from <b>${esc(c.league)}</b>, but you picked <b>${esc(S.league)}</b>. <button data-su="league" data-v="${esc(c.league)}" data-stay="1">Switch to ${esc(c.league)}</button></p>` : "";
      if (!mode || mode === "ask") return `<h2>Do you have Path of Building?</h2><p>Path of Building (PoB) is a free build planner for PoE. It works out a character's damage and defences. This app uses it to show your gear, stats and passive tree.</p>
        <div class="suopts"><button class="primary" data-su="have" data-v="yes">Yes, I have it</button><button data-su="have" data-v="no">No</button></div>${added}`;
      if (mode === "no") return `<h2>Do you want to install it?</h2>
        <div class="suchoice"><b>Install Path of Building</b><p>Best if you also want to plan builds yourself. You import your character there, and this app follows each time you save.</p>
          <button data-su="getpob">Open the Path of Building website</button> <button data-su="have" data-v="yes">It's installed now</button>
          <div class="hint">Opens <code>https://pathofbuilding.community</code> in your browser. You download and install it yourself.</div></div>
        <div class="suchoice"><b>Use the one for this app</b><p>The same calculator, without its window, and only used by this app. You add your character by pasting a code.</p>
          <button class="primary" data-su="have" data-v="own">Use this one</button><div class="hint">One extra download of ${mb(core.size)}. You can see the details before it starts.</div></div>${back}`;
      if (mode === "own") return `<h2>The built-in calculator</h2>
        ${K.source === "own" ? `<p class="suok">✓ Installed (Path of Building ${esc(K.version)})</p>` : K.job ? progress(K) : `<p>This is the calculator of Path of Building ${esc(K.version)}: free, open source (MIT licence), unchanged.</p>
          <button class="primary" data-su="calcget" data-v="core">Download it (${mb(core.size)})</button>
          <div class="hint">From <code>${esc(K.url)}calc-core.zip</code><br>Unpacked to <code>${esc(K.dir)}</code> (${mb(core.unpacked)}). It only runs when a character is calculated, and it doesn't go online.<br>A few timeless jewels need a bigger table (23 to 30 MB each). The app asks before getting one, and only if your build uses it.</div>`}
        ${K.error ? `<p class="warn">${esc(K.error)}</p>` : ""}${paste}${added}${league}${back}`;
      return `<h2>Your character</h2><p>The app reads your gear, stats and passive tree from a build saved in Path of Building, and reads the file again each time you save it. It doesn't contact pathofexile.com.</p>
      <div class="suopts"><button class="${pob ? "" : "primary"}" data-su="scanpob">Look for it for me</button></div>
      <div class="hint">Checks the usual install folders, Windows' list of installed programs, and <code>Documents\\Path of Building</code>. The pictures on the passive tree also come from your PoB folder.</div>
      <p class="or">or give the path yourself:</p>${pathRow("supob", "Path of Building folder, Builds folder or a build file", [["folder", "Browse…"]])}
      ${pob ? `${looked(pob)}
        ${pob.builds.length ? `<h4>Which builds are your characters? <small class="hint">Pick one or more.</small></h4><div class="sulist">${pob.builds.map(b => `<button data-su="char" data-v="${esc(b.path)}" class="${has(b.path) ? "primary" : ""}">${has(b.path) ? "✓ " : ""}<b>${esc(b.name)}</b> <small>Level ${esc(b.level)} ${esc(b.klass)}${b.league ? " · " + esc(b.league) : ""} · saved ${ago(b.time)}</small></button>`).join("")}</div>`
        : `<p><b>${pob.install ? "Path of Building is installed" : pob.builds_dir ? "The Builds folder is there" : "Path of Building wasn't found"}</b>${pob.install || pob.builds_dir ? ", but there are no saved builds yet. In PoB: <b>Import/Export Build</b> → import your character → <b>Save</b>. Then look again." : `. Give its path above, or <button class="mini" data-su="have" data-v="no">see the other options</button>`}</p>`}` : ""}
      ${added}${league}<details class="supaste" data-sec="supaste" ${secState.supaste ? "open" : ""}><summary>Or paste a PoB code</summary>${paste}</details>${back}`; },
    filter: () => `<h2>Your loot filter</h2><p>The app starts from a filter and adds your changes on top. The original stays as it is.</p>
      ${S.setup.filter ? `<p class="suok">✓ Starting from <b>${esc(S.setup.filter)}</b></p>` : ""}
      <h4>I already have a filter</h4>
      <div class="suopts"><button class="${fil || S.setup.filter ? "" : "primary"}" data-su="scanfilters">Look for it for me</button></div>
      <div class="hint">Lists the filters in <code>${esc(S.setup.poe_dir)}</code> and its <code>OnlineFilters</code> folder.</div>
      <p class="or">or give the path yourself:</p>${pathRow("sufilter", "A .filter file, or your Path of Exile folder", [["filter", "File…"], ["folder", "Folder…"]])}
      ${fil ? `${looked(fil)}${fil.filters.length ? `<div class="sulist">${fil.filters.map(f => `<button data-su="usefilter" data-v="${esc(f.path)}"><b>${esc(f.name)}</b> <small>${esc(f.kind)} · changed ${ago(f.time)}</small></button>`).join("")}</div>` : `<p><b>No filters found.</b> ${fil.poe_dir_exists ? "You can download one below." : "PoE's folder isn't there either. Start the game once, or give its folder above."}</p>`}` : ""}
      <h4>I don't have one</h4>
      <p>Download one from <a href="${esc(S.setup.neversink_page)}" target="_blank">NeverSink</a>, who makes the most used PoE filters (free, open source). Still in the campaign? Soft or Regular shows more.</p>
      <div class="suin"><select data-sulevel>${S.setup.levels.map(l => `<option value="${esc(l)}" ${l === level ? "selected" : ""}>${esc(levelName(l))}</option>`).join("")}</select><button data-su="neversink" class="${fil && !fil.filters.length && !S.setup.filter ? "primary" : ""}">Download this filter</button></div>
      <div class="hint">One file, about 0.5 MB, from <code>${esc(S.setup.neversink_url)}</code></div>`,
    finish: () => { const cs = S.setup.characters;
      return `<h2>Ready</h2><table class="susum"><tr><td>League</td><td>${esc(S.league)}</td></tr>
        <tr><td>Characters</td><td>${cs.map(c => `${esc(c.name)}, level ${esc(c.level)} ${esc(c.klass)}`).join("<br>") || "not set"}</td></tr><tr><td>Loot filter</td><td>${S.setup.filter ? esc(S.setup.filter) : "not set"}</td></tr></table>
      ${S.setup.filter ? `<h4>Put the filter in the game</h4><p>This writes <code>${esc(S.setup.output)}</code>. An earlier version of that file is backed up first.</p>
        ${built ? `<p class="suok">✓ Written. In PoE: <b>Options → Game → Item Filter</b> → pick <b>PoE Companion</b>.</p>` : `<button data-su="build">Write the filter file</button> <span class="hint">or do it later on the Loot filter tab</span>`}` : ""}
      <h4>Item capture</h4><label class="sucheck"><input type="checkbox" data-sucap ${capture ? "checked" : ""}> <span>When I press <b>Ctrl+C</b> on an item in game, save it here and show its price</span></label>
      <div class="hint">To do this the app watches your clipboard. It only keeps Path of Exile items and ignores everything else. Switch it off any time with the button at the top.</div>
      <div class="hint">With this on, the app downloads the ${esc(S.league)} price lists from poe.ninja when you press Finish (about 40 small files), and again every half hour.</div>`; },
  };
  function html() {
    const i = STEPS.indexOf(step);
    return `<div class="setup card"><div class="sudots">${NAMES.map((n, k) => `<span class="${k === i ? "on" : k < i ? "done" : ""}">${k < i ? "✓ " : ""}${n}</span>`).join("")}</div>
      <div class="subody">${PAGES[step]()}${err ? `<p class="warn">${esc(err)}</p>` : ""}</div>
      <div class="sunav">${i ? `<button data-su="back">← Back</button>` : `<button data-su="skip">${S.setup.needed ? "Skip the setup" : "Close"}</button>`}<span class="spacer"></span>${busy ? `<span class="busy">${esc(busy)}</span>` : ""}
        ${step === "finish" ? `<button class="primary big" data-su="finish">Finish</button>` : `<button class="primary big" data-su="next">${step === "welcome" ? "Start" : (step === "pob" && !S.setup.characters.length) || (step === "filter" && !S.setup.filter) ? "Skip this step →" : "Next →"}</button>`}</div></div>`;
  }
  const go = s => { step = s; err = ""; render(); window.scrollTo(0, 0); };
  const setPob = r => { if (r.looked) { pob = r; if (r.error) err = r.error; } render(); };
  const setFil = r => { if (r.looked) fil = r; built = ""; render(); };
  const done = skipped => call({ op: "finish", capture: skipped ? false : capture, skipped }, "Saving…").then(r => { if (r.ok) { reopened = false; step = "welcome"; render(); } });
  function act(b) {
    const a = b.dataset.su, v = b.dataset.v, i = STEPS.indexOf(step);
    if (a === "next") return go(STEPS[i + 1]); if (a === "back") return go(STEPS[i - 1]);
    if (a === "skip") { if (S.setup.needed) return done(true); reopened = false; return render(); }
    if (a === "finish") return done(false);
    if (a === "league") return call({ op: "league", league: v }, "Saving…").then(() => render());
    if (a === "leagueother") return call({ op: "league", league: val("suleague") }, "Saving…").then(() => render());
    if (a === "have") { have = v; err = ""; render(); return window.scrollTo(0, 0); }
    if (a === "getpob") return call({ op: "open_pob_page" }, "Opening your browser…").then(() => render());
    if (a === "calcget") return call({ op: "calc_get", part: v }, "Starting the download…").then(() => render());
    if (a === "code") return call({ op: "code", code: val("sucode"), name: val("suname") }, "Reading the code…").then(r => { if (r.ok) { charSel = r.who; localStorage.setItem("charSel", r.who);
      for (const k of ["sucode", "suname"]) { const el = $(`[data-keep="${k}"]`); if (el) el.value = ""; } } render(); });
    if (a === "scanpob") return call({ op: "scan_pob" }, "Looking for Path of Building…").then(setPob);
    if (a === "char") { const on = !S.setup.characters.some(x => x.path === v); return call({ op: "character", path: v, on }, "Reading the build…").then(r => { if (r.ok && on) { charSel = r.who; localStorage.setItem("charSel", r.who); } render(); }); }
    if (a === "scanfilters") return call({ op: "scan_filters" }, "Looking for filters…").then(setFil);
    if (a === "usefilter") return call({ op: "check_filter", path: v }, "Checking the filter…").then(setFil);
    if (a === "neversink") return call({ op: "neversink", level }, "Downloading from GitHub…").then(setFil);
    if (a === "build") return call({ op: "build_filter" }, "Writing the filter…").then(r => { built = r.ok ? r.output : ""; render(); });
    if (a === "browse") { const k = b.dataset.for; return call({ op: "browse", kind: b.dataset.kind }, "Waiting for the file window…").then(r => { const el = $(`[data-keep="${k}"]`); if (r.path && el) el.value = r.path; }); }
    if (a === "use") { const k = b.dataset.for, p = val(k); if (!p) { err = "Type or choose a path first."; return render(); }
      return k === "supob" ? call({ op: "check_pob", path: p }, "Checking…").then(setPob) : call({ op: "check_filter", path: p }, "Checking…").then(setFil); }
  }
  document.addEventListener("click", ev => {
    const o = ev.target.closest("[data-setupopen]"); if (o) { reopened = true; built = ""; capture = S.setup.needed ? true : S.capture; return go(o.dataset.setupopen); }
    const b = ev.target.closest("[data-su]"); if (b && !busy) act(b);
  });
  document.addEventListener("change", ev => { if (ev.target.matches("[data-sulevel]")) level = ev.target.value; if (ev.target.matches("[data-sucap]")) capture = ev.target.checked; });
  return { active, html };
})();
