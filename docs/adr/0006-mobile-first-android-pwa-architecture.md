# 0006: Mobile-First Android PWA Architecture (Zero-CDN Tactical HUD)

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #6
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

The previous `api/templates/dashboard.html` was a **1,888-line desktop-centric monolith** that loaded Tailwind CSS, ApexCharts, and SortableJS from external CDNs. This created slow cold loads, external supply-chain dependencies, poor Android installability, generic card-heavy aesthetics, and prevented enforcing a strict Content Security Policy (CSP).

## Decision

Pivot the visual layer to a **zero-CDN, offline-capable, Android-installable Progressive Web App (PWA)** featuring a **Tactical Athletic RPG HUD**:

1. **Aesthetic & Design Tokens (`api/static/pwa/app.css`):**
   - Pitch obsidian `#090B0E` background, carbon `#11151B` surfaces, crisp `1px solid #222933` borders.
   - Electric Volt `#C8FF00` primary/XP accent, Telemetry Cyan `#00E5FF`, Amber `#FFB020` streak flame, Coral `#FF4D4D` alert.
   - Tabular-nums monospace numerals, mobile-first safe-area-inset bottom tab navigation, zero cliché purple/blue gradients, zero external fonts/CDNs.
2. **4-Tab Tactical Game Loop (`api/templates/dashboard.html` + `api/static/pwa/app.js`):**
   - **HUD:** Athlete callsign, Level & RPG Rank, XP bar, Streak flame + Freeze Shields, 4-tile Readiness Grid (HRV / Sleep / RHR / ACWR), pure-SVG 14-day HRV/Sleep sparkline, 1-tap Daily Check-in drawer, and Quick Sync button.
   - **QUESTS:** 3 rolling weekly quests with progress bars + recent XP feed.
   - **BADGES:** 2-column tactical trophy grid (unlocked lit in volt/amber, locked dimmed with condition).
   - **LOG:** Recent activities, lightweight Coach quick-ask (`/chat`), MCP endpoint info (`/mcp/sse`), and `/setup` link.
3. **Android Installability & Offline Caching:**
   - WebAPK `manifest.webmanifest` (`display: standalone`, `theme_color: #090B0E`, `192x192` + `512x512` PNG + `icon.svg`).
   - Service Worker `/sw.js` with `Service-Worker-Allowed: /`: cache-first for static shell assets, network-first with cache fallback for `/dashboard/data` and `/api/v1/gamification/*`.
   - `beforeinstallprompt` native Android install button when eligible.
4. **Strict Content Security Policy (`SecurityHeadersMiddleware`):**
   - Enforce `default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'` on all non-Swagger routes (`/docs`, `/redoc`, `/openapi.json` excluded).

## Consequences

### Positive
- Cuts `dashboard.html` from 1,888 lines to ~140 lines with **0 external CDN requests**.
- Installable directly from Chrome on Android with offline dashboard caching and instant load.
- Directly surfaces the Loop #4 RPG game loop (XP, streaks, quests, badges, 1-tap check-ins).

### Negative
- No drag-and-drop desktop widget builder in the mobile-first shell.

### Mitigations
- Existing `/athletes/{user_id}/dashboard-layout` API endpoints remain intact for backward compatibility.

## Verification

- `api/tests/test_pwa.py` verifying `/`, `/manifest.webmanifest`, `/sw.js`, PNG icon magic bytes, zero external CDNs in `/dashboard`, CSP header, and HUD elements.
- Full verification suite (`uv lock --check`, `ruff`, `mypy`, `S` SAST, `pytest`, `pre-commit`).
