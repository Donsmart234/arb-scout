/* Owner panel. Delivered only inside an owner-verified /api/admin answer, so members never load this code.
   Every action posts to /api/admin/<action>; the server re-checks the Telegram initData hash and the owner id. */
(function () {
  "use strict";
  let A = null, tab = "overview", memQ = "", openMem = null, bAud = "active", bText = "", bPrev = null, booting = false;
  const T = s => esc(noEmoji(s));
  const TABS = [["overview", "Overview"], ["review", "Review"], ["members", "Members"], ["payments", "Payments"],
    ["pricing", "Pricing"], ["referrals", "Referrals"], ["settings", "Settings"], ["sources", "Sources"],
    ["broadcast", "Broadcast"], ["logs", "Logs"]];
  const tsW = s => s ? new Date(s * 1000).toLocaleString("en-GB", {timeZone: "Africa/Lagos", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) : "—";
  const dW = s => s ? new Date(s * 1000).toLocaleDateString("en-GB", {timeZone: "Africa/Lagos", day: "numeric", month: "short", year: "numeric"}) : "—";
  const agoS = s => { if (s == null) return "—"; const m = Math.round(s / 60); return m < 1 ? "just now" : m < 60 ? m + "m ago" : Math.floor(m / 60) + "h " + (m % 60) + "m ago"; };
  const minAge = m => m == null ? "none" : m < 60 ? Math.round(m) + " min" : Math.floor(m / 60) + "h " + Math.round(m % 60) + "m";
  const st = n => Number(n || 0).toLocaleString("en-US") + " Stars";
  const who = m => (m.name ? T(m.name) : "") + (m.user ? (m.name ? " · " : "") + "@" + T(m.user) : "") || "User " + T(m.id || m.user_id);
  const chip = (cls, txt) => `<span class="chp ${cls}">${txt}</span>`;

  /* ---------- entry: DEV button (owner only) + terminal intro ---------- */
  function addButton() {
    if (document.getElementById("devBtn")) return;
    const live = document.querySelector("#list .hd .live");
    if (!live) return;
    const wrap = document.createElement("div"); wrap.className = "rgt";
    live.parentNode.insertBefore(wrap, live); wrap.appendChild(live);
    const b = document.createElement("button"); b.id = "devBtn"; b.className = "devb"; b.innerHTML = "<i></i>DEV";
    b.setAttribute("aria-label", "Open the owner panel");
    b.onclick = () => { hap("medium"); enter(); };
    wrap.appendChild(b);
  }

  async function enter() {
    if (booting) return;
    booting = true;
    const fresh = api("/api/admin").then(j => { A = j; }).catch(() => {});
    await intro(fresh);
    booting = false;
    openPanel();
  }

  function intro(fresh) {
    return new Promise(done => {
      const o = A ? A.overview : {};
      const relay = o.relay_age_min == null ? "offline" : minAge(o.relay_age_min) + " old";
      const lines = [
        ["w", "Welcome DEV Reddot"],
        ["", "> auth owner ........... ", "ok"],
        ["", `> loading books [${A ? A.books_total : 0}] ...... `, `ok (${A ? A.books_on : 0} up)`],
        ["", "> relay ................ ", relay],
        ["", "> members active ....... ", String(o.members_active ?? 0)],
        ["", "> review queue: ", String(o.review ?? 0)],
        ["", "> access granted", ""]];
      const el = document.createElement("div"); el.className = "boot"; el.id = "boot";
      el.innerHTML = `<div class="bh">__BRAND__ // OWNER CONSOLE</div><div id="bootOut"></div><div class="skip">TAP TO SKIP</div>`;
      document.body.appendChild(el);
      const out = el.querySelector("#bootOut");
      let finished = false, timers = [];
      const finish = () => {
        if (finished) return; finished = true; timers.forEach(clearTimeout);
        el.classList.add("out");
        Promise.race([fresh, new Promise(r => setTimeout(r, 900))]).then(() => setTimeout(() => { el.remove(); done(); }, 300));
      };
      el.onclick = () => { hap("light"); finish(); };
      if (matchMedia("(prefers-reduced-motion: reduce)").matches) {
        out.innerHTML = lines.map(l => `<div class="bl ${l[0]}">${esc(l[1])}<span class="ok">${esc(l[2] || "")}</span></div>`).join("");
        timers.push(setTimeout(finish, 1200)); return;
      }
      let t = 0;
      const cur = '<span class="cur"></span>';
      lines.forEach((l, i) => {
        const speed = i === 0 ? 38 : 9;
        timers.push(setTimeout(() => {
          const d = document.createElement("div"); d.className = "bl " + l[0]; out.appendChild(d);
          out.querySelectorAll(".cur").forEach(c => c.remove());
          [...l[1]].forEach((ch, k) => timers.push(setTimeout(() => {
            d.innerHTML = esc(l[1].slice(0, k + 1)).replace(/(\.{3,})/g, '<span class="d">$1</span>') + cur;
          }, k * speed)));
          timers.push(setTimeout(() => {
            d.innerHTML = esc(l[1]).replace(/(\.{3,})/g, '<span class="d">$1</span>') + `<span class="ok">${esc(l[2] || "")}</span>` + (i === lines.length - 1 ? cur : "");
          }, l[1].length * speed + 60));
        }, t));
        t += l[1].length * speed + (i === 0 ? 260 : 150);
      });
      timers.push(setTimeout(finish, Math.max(2600, Math.min(t + 450, 3400))));
    });
  }

  /* ---------- panel ---------- */
  function shell() {
    let ax = document.getElementById("ax");
    if (ax) return ax;
    ax = document.createElement("div"); ax.id = "ax"; ax.className = "ax";
    ax.innerHTML = `<div class="ax-in"><div class="ax-hd"><div class="wm">__BRAND__<i>DEV CONSOLE · OWNER ONLY</i></div>
      <button class="ax-x" id="axClose">Close</button></div><div class="ax-tabs" id="axTabs"></div><div id="axBody"></div></div>`;
    document.body.appendChild(ax);
    ax.querySelector("#axClose").onclick = closePanel;
    return ax;
  }
  function openPanel() {
    shell().classList.add("on"); document.body.style.overflow = "hidden";
    if (tg) tg.BackButton.show();
    render();
  }
  function closePanel() {
    const ax = document.getElementById("ax"); if (ax) ax.classList.remove("on");
    document.body.style.overflow = "";
    if (tg && !openN) tg.BackButton.hide();
  }
  if (tg) tg.BackButton.onClick(() => { const ax = document.getElementById("ax"); if (ax && ax.classList.contains("on")) closePanel(); });

  async function act(action, body, okMsg) {
    try {
      const j = await api("/api/admin/" + action, body || {});
      if (j.admin) A = j;
      toast(okMsg || j.msg || "Done"); hap("ok"); render();
      return j;
    } catch (e) { toast(e.message === "private" ? "Owner only" : "Not done: " + e.message); hap("error"); return null; }
  }

  function form(title, sub, fields, okLabel) {
    return new Promise(res => {
      const s = document.createElement("div"); s.className = "md-sheet";
      s.innerHTML = `<div class="pane"><div class="grab"></div><h3>${esc(title)}</h3><p>${esc(sub || "")}</p>
        ${fields.map((f, i) => `${f.presets ? `<div class="pre">${f.presets.map(p => `<button data-i="${i}" data-v="${p}">${p}</button>`).join("")}</div>` : ""}
          <div class="fld"><label>${esc(f.label)}</label>${f.area ? `<textarea data-k="${f.k}" placeholder="${esc(f.ph || "")}">${esc(f.v ?? "")}</textarea>`
          : `<input data-k="${f.k}" value="${esc(f.v ?? "")}" placeholder="${esc(f.ph || "")}" inputmode="${f.num ? "decimal" : "text"}" autocomplete="off">`}</div>`).join("")}
        <div class="row2"><button class="btn" data-x>Cancel</button><button class="btn pri" data-ok>${esc(okLabel || "Save")}</button></div></div>`;
      document.body.appendChild(s);
      const close = v => { s.remove(); res(v); };
      s.querySelectorAll(".pre button").forEach(b => b.onclick = () => { s.querySelectorAll("input")[+b.dataset.i].value = b.dataset.v; hap(); });
      s.querySelector("[data-x]").onclick = () => close(null);
      s.onclick = e => { if (e.target === s) close(null); };
      s.querySelector("[data-ok]").onclick = () => { const v = {}; s.querySelectorAll("[data-k]").forEach(i => v[i.dataset.k] = i.value.trim()); close(v); };
      const first = s.querySelector("input,textarea"); if (first) setTimeout(() => first.focus(), 250);
    });
  }

  function render() {
    if (!A) return;
    const o = A.overview;
    const badgeN = {review: o.review, referrals: o.withdrawals || 0};
    const tabs = document.getElementById("axTabs");
    tabs.innerHTML = TABS.map(([k, l]) => `<button data-t="${k}" class="${k === tab ? "on" : ""}">${l}${badgeN[k] ? `<b>${badgeN[k]}</b>` : ""}</button>`).join("");
    tabs.querySelectorAll("button").forEach(b => b.onclick = () => { tab = b.dataset.t; hap(); render(); document.getElementById("ax").scrollTop = 0; });
    const on = tabs.querySelector(".on"); if (on && on.scrollIntoView) on.scrollIntoView({inline: "center", block: "nearest"});
    const body = document.getElementById("axBody");
    body.innerHTML = ({overview, review, members, payments, pricing, referrals, settings, sources, broadcast, logs})[tab]();
    (WIRE[tab] || (() => {}))(body);
  }

  /* 1. overview */
  function overview() {
    const o = A.overview, ls = o.last_scan || {};
    const k = (l, v, sub, go, cls) => `<button class="kt ${cls || ""}" ${go ? `data-go="${go}"` : ""}><small>${l}</small><b class="num">${v}</b>${sub ? `<em>${sub}</em>` : ""}</button>`;
    return `<div class="ax-h">Members</div><div class="kg">
        ${k("Active", o.members_active, "paying now", "members", "hl")}${k("Expired", o.members_expired, o.users + " users known", "members")}</div>
      <div class="ax-h">Revenue · Telegram Stars</div><div class="kg">
        ${k("Today", st(o.revenue.today), "", "payments", "w hl")}${k("7 days", st(o.revenue.d7), "", "payments")}${k("30 days", st(o.revenue.d30), "", "payments")}</div>
      <div class="ax-h">Queue</div><div class="kg">
        ${k("Review queue", o.review, "waiting for you", "review", o.review ? "hl" : "")}${k("Suspect", o.suspects, "held back, edge too high", "review")}
        ${k("Withdrawals", o.withdrawals, "waiting", "referrals")}${k("Relay age", minAge(o.relay_age_min), "phone relay data", "sources")}</div>
      <div class="ax-h">Last scan</div><div class="kg">
        ${k("When", ls.at ? T(ago(ls.at).replace("Scanned ", "")) : "never", ls.seconds ? Math.round(ls.seconds) + " s run" : "", "settings", "w")}
        ${k("Events", ls.events || 0, "", "sources")}${k("Prices", ls.prices || 0, "", "sources")}${k("Deals", ls.deals || 0, "", "review")}${k("Sources up", A.books_on + "/" + A.books_total, "", "sources")}</div>`;
  }

  /* 2. review queue */
  function review() {
    const q = A.queue || [];
    const cards = q.map(d => {
      const legs = (d.legs || []).map(l => `<div class="leg">${badge(l.book)}<div class="lp"><b>${T(l.pick)}</b><small>${T(l.book)}${l.boosted ? " · Boosted" : ""}</small></div>
        <div class="od ${l.boosted ? "bst" : ""}">${l.boosted && l.orig_odds ? `<s>${l.orig_odds.toFixed(2)}</s>` : ""}${Number(l.odds).toFixed(2)}</div>
        <div class="stk">${money(l.currency, l.stake)}<small>${ngn(l.stake_ngn)}</small></div></div>`).join("");
      return `<div class="qc"><div class="qh"><span>#${d.num} · ${T(SPORT[d.sport] || d.sport || "")}${d.tournament ? " · " + T(d.tournament) : ""}</span>${d.fresh ? chip("ok", "Fresh") : chip("st", "Re-check")}</div>
        <div class="qt">${T(d.title)}</div>
        <div class="qm">${d.start ? `<span class="chip">${ico("clock", 11)}${esc(when(d.start))} · ${esc(until(d.start))}</span>` : ""}<span class="chip">Odds ${agoS(d.odds_age_s)}</span><span class="chip">Edge +${Number(d.margin).toFixed(2)}%</span></div>
        <div class="ql">${legs}</div>
        <div class="qf"><span>Stake ${ngn(d.total_ngn)} · worst <b class="${d.worst < 0 ? "loss" : ""}">${signed(d.worst)}</b></span><span class="pill">+${Number(d.worst_pct).toFixed(1)}%</span></div>
        <div class="bts"><button class="btn" data-skip="${d.num}">Skip</button><button class="btn pri" data-pub="${d.num}">Publish</button></div></div>`;
    }).join("");
    const sus = (A.suspects || []).map(s => `<div class="rw"><div class="gr"><b>${T(s.title)}</b><small class="wl">${T(s.reason)}</small>
      <small class="wl">${(s.legs || []).map(l => T(l.book) + " " + T(l.outcome || "") + " @ " + l.odds).join(" · ")}</small></div><div class="vl">+${Number(s.margin).toFixed(1)}%</div></div>`).join("");
    return `<div class="ax-h">Review queue <small>${q.length} waiting</small></div>${cards || `<div class="box"><div class="empt">Nothing waiting. Run a scan from Settings.</div></div>`}
      <div class="ax-h">Suspect <small>read-only</small></div><div class="box">${sus || `<div class="empt">No suspect edges in the last scan.</div>`}</div>`;
  }

  /* 3. members */
  function members() {
    const q = memQ.toLowerCase();
    const list = (A.members_list || []).filter(m => !q || [m.id, m.name, m.user].some(x => String(x || "").toLowerCase().includes(q)));
    const rows = list.slice(0, 150).map(m => `<div class="mem ${openMem === m.id ? "op" : ""}" data-id="${esc(m.id)}">
      <div class="rw"><div class="gr"><b>${who(m)}</b><small>${esc(m.id)}${m.plan ? " · " + T(m.plan) : ""}</small></div>
        <div class="vl">${m.active ? chip("ok", "Active") : m.until ? chip("off", "Expired") : chip("off", "Never paid")}<small>${m.until ? (m.active ? "until " : "ended ") + tsW(m.until) : ""}</small></div></div>
      <div class="md"><div class="kvs"><span>User id</span><b>${esc(m.id)}</b><span>Username</span><b>${m.user ? "@" + T(m.user) : "—"}</b>
        <span>Plan</span><b>${T(m.plan || "—")}</b><span>Expiry</span><b>${m.until ? tsW(m.until) : "—"}</b><span>Joined</span><b>${dW(m.joined)}</b>
        <span>Referrer</span><b>${m.referrer ? esc(m.referrer) : "—"}</b><span>Payments</span><b>${m.payments}</b></div>
        <div class="bts"><button class="bt-s pri" data-grant="${esc(m.id)}">Grant days</button><button class="bt-s" data-ext="${esc(m.id)}">Extend ${/month/i.test(m.plan) ? 30 : 14} d</button>
          <button class="bt-s" data-pay="${esc(m.id)}">Payments</button><button class="bt-s" data-rev="${esc(m.id)}" ${m.active ? "" : "disabled"}>Revoke</button></div>
        <div class="ph" id="ph-${esc(m.id)}"></div></div></div>`).join("");
    return `<div class="ax-h">Members <small>${(A.members_list || []).filter(m => m.active).length} active · ${(A.members_list || []).length} total</small></div>
      <div class="srch"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="color:var(--t3)"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg><input id="memQ" placeholder="Search id, name or @username" value="${esc(memQ)}" autocomplete="off"></div>
      <div class="bts" style="margin:0 0 10px"><button class="btn" id="grantAny">Grant days to a user id</button></div>
      <div class="box">${rows || `<div class="empt">${q ? "No match." : "No users yet."}</div>`}</div>`;
  }
  async function grantFlow(id) {
    const v = await form("Grant days", id ? "Adds days on top of any access left. The member gets a message." : "User id from the Members list.",
      [...(id ? [] : [{k: "id", label: "User id", num: true}]), {k: "days", label: "Days", v: "14", num: true, presets: [7, 14, 30, 90]}], "Grant");
    if (!v) return;
    await act("grant", {user_id: id || v.id, days: v.days});
  }

  /* 4. payments */
  function payments() {
    const p = A.payments || [];
    const rows = p.map(x => `<div class="rw"><div class="gr"><b>${who(x)}</b><small>${T(x.plan)} · ${tsW(x.at)} · ${esc(x.user_id)}</small><small style="font-family:var(--mono)">${esc(x.charge)}</small></div>
      <div class="vl">${st(x.stars)}<small>${x.refunded ? "refunded " + dW(x.refunded) : `<button class="bt-s" data-refund="${esc(x.charge)}" data-amt="${x.stars}">Refund</button>`}</small></div></div>`).join("");
    let usdt = "";
    if (A.pricing.usdt_on) {
      const u = A.usdt_payments || [];
      usdt = `<div class="ax-h">USDT <small>checkout on</small></div><div class="box">${u.map(x => `<div class="rw"><div class="gr"><b>User ${esc(x.user_id)}</b><small>${T(x.plan || "")} · ${T(x.via)} · ${tsW(x.at)}</small>${x.tx ? `<small style="font-family:var(--mono)">${esc(x.tx.slice(0, 18))}…</small>` : ""}</div><div class="vl">${x.usdt ?? "—"} USDT</div></div>`).join("") || `<div class="empt">No USDT payments.</div>`}</div>`;
    }
    const o = A.overview.revenue;
    return `<div class="kg"><div class="kt hl"><small>7 days</small><b>${st(o.d7)}</b></div><div class="kt"><small>30 days</small><b>${st(o.d30)}</b></div></div>
      <div class="ax-h">Telegram Stars payments <small>${p.length}</small></div><div class="box">${rows || `<div class="empt">No Stars payments yet.</div>`}</div>${usdt}`;
  }

  /* 5. pricing */
  function pricing() {
    const P = A.pricing;
    const plans = P.plans.map(p => `<div class="box" style="padding:12px 14px;margin-bottom:10px"><div class="rw" style="padding-top:0"><div class="gr"><b>${T(p.name)}</b><small>${p.days} days · members pay ${st(p.charged)}</small></div>
        <div class="vl">${p.promo_active ? `<small style="text-decoration:line-through">${st(p.price)}</small>${st(p.promo)}` : st(p.price)}</div></div>
      <div class="inl"><div class="fld"><label>List price (Stars)</label><input id="pp-${p.key}" inputmode="numeric" value="${p.price}"></div><button class="bt-s pri" data-price="${p.key}" style="height:44px">Save</button></div>
      <div class="inl" style="margin-top:8px"><div class="fld"><label>Launch price, shown with the list price struck through</label><input id="pr-${p.key}" inputmode="numeric" value="${p.promo ?? ""}" placeholder="none"></div><button class="bt-s" data-promo="${p.key}" style="height:44px">Save</button></div></div>`).join("");
    return `<div class="ax-h">Plans · Telegram Stars</div>${plans}
      <div class="ax-h">Discounts</div><div class="box">
        <div class="rw"><div class="gr"><b>Promo prices</b><small>${P.promo_on ? "A launch price is live" : "No launch price live"}</small></div><button class="bt-s" id="promoOff" ${P.promo_on ? "" : "disabled"}>Turn all off</button></div>
        <div class="rw"><div class="gr"><b>Loyalty discount</b><small>${st(P.loyalty)} off after ${P.loyalty_after || 2} paid periods in a row</small></div><button class="tg ${P.loyalty_on ? "on" : ""}" id="loyTg" aria-label="Loyalty on or off"></button></div>
        <div class="rw"><div class="inl" style="flex:1"><div class="fld"><label>Loyalty amount (Stars)</label><input id="loyAmt" inputmode="numeric" value="${P.loyalty}"></div><button class="bt-s pri" id="loySave" style="height:44px">Save</button></div></div></div>
      <div class="ax-h">USDT checkout</div><div class="box">
        <div class="rw"><div class="gr"><b>USDT (BEP20) instead of Stars</b><small>${P.usdt_on ? "On: members see USDT plans" : "Off: members pay with Telegram Stars only"}</small></div><button class="tg ${P.usdt_on ? "on" : ""}" id="usdtTg" aria-label="USDT on or off"></button></div>
        ${P.usdt ? `<div class="rw"><div class="gr"><b>Address</b><small style="font-family:var(--mono)">${T(P.usdt.address || "not set")}</small>${P.usdt.plans.map(x => `<small>${T(x.label)}</small>`).join("")}</div></div>` : ""}</div>`;
  }

  /* 6. referrals */
  function referrals() {
    const R = A.referrals;
    const wd = R.withdrawals.map(w => `<div class="rw" style="flex-wrap:wrap"><div class="gr"><b>${who(w)}</b><small class="wl">${T(w.details)}</small><small>${tsW(w.at)}${w.approved ? " · approved " + tsW(w.approved) : ""}${w.active ? "" : " · membership lapsed"}</small></div>
      <div class="vl">${ngn(w.ngn)}<small>${w.usd != null ? "$" + Number(w.usd).toFixed(2) : ""}</small></div>
      <div class="bts" style="width:100%;margin-top:4px">${w.approved ? "" : `<button class="bt-s" data-wda="${esc(w.id)}">Approve</button>`}<button class="bt-s pri" data-wdp="${esc(w.id)}" data-amt="${w.ngn}">Mark paid</button><button class="bt-s" data-wdr="${esc(w.id)}">Reject</button></div></div>`).join("");
    const us = R.users.map(u => `<div class="rw"><div class="gr"><b>${who(u)}</b><small>${u.count} referred · earned ${ngn(u.earned)} · paid ${ngn(u.paid)}</small></div><div class="vl">${ngn(u.balance)}<small>balance</small></div></div>`).join("");
    return `<div class="kg"><div class="kt hl"><small>Owed</small><b>${ngn(R.owed)}</b></div><div class="kt"><small>Referred users</small><b>${R.referred}</b><em>${ngn(R.reward)} per paying friend</em></div></div>
      <div class="ax-h">Withdrawal requests <small>${R.withdrawals.length}</small></div><div class="box">${wd || `<div class="empt">No requests waiting.</div>`}</div>
      <div class="ax-h">Referrers</div><div class="box">${us || `<div class="empt">No referrals yet.</div>`}</div>
      <div class="ax-h">Payout history</div><div class="box">${R.log.map(l => `<div class="rw"><div class="gr"><b>User ${esc(l.id)}</b><small>${T(l.how)} · ${tsW(l.at)}</small></div><div class="vl">${ngn(l.ngn)}</div></div>`).join("") || `<div class="empt">No payouts yet.</div>`}</div>`;
  }

  /* 7. settings */
  function settings() {
    const S2 = A.settings;
    return `<div class="ax-h">Scanning</div><div class="box">
        <div class="rw"><div class="inl" style="flex:1"><div class="fld"><label>Minimum margin (%)</label><input id="setMin" inputmode="decimal" value="${S2.min}"></div><button class="bt-s pri" id="saveMin" style="height:44px">Save</button></div></div>
        <div class="rw"><div class="inl" style="flex:1"><div class="fld"><label>Bankroll (NGN)</label><input id="setBank" inputmode="decimal" value="${Math.round(S2.bank)}"></div><button class="bt-s pri" id="saveBank2" style="height:44px">Save</button></div></div>
        <div class="rw"><div class="gr"><b>Odds freshness</b><small class="wl">Prices count as fresh for ${S2.fresh_min} min after they were read. Older plays show Re-check and can't be published; members see them as Expired.</small></div><div class="vl">${S2.fresh_min} min</div></div>
        <div class="rw"><div class="gr"><b>New-deal alerts</b><small>Telegram message to you when a scan finds new deals</small></div><button class="tg ${S2.alerts_on ? "on" : ""}" id="alTg" aria-label="Alerts on or off"></button></div>
        <div class="rw"><div class="gr"><b>Scan now</b><small id="scanState">${S2.scanning ? "A scan is running" : "Last scan " + T(ago(A.last_scan).replace("Scanned ", ""))}</small></div><button class="bt-s pri" id="scanNow">Scan now</button></div>
        <div class="scanlog" id="scanLog"></div></div>
      <div class="ax-h">Books <small>switch a book off to skip it</small></div><div class="box">
        ${S2.books.map(b => `<div class="rw">${badge(b.name)}<div class="gr"><b>${T(b.name)}</b><small>${b.on ? "Scanned" : "Switched off"}</small></div><button class="tg ${b.on ? "on" : ""}" data-book="${esc(b.name)}" aria-label="${esc(b.name)} on or off"></button></div>`).join("") || `<div class="empt">No books loaded.</div>`}</div>`;
  }

  /* 8. sources */
  function sources() {
    const S3 = A.sources, cls = {ok: "ok", stale: "st", blocked: "bl"};
    const rows = S3.books.map(b => `<div class="rw">${badge(b.name)}<div class="gr"><b>${T(b.name)}${b.enabled ? "" : " · off"}</b><small class="wl">${T(b.detail || "")}</small>
      <small>${b.events || 0} events · ${b.prices || 0} prices${b.relay_age_min != null ? " · relay " + minAge(b.relay_age_min) : ""}</small></div>${chip(cls[b.status] || "off", T(b.status))}</div>`).join("");
    const rel = Object.entries(S3.relay || {}).map(([k, v]) => `<div class="rw"><div class="gr"><b>${T(k)}</b><small>${T((S3.relay_errors || {})[k] || "")}</small></div><div class="vl">${minAge(v)}</div></div>`).join("");
    return `<div class="ax-h">Books <small>${A.books_on}/${A.books_total} ok</small></div><div class="box">${rows || `<div class="empt">No scan yet.</div>`}</div>
      <div class="ax-h">Phone relay</div><div class="box">${rel || `<div class="empt">No relay data received.</div>`}</div>
      <div class="ax-h">Stake boosts</div><div class="box"><div class="rw"><div class="gr"><b>stake_boosts</b><small class="wl">${T(S3.stake_boosts)}</small></div></div></div>`;
  }

  /* 9. broadcast: preview, then an explicit "Send to N users" confirm */
  function broadcast() {
    const B = A.broadcast;
    return `<div class="ax-h">Audience</div><div class="seg"><button data-aud="active" class="${bAud === "active" ? "on" : ""}">Active members · ${B.active}</button><button data-aud="all" class="${bAud === "all" ? "on" : ""}">All users · ${B.all}</button></div>
      <div class="fld"><label>Message (plain text, up to ${B.max} characters)</label><textarea id="bTxt" placeholder="Write your announcement">${esc(bText)}</textarea></div>
      <div class="bts"><button class="btn" id="bPrev">Preview</button></div>
      ${bPrev ? `<div class="pvh">Preview · as members will see it in Telegram</div><div class="pv">${esc(bPrev.text)}</div>
        <div class="bts"><button class="btn" id="bEdit">Edit</button><button class="btn pri" id="bSend" ${bPrev.n ? "" : "disabled"}>Send to ${bPrev.n} user${bPrev.n === 1 ? "" : "s"}</button></div>
        <div class="mut" style="font-size:12px;margin:8px 2px 0">Nothing is sent until you press Send and confirm.</div>` : ""}`;
  }

  /* 10. logs */
  function logs() {
    const L = A.logs;
    const a = L.actions.map(x => `<div class="rw lg"><div class="gr"><b>${T(x.action)}${x.ok ? "" : " · failed"}</b><small class="wl">${T(x.detail)}</small></div><div class="vl"><small>${tsW(x.at)}</small><small>${T(x.src)}</small></div></div>`).join("");
    const e = L.errors.map(x => `<div class="rw lg"><div class="gr"><b>${T(x.level)} · ${T(x.src)}</b><small class="wl">${T(x.msg)}</small></div><div class="vl"><small>${tsW(x.at)}</small></div></div>`).join("");
    return `<div class="ax-h">Admin actions <small>last 50</small></div><div class="box">${a || `<div class="empt">No admin actions yet.</div>`}</div>
      <div class="ax-h">Errors and warnings <small>since last restart</small></div><div class="box">${e || `<div class="empt">No errors.</div>`}</div>`;
  }

  const WIRE = {
    overview: b => b.querySelectorAll("[data-go]").forEach(x => x.onclick = () => { tab = x.dataset.go; hap(); render(); }),
    review: b => {
      b.querySelectorAll("[data-pub]").forEach(x => x.onclick = async () => {
        if (!(await ask(`Publish #${x.dataset.pub} to all active members now?`))) return;
        x.disabled = true; await act("review", {num: +x.dataset.pub, action: "publish"});
      });
      b.querySelectorAll("[data-skip]").forEach(x => x.onclick = () => { x.disabled = true; act("review", {num: +x.dataset.skip, action: "skip"}); });
    },
    members: b => {
      const inp = b.querySelector("#memQ");
      inp.oninput = () => { memQ = inp.value; const pos = inp.selectionStart; render(); const n = document.getElementById("memQ"); n.focus(); try { n.setSelectionRange(pos, pos); } catch (e) {} };
      b.querySelector("#grantAny").onclick = () => grantFlow(null);
      b.querySelectorAll(".mem > .rw").forEach(r => r.onclick = () => { const id = r.parentNode.dataset.id; openMem = openMem === id ? null : id; hap(); render(); });
      b.querySelectorAll("[data-grant]").forEach(x => x.onclick = () => grantFlow(x.dataset.grant));
      b.querySelectorAll("[data-ext]").forEach(x => x.onclick = async () => {
        const d = /30/.test(x.textContent) ? 30 : 14;
        if (!(await ask(`Extend user ${x.dataset.ext} by ${d} days?`))) return;
        act("grant", {user_id: x.dataset.ext, days: d});
      });
      b.querySelectorAll("[data-rev]").forEach(x => x.onclick = async () => {
        if (!(await ask(`Revoke access for user ${x.dataset.rev}? Their access ends now.`))) return;
        act("revoke", {user_id: x.dataset.rev});
      });
      b.querySelectorAll("[data-pay]").forEach(x => x.onclick = async () => {
        const el = document.getElementById("ph-" + x.dataset.pay);
        try {
          const j = await api("/api/admin/member_payments", {user_id: x.dataset.pay});
          const rows = j.stars.map(p => `<div class="rw"><div class="gr"><b>${T(p.plan)} · ${st(p.stars)}</b><small>${tsW(p.at)}${p.refunded ? " · refunded" : ""}</small></div></div>`)
            .concat(j.usdt.map(p => `<div class="rw"><div class="gr"><b>${p.usdt ?? "—"} USDT</b><small>${T(p.via)} · ${tsW(p.at)}</small></div></div>`)).join("");
          el.innerHTML = `<div class="pvh">Payment history</div>` + (rows || `<div class="empt">No payments.</div>`);
        } catch (e) { toast("Could not load: " + e.message); }
      });
    },
    payments: b => b.querySelectorAll("[data-refund]").forEach(x => x.onclick = async () => {
      if (!(await ask(`Refund ${x.dataset.amt} Stars? Telegram returns them to the member and the plan's days are removed.`))) return;
      x.disabled = true; act("refund", {charge: x.dataset.refund});
    }),
    pricing: b => {
      b.querySelectorAll("[data-price]").forEach(x => x.onclick = () => act("price", {plan: x.dataset.price, stars: document.getElementById("pp-" + x.dataset.price).value}, "Price saved"));
      b.querySelectorAll("[data-promo]").forEach(x => x.onclick = () => { const v = document.getElementById("pr-" + x.dataset.promo).value.trim(); act("promo", {plan: x.dataset.promo, stars: v || null}, v ? "Launch price saved" : "Launch price off"); });
      b.querySelector("#promoOff").onclick = async () => { if (await ask("Turn every launch price off? Members pay the list price.")) act("promo_off", {}); };
      b.querySelector("#loyTg").onclick = () => act("loyalty", {on: !A.pricing.loyalty_on});
      b.querySelector("#loySave").onclick = () => act("loyalty", {stars: b.querySelector("#loyAmt").value}, "Loyalty saved");
      b.querySelector("#usdtTg").onclick = async () => {
        const on = !A.pricing.usdt_on;
        if (on && !(await ask("Turn USDT checkout on? Members will see USDT (BEP20) plans instead of Stars."))) return;
        act("usdt", {on});
      };
    },
    referrals: b => {
      b.querySelectorAll("[data-wda]").forEach(x => x.onclick = () => act("wd_approve", {user_id: x.dataset.wda}));
      b.querySelectorAll("[data-wdp]").forEach(x => x.onclick = async () => { if (await ask(`Mark ${ngn(+x.dataset.amt)} as paid? Only after you've sent the money.`)) act("wd_paid", {user_id: x.dataset.wdp}); });
      b.querySelectorAll("[data-wdr]").forEach(x => x.onclick = async () => { if (await ask("Reject this withdrawal? The balance stays with the member.")) act("wd_reject", {user_id: x.dataset.wdr}); });
    },
    settings: b => {
      b.querySelector("#saveMin").onclick = () => act("min", {value: b.querySelector("#setMin").value}, "Min margin saved");
      b.querySelector("#saveBank2").onclick = () => act("bank", {value: b.querySelector("#setBank").value}, "Bankroll saved");
      b.querySelector("#alTg").onclick = () => act("alerts", {on: !A.settings.alerts_on});
      b.querySelectorAll("[data-book]").forEach(x => x.onclick = () => act("book", {name: x.dataset.book}));
      b.querySelector("#scanNow").onclick = scanNow;
    },
    broadcast: b => {
      b.querySelectorAll("[data-aud]").forEach(x => x.onclick = () => { bText = b.querySelector("#bTxt").value; bAud = x.dataset.aud; bPrev = null; render(); });
      b.querySelector("#bTxt").oninput = e => { bText = e.target.value; if (bPrev) { bPrev = null; render(); const t = document.getElementById("bTxt"); t.focus(); t.setSelectionRange(t.value.length, t.value.length); } };
      b.querySelector("#bPrev").onclick = async () => {
        bText = b.querySelector("#bTxt").value;
        try { bPrev = await api("/api/admin/broadcast_preview", {text: bText, audience: bAud}); render(); }
        catch (e) { toast(e.message); hap("error"); }
      };
      const ed = b.querySelector("#bEdit"); if (ed) ed.onclick = () => { bPrev = null; render(); };
      const sd = b.querySelector("#bSend"); if (sd) sd.onclick = async () => {
        if (!(await ask(`Send this message to ${bPrev.n} user${bPrev.n === 1 ? "" : "s"} now? This can't be undone.`))) return;
        sd.disabled = true;
        const j = await act("broadcast_send", {text: bPrev.text, audience: bAud, n: bPrev.n, confirm: true});
        if (j) { bPrev = null; bText = ""; render(); }
      };
    },
  };

  async function scanNow() {
    const log = document.getElementById("scanLog"), stt = document.getElementById("scanState");
    log.style.display = "block"; log.textContent = "";
    let next = 0;
    try {
      const j = await api("/api/scan", {});
      j.lines.forEach(l => log.textContent += noEmoji(l.x) + "\n"); next = j.next || 0;
      stt.textContent = "Scanning";
      let fin = j.finished;
      while (!fin) {
        await new Promise(r => setTimeout(r, 900));
        const k = await api("/api/scan/log?since=" + next);
        k.lines.forEach(l => log.textContent += noEmoji(l.x) + "\n"); next = k.next; fin = k.finished;
        log.scrollTop = log.scrollHeight;
      }
      A = await api("/api/admin"); toast("Scan finished"); hap("ok");
      if (tab === "settings") { const keep = log.textContent; render(); const n = document.getElementById("scanLog"); n.style.display = "block"; n.textContent = keep; }
      if (typeof load === "function") load();
    } catch (e) { toast("Scan: " + e.message); hap("error"); }
  }

  window.__ext = function (data) {
    A = data;
    addButton();
    if (TAB === "admin") enter();
  };
})();
