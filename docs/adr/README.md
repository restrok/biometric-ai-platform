# Architecture Decision Records (ADRs)

Every significant architectural, security, data-model, or stack decision in `biometric-ai-platform` is recorded here as an ADR.

## ADR Gate Policy

Before implementing a structural change (for example: Single-Athlete pivot, caching/async pipeline redesign, gamification schema, MCP-First + PWA pivot, or runtime/container hardening), `@Architect` must draft or update an ADR using [0000-adr-template.md](0000-adr-template.md) and index it below.

## Index

| ID | Title | Status | Date | Loop |
| :--- | :--- | :--- | :--- | :--- |
| [0000](0000-adr-template.md) | ADR Template | Template | 2026-12-19 | Phase 0 |
| [0001](0001-repository-and-runtime-security-hardening.md) | Repository and Runtime Security Hardening Baseline | Accepted | 2026-12-19 | Loop #1 |
| [0002](0002-single-athlete-mode-and-declarative-config.md) | Declarative Single-Athlete Mode | Accepted | 2026-12-19 | Loop #2 |
| [0003](0003-analysis-pipeline-caching-and-targeted-routing.md) | Analysis Pipeline Caching, Persistent DuckDB & Targeted Routing | Accepted | 2026-12-19 | Loop #3 |
| [0004](0004-biometric-gamification-engine.md) | Biometric Gamification Engine | Accepted | 2026-12-19 | Loop #4 |
| [0005](0005-mcp-first-consolidation-and-hardening.md) | MCP-First Consolidation, Gamification Tools & ASGI Auth Hardening | Accepted | 2026-12-19 | Loop #5 |
| [0006](0006-mobile-first-android-pwa-architecture.md) | Mobile-First Android PWA Architecture (Zero-CDN Tactical HUD) | Accepted | 2026-12-19 | Loop #6 |
| [0007](0007-rollback-guardrails-gcp-parity-and-async-finops.md) | Rollback Guardrails, GCP Sleep/Gamification Parity & Async FinOps | Accepted | 2026-12-19 | Loop #9 |
| [0008](0008-sse-streaming-coach-and-quick-prompts.md) | SSE Streaming Coach (`/chat/stream`) & Quick Prompt Chips | Accepted | 2026-12-19 | Loop #10 |
| [0009](0009-tactical-readiness-rpg-attributes-and-daily-missions.md) | Tactical Readiness Score, RPG Attributes, Boss Mission & Daily Micro-Missions | Accepted | 2026-12-19 | Loop #11 |
