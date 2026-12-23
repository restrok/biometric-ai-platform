/* BioRPG – Tactical Athletic RPG HUD PWA Controller (Zero-CDN) */
(() => {
  const athleteId = document.body.dataset.athleteId || "athlete_1";
  let selectedMood = "Strong";
  let deferredPrompt = null;
  let lastLevel = null;
  let sfxEnabled = localStorage.getItem("biorpg_sfx") === "1";
  const coachHistory = [];

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  function toast(msg, ms = 2800) {
    const el = $("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), ms);
  }

  function playChime(levelUp = false) {
    if (!sfxEnabled) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      const notes = levelUp ? [523.25, 659.25, 783.99] : [587.33, 880];
      notes.forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "triangle";
        osc.frequency.value = freq;
        const start = ctx.currentTime + idx * 0.08;
        gain.gain.setValueAtTime(0.06, start);
        gain.gain.exponentialRampToValueAtTime(0.001, start + 0.18);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(start);
        osc.stop(start + 0.2);
      });
    } catch (_err) {}
  }

  function rewardJuice(xp, newLevel) {
    if (navigator.vibrate) navigator.vibrate([15, 30, 15]);
    const leveled = lastLevel != null && newLevel > lastLevel;
    playChime(leveled);
    if (xp > 0) {
      const pop = $("xp-pop");
      pop.textContent = `+${xp} XP`;
      pop.classList.remove("hidden");
      pop.style.animation = "none";
      void pop.offsetWidth;
      pop.style.animation = "";
      clearTimeout(pop._t);
      pop._t = setTimeout(() => pop.classList.add("hidden"), 1150);
    }
    if (leveled) {
      const banner = $("levelup-banner");
      banner.textContent = `▲ LEVEL UP! L${newLevel}`;
      banner.classList.remove("hidden");
      clearTimeout(banner._t);
      banner._t = setTimeout(() => banner.classList.add("hidden"), 3200);
    }
    if (newLevel != null) lastLevel = newLevel;
  }

  function switchTab(tab) {
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("hidden", p.dataset.tab !== tab);
    });
    document.querySelectorAll(".nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tab);
    });
  }

  function renderSparkline(series, color) {
    const vals = series.map((v) => Number(v)).filter((v) => Number.isFinite(v) && v > 0);
    if (vals.length < 2) {
      return { svg: '<div class="row-sub">Insufficient data yet.</div>', meta: "--" };
    }
    const w = 320;
    const h = 64;
    const pad = 6;
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
    const last = vals[vals.length - 1];
    const span = max - min || 1;
    const pts = vals
      .map((v, i) => {
        const x = pad + (i / (vals.length - 1)) * (w - pad * 2);
        const y = h - pad - ((v - min) / span) * (h - pad * 2);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    return {
      svg: `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-label="14-day trend">
        <polyline fill="none" stroke="${color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="${pts}"/>
      </svg>`,
      meta: `MIN ${Math.round(min)} · AVG ${Math.round(avg)} · LAST ${Math.round(last)}`,
    };
  }

  function renderRadar(attrs) {
    const items = [
      ["AER", attrs.aerobic || 0],
      ["PWR", attrs.power || 0],
      ["REC", attrs.recovery || 0],
      ["SLP", attrs.sleep || 0],
      ["DSC", attrs.discipline || 0],
    ];
    const cx = 110;
    const cy = 110;
    const rMax = 76;
    const pt = (idx, ratio) => {
      const angle = -Math.PI / 2 + (idx * 2 * Math.PI) / 5;
      return [cx + Math.cos(angle) * rMax * ratio, cy + Math.sin(angle) * rMax * ratio];
    };
    const rings = [0.33, 0.66, 1.0]
      .map((lv) => {
        const p = items.map((_, i) => pt(i, lv).map((n) => n.toFixed(1)).join(",")).join(" ");
        return `<polygon points="${p}" fill="none" stroke="#222933" stroke-width="1"/>`;
      })
      .join("");
    const axes = items
      .map((_, i) => {
        const [x, y] = pt(i, 1);
        return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="#222933" stroke-width="1"/>`;
      })
      .join("");
    const dataPts = items
      .map(([, v], i) => pt(i, Math.max(0.08, v / 100)).map((n) => n.toFixed(1)).join(","))
      .join(" ");
    const labels = items
      .map(([k, v], i) => {
        const [lx, ly] = pt(i, 1.24);
        return `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" fill="#8b96a6" font-size="10" font-family="monospace" font-weight="700" text-anchor="middle" dominant-baseline="middle">${k} ${v}</text>`;
      })
      .join("");
    $("attr-radar").innerHTML = `<svg viewBox="0 0 220 220" aria-label="Attribute Radar">${rings}${axes}<polygon points="${dataPts}" fill="rgba(200,255,0,0.22)" stroke="#c8ff00" stroke-width="2"/>${labels}</svg>`;
    $("attr-bars").innerHTML = items
      .map(
        ([k, v]) => `<div class="attr-row">
          <span class="attr-label">${k}</span>
          <div class="bar cyan"><span style="width:${v}%"></span></div>
          <span class="attr-num">${v}</span>
        </div>`
      )
      .join("");
  }

  function formatInline(escaped) {
    return escaped
      .replace(/`([^`]+)`/g, '<code class="md-code">$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");
  }

  function renderMarkdown(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const trimmed = lines[i].trim();
      if (!trimmed) { i++; continue; }
      if (/^---+$/.test(trimmed)) { out.push('<hr class="md-hr">'); i++; continue; }
      if (trimmed.startsWith("### ")) { out.push(`<h3 class="md-h3">${formatInline(esc(trimmed.slice(4)))}</h3>`); i++; continue; }
      if (trimmed.startsWith("## ")) { out.push(`<h2 class="md-h2">${formatInline(esc(trimmed.slice(3)))}</h2>`); i++; continue; }
      if (trimmed.startsWith("# ")) { out.push(`<h1 class="md-h1">${formatInline(esc(trimmed.slice(2)))}</h1>`); i++; continue; }
      if (trimmed.startsWith("|") && i + 1 < lines.length && /^\|?[\s:\-|]+\|?$/.test(lines[i + 1].trim()) && lines[i + 1].includes("-")) {
        const parseRow = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => formatInline(esc(c.trim())));
        const headers = parseRow(trimmed);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith("|")) { rows.push(parseRow(lines[i])); i++; }
        out.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
        continue;
      }
      if (/^[-*]\s+/.test(trimmed)) {
        const items = [];
        while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
          items.push(`<li>${formatInline(esc(lines[i].trim().replace(/^[-*]\s+/, "")))}</li>`);
          i++;
        }
        out.push(`<ul class="md-ul">${items.join("")}</ul>`);
        continue;
      }
      out.push(`<p class="md-p">${formatInline(esc(trimmed))}</p>`);
      i++;
    }
    return out.join("");
  }

  function renderDashboard(data, gamify) {
    const g = gamify || data.gamification;
    const physio = Array.isArray(data.daily_physiology) ? data.daily_physiology : [];
    const latest = physio[0] || {};
    const acts = Array.isArray(data.activities) ? data.activities : [];

    if (g) {
      if (lastLevel == null) lastLevel = g.level;
      $("hud-rank").textContent = `LVL ${g.level} · ${g.rank}`;
      $("hud-level").textContent = `L${g.level}`;
      $("hud-xp-total").textContent = `${g.total_xp.toLocaleString()} XP`;
      $("hud-xp-next").textContent = `${g.current_level_xp}/${g.next_level_xp} to L${g.level + 1}`;
      $("hud-xp-bar").style.width = `${Math.round(g.level_progress * 100)}%`;
      $("hud-streak").textContent = `${g.streak.current_streak}d`;
      $("hud-shields").textContent = `${g.streak.freeze_shields}/${g.streak.max_shields}`;

      // Readiness Hero
      if (g.readiness) {
        const r = g.readiness;
        const card = $("readiness-card");
        card.className = "card readiness-card " + (r.status === "PEAK READY" ? "" : r.status === "BASE ONLY" ? "status-base" : "status-recover");
        $("readiness-score").textContent = String(r.score);
        $("readiness-status").textContent = r.status;
        $("false-green-pill").classList.toggle("hidden", !r.false_green_battery);
        $("readiness-headline").textContent = `${r.headline} ${r.recommendation}`;
        $("readiness-signals").innerHTML = (r.signals || [])
          .map((s) => `<span class="signal-chip">${esc(s)}</span>`)
          .join("");
      }

      // Boss Mission
      const bossCard = $("boss-card");
      if (g.boss_mission) {
        const bm = g.boss_mission;
        bossCard.classList.remove("hidden");
        $("boss-title").textContent = bm.title;
        $("boss-days").textContent = bm.days_left != null ? `${bm.days_left} DAYS LEFT` : "ACTIVE";
        $("boss-vo2").textContent = bm.vo2max != null ? `VO2 ${bm.vo2max}` : "VO2 --";
        $("boss-km").textContent = `${bm.weekly_km.toFixed(1)} / ${bm.weekly_km_target.toFixed(0)} km`;
        $("boss-bar").style.width = `${Math.round(bm.progress * 100)}%`;
      } else {
        bossCard.classList.add("hidden");
      }

      // Daily Micro-Missions
      $("daily-missions-list").innerHTML = (g.daily_missions || [])
        .map((m) => {
          let actionHtml = `<span class="mission-sub">+${m.xp_reward} XP</span>`;
          if (m.completed) {
            actionHtml = `<span class="mission-done">✓ DONE</span>`;
          } else if (m.claimable) {
            actionHtml = `<button class="btn btn-volt btn-claim" type="button" data-mission="${esc(m.id)}">CLAIM +${m.xp_reward}</button>`;
          }
          return `<div class="mission-row">
            <div>
              <div class="mission-title">${m.completed ? "✓ " : ""}${esc(m.title)}</div>
              <div class="mission-sub">${esc(m.description)}</div>
            </div>
            ${actionHtml}
          </div>`;
        })
        .join("");
      document.querySelectorAll(".btn-claim").forEach((btn) =>
        btn.addEventListener("click", () => claimMission(btn.dataset.mission))
      );

      // Character Sheet Radar
      if (g.attributes) renderRadar(g.attributes);

      // Weekly Quests
      $("quests-list").innerHTML = (g.quests || [])
        .map(
          (q) => `<div class="quest-item">
            <div class="quest-head">
              <span class="quest-title">${q.completed ? "✓ " : ""}${esc(q.title)}</span>
              <span class="quest-xp">+${q.xp_reward} XP</span>
            </div>
            <div class="quest-desc">${esc(q.description)} (${q.current}/${q.target} ${esc(q.unit)})</div>
            <div class="bar ${q.completed ? "" : "cyan"}"><span style="width:${Math.round(q.progress * 100)}%"></span></div>
          </div>`
        )
        .join("");

      // XP Feed
      $("xp-feed").innerHTML = (g.recent_xp_events || []).slice(0, 8)
        .map(
          (e) => `<div class="row-item">
            <div class="row-main">
              <div class="row-title">${esc(e.label)}</div>
              <div class="row-sub">${esc(e.source)}${e.event_date ? " · " + esc(e.event_date) : ""}</div>
            </div>
            <div class="row-val">+${e.xp}</div>
          </div>`
        )
        .join("") || '<div class="row-sub">Log a workout or check-in to earn XP.</div>';

      // Badges
      $("badge-count").textContent = `${g.badges_unlocked}/${g.badges_total}`;
      $("badge-grid").innerHTML = (g.badges || [])
        .map(
          (b) => `<div class="badge-card ${b.unlocked ? "unlocked" : ""}">
            <div class="badge-name">${b.unlocked ? "★ " : ""}${esc(b.title)}</div>
            <div class="badge-desc">${esc(b.description)}</div>
            <div class="badge-foot">
              <span>${b.unlocked ? "UNLOCKED" : Math.round(b.progress * 100) + "%"}</span>
              <span>+${b.xp_reward} XP</span>
            </div>
          </div>`
        )
        .join("");
    }

    // 4-Tile Readiness Grid (fallback to latest non-null sleep_score if today is still syncing)
    const latestSleepRow = physio.find((r) => r.sleep_score != null) || {};
    $("tile-hrv").textContent = latest.hrv_rmssd != null ? `${Math.round(latest.hrv_rmssd)}` : "--";
    $("tile-hrv-sub").textContent = latest.hrv_status ? `${latest.hrv_status}` : "ms · latest";
    $("tile-sleep").textContent = latestSleepRow.sleep_score != null ? `${Math.round(latestSleepRow.sleep_score)}` : "--";
    $("tile-sleep-sub").textContent = latestSleepRow.date ? `${String(latestSleepRow.date).slice(5)}` : "0–100 index";
    $("tile-rhr").textContent = latest.resting_heart_rate != null ? `${Math.round(latest.resting_heart_rate)}` : "--";
    const acwrVal = data.acwr != null ? Number(data.acwr) : null;
    const acwrEl = $("tile-acwr");
    acwrEl.textContent = acwrVal != null ? acwrVal.toFixed(2) : "--";
    acwrEl.className = "tile-val " + (acwrVal == null ? "" : acwrVal > 1.3 ? "coral" : acwrVal >= 0.8 ? "volt" : "amber");
    $("tile-km").textContent = `${Number(data.weekly_km || 0).toFixed(1)} km / 7d`;

    // Sparklines with MIN / AVG / LAST
    const chrono = [...physio].reverse();
    const hrvSpark = renderSparkline(chrono.map((r) => r.hrv_rmssd), "#00e5ff");
    $("spark-hrv").innerHTML = hrvSpark.svg;
    $("spark-hrv-meta").textContent = hrvSpark.meta;
    const sleepSpark = renderSparkline(chrono.map((r) => r.sleep_score), "#c8ff00");
    $("spark-sleep").innerHTML = sleepSpark.svg;
    $("spark-sleep-meta").textContent = sleepSpark.meta;

    // Tap-to-expand Activities Inspector
    $("activities-list").innerHTML = acts.slice(0, 12)
      .map((a) => {
        const kmNum = a.distance_meters ? Number(a.distance_meters) / 1000 : 0;
        const km = kmNum ? kmNum.toFixed(2) + " km" : "--";
        const dt = String(a.start_time || "").slice(0, 10);
        const hr = a.avg_heart_rate ? `${Math.round(a.avg_heart_rate)} bpm` : "--";
        const maxHr = a.max_heart_rate ? `${Math.round(a.max_heart_rate)} bpm` : "--";
        const paceSec = kmNum > 0 && a.duration_seconds ? Number(a.duration_seconds) / kmNum : 0;
        const pace = paceSec > 0 ? `${Math.floor(paceSec / 60)}:${String(Math.round(paceSec % 60)).padStart(2, "0")}/km` : "--";
        const pwr = a.avg_power ? `${Math.round(a.avg_power)} W` : "--";
        const vo2 = a.vo2max ? `${Number(a.vo2max).toFixed(1)}` : "--";
        const cals = a.calories ? `${Math.round(a.calories)}` : "--";
        const elev = a.elevation_gain != null ? `${Math.round(a.elevation_gain)} m` : "--";
        const xpEst = 50 + Math.min(250, Math.floor(kmNum * 10));
        return `<div class="act-card" data-expand>
          <div class="act-summary">
            <div class="row-main">
              <div class="row-title">${esc(a.activity_name || a.activity_type || "Activity")}</div>
              <div class="row-sub">${esc(dt)} · ${esc(hr)} · +${xpEst} XP</div>
            </div>
            <div class="row-val">${esc(km)}</div>
          </div>
          <div class="act-detail hidden">
            <div><span class="dk">PACE</span><span class="dv">${esc(pace)}</span></div>
            <div><span class="dk">POWER</span><span class="dv">${esc(pwr)}</span></div>
            <div><span class="dk">MAX HR</span><span class="dv">${esc(maxHr)}</span></div>
            <div><span class="dk">VO2 MAX</span><span class="dv">${esc(vo2)}</span></div>
            <div><span class="dk">KCAL</span><span class="dv">${esc(cals)}</span></div>
            <div><span class="dk">ELEV</span><span class="dv">${esc(elev)}</span></div>
          </div>
        </div>`;
      })
      .join("") || '<div class="row-sub">No activities synced yet.</div>';
    document.querySelectorAll(".act-card").forEach((card) =>
      card.addEventListener("click", () => card.querySelector(".act-detail")?.classList.toggle("hidden"))
    );
  }

  async function claimMission(missionId) {
    try {
      const resp = await fetch(`/api/v1/gamification/missions/${encodeURIComponent(missionId)}/claim?user_id=${encodeURIComponent(athleteId)}`, {
        method: "POST",
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        toast(err.detail || "Could not claim mission");
        return;
      }
      const out = await resp.json();
      rewardJuice(out.xp_awarded || 0, out.gamification?.level);
      toast(out.xp_awarded ? `Mission claimed +${out.xp_awarded} XP` : "Already claimed");
      await loadAll(true);
    } catch (_err) {
      toast("Offline — try again later");
    }
  }

  async function loadAll(force = false) {
    try {
      const qs = `user_id=${encodeURIComponent(athleteId)}${force ? "&force=true" : ""}`;
      const dResp = await fetch(`/dashboard/data?${qs}`);
      const data = dResp.ok ? await dResp.json() : {};
      let gamify = data.gamification || null;
      if (!gamify) {
        const gResp = await fetch(`/api/v1/gamification/summary?user_id=${encodeURIComponent(athleteId)}`);
        gamify = gResp.ok ? await gResp.json() : null;
      }
      renderDashboard(data, gamify);
    } catch (_err) {
      toast("Offline — showing cached state");
    }
  }

  async function submitCheckin(ev) {
    ev.preventDefault();
    const fatigue = Number($("checkin-fatigue").value || 3);
    const notes = $("checkin-notes").value.trim();
    try {
      const resp = await fetch(`/api/v1/gamification/checkin?user_id=${encodeURIComponent(athleteId)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ feeling: selectedMood, fatigue_level: fatigue, notes: notes || null }),
      });
      if (!resp.ok) throw new Error("Check-in failed");
      const out = await resp.json();
      $("checkin-modal").classList.add("hidden");
      $("checkin-notes").value = "";
      rewardJuice(25, out.gamification?.level);
      const newly = out.newly_unlocked_badges || [];
      toast(newly.length ? `Unlocked: ${newly.join(", ")}` : "Check-in logged +25 XP");
      await loadAll(true);
    } catch (_err) {
      toast("Could not save check-in");
    }
  }

  async function triggerSync() {
    const syncBtn = $("btn-sync");
    if (syncBtn) syncBtn.disabled = true;
    toast("Sync started...");
    try {
      const startResp = await fetch(`/athletes/${encodeURIComponent(athleteId)}/sync?days_back=7`, {
        method: "POST",
      });
      const startData = startResp.ok ? await startResp.json().catch(() => ({})) : {};
      if (startData.status === "already_running") {
        toast("Sync already in progress...");
      }

      let finished = false;
      for (let attempt = 0; attempt < 40; attempt++) {
        await new Promise((resolve) => setTimeout(resolve, 3000));
        const stResp = await fetch(`/athletes/${encodeURIComponent(athleteId)}/sync/status`);
        if (!stResp.ok) continue;
        const st = await stResp.json();
        if (st.status === "completed") {
          finished = true;
          await loadAll(true);
          toast("Sync complete");
          break;
        }
        if (st.status === "error") {
          finished = true;
          await loadAll(true);
          toast("Sync failed — check logs");
          break;
        }
        if (st.status === "idle") {
          finished = true;
          await loadAll(true);
          break;
        }
      }
      if (!finished) {
        await loadAll(true);
        toast("Sync still running in background", 3500);
      }
    } catch (_err) {
      toast("Sync failed");
    } finally {
      if (syncBtn) syncBtn.disabled = false;
    }
  }

  async function sendCoachPrompt(msg) {
    const clean = String(msg || "").trim();
    if (!clean) return;
    const input = $("coach-input");
    const reply = $("coach-reply");
    reply.classList.remove("hidden");
    const t0 = performance.now();
    let ttftMs = null;
    let streamedText = "";
    reply.innerHTML = `<div class="coach-meta">COACH · THINKING 0.0s</div>`;
    const timer = setInterval(() => {
      if (ttftMs != null) return;
      const secs = ((performance.now() - t0) / 1000).toFixed(1);
      reply.innerHTML = `<div class="coach-meta">COACH · THINKING ${secs}s</div>`;
    }, 200);

    try {
      const resp = await fetch("/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: clean, user_id: athleteId }),
      });
      if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split("\n\n");
        buffer = events.pop() || "";
        for (const chunk of events) {
          const line = chunk.split("\n").find((l) => l.startsWith("data: "));
          if (!line) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === "token" && ev.text) {
            if (ttftMs == null) ttftMs = Math.round(performance.now() - t0);
            streamedText += ev.text;
            reply.innerHTML = `<div class="coach-meta">COACH · TTFT ${(ttftMs / 1000).toFixed(1)}s · STREAMING</div>${renderMarkdown(streamedText)}`;
          } else if (ev.type === "done") {
            const totalS = ((performance.now() - t0) / 1000).toFixed(1);
            const ttftS = ev.ttft_ms != null ? (ev.ttft_ms / 1000).toFixed(1) : (ttftMs != null ? (ttftMs / 1000).toFixed(1) : totalS);
            reply.innerHTML = `<div class="coach-meta">COACH · TTFT ${ttftS}s · TOTAL ${totalS}s</div>${renderMarkdown(streamedText || "Done.")}`;
          } else if (ev.type === "error") {
            throw new Error(ev.detail || "Stream error");
          }
        }
      }
      if (streamedText) {
        coachHistory.unshift({ q: clean });
        if (coachHistory.length > 5) coachHistory.pop();
        renderCoachThread();
      }
      input.value = "";
    } catch (_streamErr) {
      try {
        const resp = await fetch("/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: clean, user_id: athleteId }),
        });
        const out = await resp.json();
        const elapsed = ((performance.now() - t0) / 1000).toFixed(1);
        reply.innerHTML = `<div class="coach-meta">COACH · ${elapsed}s</div>${renderMarkdown(out.response || out.detail || "No response.")}`;
        input.value = "";
      } catch (_err) {
        reply.innerHTML = `<div class="coach-meta">COACH · OFFLINE</div><p class="md-p">Coach unavailable offline.</p>`;
      }
    } finally {
      clearInterval(timer);
    }
  }

  function renderCoachThread() {
    const el = $("coach-thread");
    if (!el) return;
    el.innerHTML = coachHistory.slice(0, 5).map((item) => `<div class="coach-turn-q">&gt; ${esc(item.q)}</div>`).join("");
  }

  function updateSfxBtn() {
    const b = $("btn-sfx");
    if (!b) return;
    b.classList.toggle("btn-sfx-on", sfxEnabled);
    b.textContent = sfxEnabled ? "SFX ON" : "SFX";
  }

  // Wire UI
  updateSfxBtn();
  $("btn-sfx")?.addEventListener("click", () => {
    sfxEnabled = !sfxEnabled;
    localStorage.setItem("biorpg_sfx", sfxEnabled ? "1" : "0");
    updateSfxBtn();
    if (sfxEnabled) playChime(false);
  });
  document.querySelectorAll(".nav-tab").forEach((b) =>
    b.addEventListener("click", () => switchTab(b.dataset.tab))
  );
  $("btn-ask-why")?.addEventListener("click", () => {
    switchTab("log");
    sendCoachPrompt("provide a status report.");
  });
  $("btn-open-checkin").addEventListener("click", () => $("checkin-modal").classList.remove("hidden"));
  $("btn-close-checkin").addEventListener("click", () => $("checkin-modal").classList.add("hidden"));
  $("btn-sync").addEventListener("click", triggerSync);
  $("checkin-form").addEventListener("submit", submitCheckin);
  $("coach-form").addEventListener("submit", (e) => { e.preventDefault(); sendCoachPrompt($("coach-input").value); });
  $("btn-clear-chat")?.addEventListener("click", () => {
    coachHistory.length = 0;
    renderCoachThread();
    $("coach-reply").classList.add("hidden");
    $("coach-reply").innerHTML = "";
  });
  document.querySelectorAll(".prompt-chip").forEach((chip) =>
    chip.addEventListener("click", () => sendCoachPrompt(chip.dataset.prompt))
  );
  document.querySelectorAll(".mood-btn").forEach((btn) =>
    btn.addEventListener("click", () => {
      selectedMood = btn.dataset.mood;
      document.querySelectorAll(".mood-btn").forEach((b) => b.classList.toggle("active", b === btn));
    })
  );

  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    $("btn-install").classList.remove("hidden");
  });
  $("btn-install").addEventListener("click", async () => {
    if (!deferredPrompt) return;
    deferredPrompt.prompt();
    await deferredPrompt.userChoice;
    deferredPrompt = null;
    $("btn-install").classList.add("hidden");
  });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  loadAll();
})();
