# 0008: SSE Streaming Coach (`/chat/stream`) & Quick Prompt Chips

- **Status:** Accepted
- **Date:** 2026-12-19
- **Loop:** Loop #10
- **Decision Makers:** @Architect, @Builder, @Evaluator

## Context

Even after Loop #8 cut `/chat` from `36.0s` down to `13.82s`, waiting silently for the full completion still feels sluggish on mobile compared to token-by-token streaming. In addition, typing repetitive prompts on Android adds friction.

## Decision

1. **Standardized SSE Endpoint (`POST /chat/stream`):**
   - Protected by the LLM rate-limit bucket (`_LLM_PATHS`).
   - Returns `text/event-stream` with `Cache-Control: no-cache` and `X-Accel-Buffering: no` so Nginx Proxy Manager flushes tokens immediately.
   - Event envelope: `data: {"type": "meta" | "token" | "done" | "error", ...}\n\n`.
   - **Fast-stream path** (`FAST_COACH_MODE=true` + pure status/readiness query): fetches cached context (`retrieve_biometric_data`), emits `meta` (`retrieval_ms`, `mode: "fast_stream"`), streams tokens directly via `llm.astream(...)`, and emits `done` (`ttft_ms`, `elapsed_ms`) plus async FinOps logging.
   - **Graph-stream path** (tools, planning, sync, discovery): streams `on_chat_model_stream` tokens from `graph.astream_events(...)` with graceful final-message fallback.
2. **Mobile-First Streaming UX (`app.js`, `app.css`, `dashboard.html`):**
   - Progressive live Markdown rendering as tokens arrive, showing both **TTFT** and **TOTAL** latency.
   - 4 one-tap Quick Prompt Chips (`Status Report`, `Can I run today?`, `Sleep & HRV`, `10K Race Pace`).
   - Compact session thread (last 5 turns) with `CLEAR` action and automatic fallback to `POST /chat` if streaming fails.

## Consequences

### Positive
- Dramatically improves perceived latency (first token arrives seconds before full completion).
- Makes mobile interaction 1-tap and zero-typing for the most common coaching checks.

### Negative
- Streaming responses require client-side incremental SSE decoding.

### Mitigations
- Automatic fallback to `POST /chat` in `app.js` keeps UX resilient on flaky mobile connections.

## Verification

- `api/tests/test_chat_streaming.py` testing empty message `400`, `X-Accel-Buffering: no`, `meta` → `token` → `done` sequence on fast-stream, and graph-stream fallback.
- Live TTFT & total elapsed measurement on homelab in Loop #13.
