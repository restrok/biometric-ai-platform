/* BioRPG – Lightweight Zero-CDN Mobile-First PWA Controller */
(() => {
  const athleteId = document.body.dataset.athleteId || "athlete_1";
  let selectedMood = "Strong";
  let deferredPrompt = null;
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

  function switchTab(tab) {
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("hidden", p.dataset.tab !== tab);
    });
    document.querySelectorAll(".nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tab);
    });
  }

  function renderSparkline(series, color) {
    const vals = series.map((v) => Number(v)).filter((v) => Number.isFinite(v));
    if (vals.length < 2) {
      return '<div class="row-sub">Insufficient data yet.</div>';
    }
    const w = 320;
    const h = 64;
    const pad = 6;
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    const span = max - min || 1;
    const pts = vals
      .map((v, i) => {
        const x = pad + (i / (vals.length - 1)) * (w - pad * 2);
        const y = h - pad - ((v - min) / span) * (h - pad * 2);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
    return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-label="14-day trend">
      <polyline fill="none" stroke="${color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="${pts}"/>
    </svg>`;
  }

  function renderDashboard(data, gamify) {
    const g = gamify || data.gamification;
    const physio = Array.isArray(data.daily_physiology) ? data.daily_physiology : [];
    const latest = physio[0] || {};
    const acts = Array.isArray(data.activities) ? data.activities : [];

    // Header & XP
    if (g) {
      $("hud-rank").textContent = `LVL ${g.level} · ${g.rank}`;
      $("hud-level").textContent = `L${g.level}`;
      $("hud-xp-total").textContent = `${g.total_xp.toLocaleString()} XP`;
      $("hud-xp-next").textContent = `${g.current_level_xp}/${g.next_level_xp} to L${g.level + 1}`;
      $("hud-xp-bar").style.width = `${Math.round(g.level_progress * 100)}%`;
      $("hud-streak").textContent = `${g.streak.current_streak}d`;
      $("hud-shields").textContent = `${g.streak.freeze_shields}/${g.streak.max_shields}`;

      // Quests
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

    // 4-Tile Readiness Grid
    $("tile-hrv").textContent = latest.hrv_rmssd != null ? `${Math.round(latest.hrv_rmssd)}` : "--";
    $("tile-sleep").textContent = latest.sleep_score != null ? `${Math.round(latest.sleep_score)}` : "--";
    $("tile-rhr").textContent = latest.resting_heart_rate != null ? `${Math.round(latest.resting_heart_rate)}` : "--";
    const acwrVal = data.acwr != null ? Number(data.acwr) : null;
    const acwrEl = $("tile-acwr");
    acwrEl.textContent = acwrVal != null ? acwrVal.toFixed(2) : "--";
    acwrEl.className = "tile-val " + (acwrVal == null ? "" : acwrVal > 1.3 ? "coral" : acwrVal >= 0.8 ? "volt" : "amber");
    $("tile-km").textContent = `${Number(data.weekly_km || 0).toFixed(1)} km / 7d`;

    // Sparkline (chronological oldest -> newest)
    const chrono = [...physio].reverse();
    $("spark-hrv").innerHTML = renderSparkline(chrono.map((r) => r.hrv_rmssd), "#00e5ff");
    $("spark-sleep").innerHTML = renderSparkline(chrono.map((r) => r.sleep_score), "#c8ff00");

    // Activities
    $("activities-list").innerHTML = acts.slice(0, 12)
      .map((a) => {
        const km = a.distance_meters ? (Number(a.distance_meters) / 1000).toFixed(2) + " km" : "--";
        const dt = String(a.start_time || "").slice(0, 10);
        const hr = a.avg_heart_rate ? `${Math.round(a.avg_heart_rate)} bpm` : "--";
        return `<div class="row-item">
          <div class="row-main">
            <div class="row-title">${esc(a.activity_name || a.activity_type || "Activity")}</div>
            <div class="row-sub">${esc(dt)} · ${esc(hr)}</div>
          </div>
          <div class="row-val">${esc(km)}</div>
        </div>`;
      })
      .join("") || '<div class="row-sub">No activities synced yet.</div>';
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
      const raw = lines[i];
      const trimmed = raw.trim();
      if (!trimmed) { i++; continue; }
      if (/^---+$/.test(trimmed)) { out.push('<hr class="md-hr">'); i++; continue; }
      if (trimmed.startsWith("### ")) { out.push(`<h3 class="md-h3">${formatInline(esc(trimmed.slice(4)))}</h3>`); i++; continue; }
      if (trimmed.startsWith("## ")) { out.push(`<h2 class="md-h2">${formatInline(esc(trimmed.slice(3)))}</h2>`); i++; continue; }
      if (trimmed.startsWith("# ")) { out.push(`<h1 class="md-h1">${formatInline(esc(trimmed.slice(2)))}</h1>`); i++; continue; }

      // Markdown table
      if (trimmed.startsWith("|") && i + 1 < lines.length && /^\|?[\s:\-|]+\|?$/.test(lines[i + 1].trim()) && lines[i + 1].includes("-")) {
        const parseRow = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => formatInline(esc(c.trim())));
        const headers = parseRow(trimmed);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim().startsWith("|")) {
          rows.push(parseRow(lines[i]));
          i++;
        }
        out.push(
          `<div class="md-table-wrap"><table class="md-table"><thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
        );
        continue;
      }

      // Bullet list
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
      const newly = out.newly_unlocked_badges || [];
      toast(newly.length ? `Check-in saved! Unlocked: ${newly.join(", ")}` : "Check-in logged +XP");
      await loadAll(true);
    } catch (_err) {
      toast("Could not save check-in");
    }
  }

  async function triggerSync() {
    toast("Sync started...");
    try {
      await fetch(`/athletes/${encodeURIComponent(athleteId)}/sync?days_back=7`, { method: "POST" });
      setTimeout(() => loadAll(true), 2500);
    } catch (_err) {
      toast("Sync failed");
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
    reply.innerHTML = `<div class="coach-meta">COACH · STREAMING 0.0s</div>`;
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
      if (!resp.ok || !resp.body) {
        throw new Error(`HTTP ${resp.status}`);
      }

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
        coachHistory.unshift({ q: clean, a: streamedText });
        if (coachHistory.length > 5) coachHistory.pop();
        renderCoachThread();
      }
      input.value = "";
    } catch (_streamErr) {
      // Fallback to non-streaming /chat
      try {
        const resp = await fetch("/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: clean, user_id: athleteId }),
        });
        const out = await resp.json();
        const elapsed = ((performance.now() - t0) / 1000).toFixed(1);
        const body = out.response || out.detail || "No response.";
        reply.innerHTML = `<div class="coach-meta">COACH · ${elapsed}s</div>${renderMarkdown(body)}`;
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
    el.innerHTML = coachHistory
      .slice(0, 5)
      .map((item) => `<div class="coach-turn-q">&gt; ${esc(item.q)}</div>`)
      .join("");
  }

  async function askCoach(ev) {
    ev.preventDefault();
    await sendCoachPrompt($("coach-input").value);
  }

  // Wire UI
  document.querySelectorAll(".nav-tab").forEach((b) =>
    b.addEventListener("click", () => switchTab(b.dataset.tab))
  );
  $("btn-open-checkin").addEventListener("click", () => $("checkin-modal").classList.remove("hidden"));
  $("btn-close-checkin").addEventListener("click", () => $("checkin-modal").classList.add("hidden"));
  $("btn-sync").addEventListener("click", triggerSync);
  $("checkin-form").addEventListener("submit", submitCheckin);
  $("coach-form").addEventListener("submit", askCoach);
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

  // Android Install Prompt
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

  // Service Worker Registration
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  loadAll();
})();
