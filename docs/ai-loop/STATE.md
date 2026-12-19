# AI Improvement Loop State

- **CURRENT_LOOP:** 2
- **PHASE:** PLANNING
- **ACTIVE_TASK:** Loop 2 – Performance audit and simplification to Single-Athlete mode
- **NEXT_ATOMIC_STEP:** Profile pipeline latency bottlenecks and map multi-user onboarding touchpoints for ADR-0002
- **BRANCH:** `feat/ai-improvement-loop`
- **BLOCKERS:** None (note: `pip-audit` blocked by offline sandbox 403 to `pypi.org`; verify in CI)

## Backlog

1. [x] **Loop 1:** Repository & System Hardening baseline (audit secrets, pin dependencies, non-root containers, security middleware, pre-commit/CI gates, standardize `README.md` and `docs/adr/`).
2. [ ] **Loop 2:** Performance audit and simplification to Single-Athlete mode (remove broken multi-user/device onboarding complexity + ADR).
3. [ ] **Loop 3:** Real optimization of the analysis pipeline (measure before/after latency in `BITACORA.md` + ADR if caching/async architecture changes).
4. [ ] **Loop 4:** Backend Gamification engine design and implementation (XP schema, streaks, badges/achievements, and quests tied to real metrics + ADR).
5. [ ] **Loop 5:** MCP server consolidation and hardening (expose achievements, streaks, and gamified state via MCP with strict input validation).
6. [ ] **Loop 6:** UI redesign into a Mobile-First PWA for Android (manifest, service worker, secure headers/CORS, anti-AI-slop design focused on the game loop and achievements + ADR).
7. [ ] **Loops 7+:** Continuous refinement targeting the lowest-scoring areas in `BITACORA.md`.
