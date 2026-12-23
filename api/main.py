import asyncio
import json
import logging
import logging.handlers
import os
import threading
import time
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.security.middleware import (
    MCPAuthMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    get_allowed_cors_origins,
)
from src.utils.config import setup_environment

# Load environment and handle API keys (must be before logging setup to get LOG_LEVEL)
setup_environment()

# Configure logging
log_level_name = os.getenv("LOG_LEVEL", "INFO").upper()
log_level = getattr(logging, log_level_name, logging.INFO)


class JsonFormatter(logging.Formatter):
    """Custom formatter to output logs in JSON format for machine analysis."""

    def format(self, record: logging.LogRecord) -> str:
        log_record = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "name": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            log_record["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_record)


# Console Handler (Human-readable)
stream_handler = logging.StreamHandler()
stream_handler.setFormatter(
    logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S")
)

# Root configuration (rotating file handler with read-only filesystem fallback)
_handlers: list[logging.Handler] = [stream_handler]
try:
    file_handler = logging.handlers.RotatingFileHandler(
        "api.log", maxBytes=5_000_000, backupCount=3
    )
    file_handler.setFormatter(JsonFormatter(datefmt="%Y-%m-%dT%H:%M:%S%z"))
    _handlers.append(file_handler)
except OSError as _log_err:
    stream_handler.setLevel(log_level)
    logging.getLogger("api").warning(f"File logging disabled (read-only filesystem?): {_log_err}")

logging.basicConfig(level=log_level, force=True, handlers=_handlers)

log = logging.getLogger("api")
log.info(f"🚀 Logging initialized | Level: {log_level_name} | TZ: {os.getenv('TZ', 'UTC')}")


async def heartbeat_loop() -> None:
    """Simple background task to prove the API is alive in the logs."""
    while True:
        log.info("💓 Heartbeat: Biometric AI API is active and listening")
        await asyncio.sleep(600)  # Log every 10 minutes to keep it clean


from contextlib import asynccontextmanager

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig

from src.agent.graph import graph
from src.agent.proactive import run_proactive_analysis
from src.routers import gamification, tools, web_ui
from src.tools.etl_job import run_etl
from src.tools.profile_manager import ZoneUpdate, update_user_zones
from src.utils.athlete import (
    get_active_athlete_id,
    is_single_athlete_mode,
    sync_athlete_config_to_storage,
)
from src.utils.garmin_auth import get_all_garmin_user_ids, refresh_garmin_tokens
from src.utils.telemetry import get_langfuse_callback, init_otel


def _run_scheduled_sync_cycle(user_ids: list[str]) -> None:
    """Runs incremental ETL sync, invalidates dashboard cache, then runs proactive analysis."""
    for user_id in user_ids:
        log.info(f"🔄 Running scheduled ETL sync for user: {user_id}")
        new_activity_ids: list[str] | None = None
        try:
            new_activity_ids = run_etl(user_id=user_id)
        except Exception as e:
            log.error(f"❌ Failed ETL sync for user {user_id}: {e}")
        finally:
            web_ui.invalidate_dashboard_cache(user_id)

        log.info(f"🧠 Running proactive analysis for user: {user_id}")
        try:
            run_proactive_analysis(user_id, new_activity_ids=new_activity_ids or None)
        except Exception as e:
            log.error(f"❌ Failed proactive analysis for user {user_id}: {e}")


# --- Background Scheduler ---
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """
    Handles application startup and shutdown events.
    """

    async def refresh_loop() -> None:
        # Initial delay to let the system start up
        await asyncio.sleep(5)
        while True:
            try:
                log.info("🕒 Starting scheduled Garmin token refresh...")
                # Run in executor because it's a sync function doing IO
                loop = asyncio.get_event_loop()
                success = await loop.run_in_executor(None, refresh_garmin_tokens)
                if success:
                    log.info("✅ Scheduled Garmin token refresh successful.")
                else:
                    log.warning("⚠️ Scheduled Garmin token refresh failed.")
            except Exception as e:
                log.error(f"❌ Error in scheduled token refresh: {e}")

            # Wait for 2 hours between refreshes
            await asyncio.sleep(2 * 3600)

    def run_proactive_scheduler() -> None:
        """Background loop to trigger proactive analysis at a specific local hour."""
        while True:
            try:
                interval_hours = int(os.getenv("PROACTIVE_INTERVAL_HOURS", "6"))
                now = datetime.now()

                if interval_hours > 0:
                    # Align to the next interval (e.g., if 6h, run at 00, 06, 12, 18)
                    next_interval_hour = ((now.hour // interval_hours) + 1) * interval_hours
                    if next_interval_hour >= 24:
                        next_run = (now + timedelta(days=1)).replace(
                            hour=next_interval_hour % 24, minute=0, second=0, microsecond=0
                        )
                    else:
                        next_run = now.replace(
                            hour=next_interval_hour, minute=0, second=0, microsecond=0
                        )

                    log.info(
                        f"📅 Proactive auto-sync interval set to {interval_hours} hours (Local Time)."
                    )
                else:
                    # Fallback to daily specific hour (default 23:00 Local)
                    target_hour = int(os.getenv("PROACTIVE_HOUR_LOCAL", "23"))
                    next_run = now.replace(hour=target_hour, minute=0, second=0, microsecond=0)
                    if next_run <= now:
                        next_run += timedelta(days=1)

                sleep_seconds = (next_run - now).total_seconds()
                log.info(
                    f"📅 Next proactive auto-sync scheduled for {next_run.strftime('%Y-%m-%d %H:%M:%S')} (Local Time, in {sleep_seconds / 3600:.2f} hours)"
                )

                time.sleep(sleep_seconds)

                # --- Execution Phase ---
                if is_single_athlete_mode():
                    user_ids = [get_active_athlete_id()]
                else:
                    user_ids = get_all_garmin_user_ids()
                _run_scheduled_sync_cycle(user_ids)

                log.info("✅ Proactive auto-sync cycle completed.")

            except Exception as e:
                log.error(f"❌ Error in auto-sync loop: {e}")
                time.sleep(300)

    # Sync declarative single-athlete config into storage on startup
    if is_single_athlete_mode():
        try:
            synced_cfg = sync_athlete_config_to_storage()
            log.info(f"🏃 Active single-athlete mode: {synced_cfg.athlete_id}")
        except Exception as e:
            log.warning(f"Could not sync single-athlete config on startup: {e}")

    # Start the token refresh loop in the background
    asyncio.create_task(refresh_loop())
    asyncio.create_task(heartbeat_loop())

    # Start the proactive scheduler in a separate thread
    threading.Thread(target=run_proactive_scheduler, daemon=True).start()

    yield


app = FastAPI(title="Biometric AI API", lifespan=lifespan)

# Register middleware: outermost CORS -> security headers -> rate limiter
app.add_middleware(RateLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
_allowed_origins = get_allowed_cors_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials="*" not in _allowed_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-User-ID"],
)

app.include_router(tools.router)
app.include_router(gamification.router)
app.include_router(web_ui.router)

_STATIC_DIR = Path(__file__).resolve().parent / "static"
_PWA_DIR = _STATIC_DIR / "pwa"
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/dashboard", status_code=307)


@app.get("/manifest.webmanifest", include_in_schema=False)
async def pwa_manifest() -> FileResponse:
    return FileResponse(
        _PWA_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
    )


@app.get("/sw.js", include_in_schema=False)
async def pwa_service_worker() -> FileResponse:
    return FileResponse(
        _PWA_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


try:
    from src.mcp_server import mcp_server

    app.mount("/mcp", MCPAuthMiddleware(mcp_server.sse_app()))
    log.info("📡 Mounted hardened MCP Server at /mcp")
except Exception as e:
    log.warning(f"⚠️ Could not mount MCP Server: {e}")

# ── Telemetry ──────────────────────────────────────────────────────────────
# OpenTelemetry: instruments every HTTP request on this FastAPI app.
# Langfuse:      callbacks are injected per-request in the endpoints below.
init_otel(app)


# --- OpenAI Compatibility Models ---
class OpenAIChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str


class OpenAICompletionRequest(BaseModel):
    model: str = os.getenv("CORE_MODEL_NAME", "gemma-4-31b-it")
    messages: list[OpenAIChatMessage] = Field(..., max_length=100)
    stream: bool = False
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)


class OpenAICompletionResponseChoice(BaseModel):
    index: int
    message: OpenAIChatMessage
    finish_reason: str | None = "stop"


class OpenAICompletionResponse(BaseModel):
    id: str = Field(default_factory=lambda: f"chatcmpl-{int(time.time())}")
    object: str = "chat.completion"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str
    choices: list[OpenAICompletionResponseChoice]


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "timestamp": time.time()}


@app.post("/profile/zones", tags=["User Profile"])
async def update_zones(zones: ZoneUpdate) -> dict[str, Any]:
    """
    Updates the user's custom heart rate zones.
    """
    try:
        result = update_user_zones.invoke(zones.model_dump())
        return {"status": "success", "message": result}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/sync", tags=["ETL"])
async def trigger_sync(
    user_id: str | None = None,
    days_back: int = Query(default=3, ge=1, le=90),
) -> dict[str, Any]:
    """
    Manually triggers a biometric sync for the active athlete (or specified user_id).
    """
    effective_user = user_id or get_active_athlete_id()
    try:
        new_ids = run_etl(user_id=effective_user, days_back=days_back)
        count = len(new_ids) if new_ids is not None else 0
        return {"status": "success", "synced_activities": count, "activity_ids": new_ids}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class DirectChatPayload(BaseModel):
    message: str = Field(..., max_length=8000)
    user_id: str | None = None


@app.post("/chat", tags=["Chat"])
async def direct_chat(
    payload: DirectChatPayload,
    x_user_id: str | None = Header(None, alias="X-User-ID"),
) -> dict[str, Any]:
    """Direct chat endpoint for the Dashboard and lightweight clients."""
    user_id = payload.user_id or x_user_id or get_active_athlete_id()
    log.info(f"💬 Direct chat request | User: {user_id} | Message: {payload.message[:60]}")

    if not payload.message or not payload.message.strip():
        raise HTTPException(status_code=400, detail="Empty message.")

    initial_state = {"messages": [HumanMessage(content=payload.message)], "user_id": user_id}
    session_id = f"session-{user_id}"
    langfuse_cb = get_langfuse_callback(
        session_id=session_id,
        user_id=user_id,
        tags=["chat", "web-dashboard"],
    )
    callbacks = [langfuse_cb] if langfuse_cb else []
    config: RunnableConfig = {
        "configurable": {"thread_id": user_id},
        "callbacks": callbacks,
        "metadata": {
            "langfuse_session_id": session_id,
            "langfuse_user_id": user_id,
            "session_id": session_id,
            "user_id": user_id,
        },
    }

    try:
        result = await graph.ainvoke(cast(Any, initial_state), config=config)
        ai_reply = ""
        for msg in reversed(result["messages"]):
            if msg.type == "ai" and msg.content:
                if msg.additional_kwargs.get("is_memory_extraction") or msg.additional_kwargs.get(
                    "is_ds_report"
                ):
                    continue
                if isinstance(msg.content, list):
                    text_parts = [
                        item if isinstance(item, str) else item.get("text", "")
                        for item in msg.content
                    ]
                    ai_reply = "\n".join(filter(None, text_parts))
                else:
                    ai_reply = str(msg.content)
                if ai_reply.strip():
                    break

        if not ai_reply:
            ai_reply = "El entrenador analizó la consulta pero no generó respuesta de texto. Por favor intenta de nuevo."

        return {"response": ai_reply, "message": ai_reply, "user_id": user_id}
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"❌ Error processing direct chat: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/chat/stream", tags=["Chat"])
async def direct_chat_stream(
    payload: DirectChatPayload,
    x_user_id: str | None = Header(None, alias="X-User-ID"),
) -> StreamingResponse:
    """Streams coaching responses via SSE (meta, token, done, error) with NPM-safe headers."""
    if not payload.message or not payload.message.strip():
        raise HTTPException(status_code=400, detail="Empty message.")

    user_id = payload.user_id or x_user_id or get_active_athlete_id()
    log.info(f"⚡ Stream chat request | User: {user_id} | Message: {payload.message[:60]}")

    async def sse_gen() -> AsyncIterator[str]:
        from langchain_core.messages import SystemMessage

        from src.agent.graph import (
            _compact_context_json,
            _is_fast_coach_mode,
            _is_pure_status_query,
            get_active_core_model,
        )
        from src.agent.prompts import HEAD_COACH_SYSTEM_PROMPT
        from src.tools.retriever import retrieve_biometric_data
        from src.utils.finops import extract_token_usage, log_llm_call
        from src.utils.llm_factory import get_chat_model

        t_start = time.perf_counter()
        ttft_ms: float | None = None
        emitted_any = False

        try:
            if _is_fast_coach_mode() and _is_pure_status_query(payload.message):
                t_ret = time.perf_counter()
                ctx = await asyncio.to_thread(
                    retrieve_biometric_data.invoke,
                    {"user_id": user_id, "limit": 5, "include_telemetry": False},
                )
                retrieval_ms = round((time.perf_counter() - t_ret) * 1000, 1)
                yield f"data: {json.dumps({'type': 'meta', 'mode': 'fast_stream', 'retrieval_ms': retrieval_ms})}\n\n"

                model_name = get_active_core_model()
                llm = get_chat_model(
                    model_name=model_name,
                    temperature=0.2,
                    model_kwargs={"automatic_function_calling": {"disable": True}},
                )
                msgs = [
                    SystemMessage(content=HEAD_COACH_SYSTEM_PROMPT),
                    SystemMessage(content=f"User Biometric Context:\n{_compact_context_json(ctx)}"),
                    HumanMessage(content=payload.message),
                ]
                last_chunk: Any = None
                async for chunk in llm.astream(msgs):
                    last_chunk = chunk
                    raw = getattr(chunk, "content", "")
                    if isinstance(raw, list):
                        text = "".join(
                            p if isinstance(p, str) else str(p.get("text", "")) for p in raw
                        )
                    else:
                        text = str(raw or "")
                    if text:
                        if ttft_ms is None:
                            ttft_ms = round((time.perf_counter() - t_start) * 1000, 1)
                        emitted_any = True
                        yield f"data: {json.dumps({'type': 'token', 'text': text})}\n\n"

                elapsed_ms = round((time.perf_counter() - t_start) * 1000, 1)
                if last_chunk is not None:
                    in_t, out_t = extract_token_usage(last_chunk)
                    if in_t or out_t:
                        log_llm_call(
                            model_name, in_t, out_t, elapsed_ms, node_name="analyzer_stream"
                        )
                yield f"data: {json.dumps({'type': 'done', 'ttft_ms': ttft_ms, 'elapsed_ms': elapsed_ms})}\n\n"
                return

            # Graph-stream path for tool/planning/discovery requests
            yield f"data: {json.dumps({'type': 'meta', 'mode': 'graph_stream'})}\n\n"
            initial_state = {
                "messages": [HumanMessage(content=payload.message)],
                "user_id": user_id,
            }
            config: RunnableConfig = {"configurable": {"thread_id": user_id}}
            async for event in graph.astream_events(
                cast(Any, initial_state), version="v2", config=config
            ):
                if event["event"] == "on_chat_model_stream" and "analyzer_llm" in event.get(
                    "tags", []
                ):
                    raw = getattr(event["data"]["chunk"], "content", "")
                    text = raw if isinstance(raw, str) else ""
                    if text:
                        if ttft_ms is None:
                            ttft_ms = round((time.perf_counter() - t_start) * 1000, 1)
                        emitted_any = True
                        yield f"data: {json.dumps({'type': 'token', 'text': text})}\n\n"

            if not emitted_any:
                result = await graph.ainvoke(cast(Any, initial_state), config=config)
                for msg in reversed(result["messages"]):
                    if msg.type == "ai" and msg.content:
                        if msg.additional_kwargs.get(
                            "is_memory_extraction"
                        ) or msg.additional_kwargs.get("is_ds_report"):
                            continue
                        text = str(msg.content)
                        if text.strip():
                            ttft_ms = round((time.perf_counter() - t_start) * 1000, 1)
                            yield f"data: {json.dumps({'type': 'token', 'text': text})}\n\n"
                            break

            elapsed_ms = round((time.perf_counter() - t_start) * 1000, 1)
            yield f"data: {json.dumps({'type': 'done', 'ttft_ms': ttft_ms, 'elapsed_ms': elapsed_ms})}\n\n"
        except Exception as err:
            log.error(f"❌ Stream chat failed: {err}", exc_info=True)
            yield f"data: {json.dumps({'type': 'error', 'detail': str(err)})}\n\n"

    return StreamingResponse(
        sse_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/v1/chat/completions", response_model=None)
async def openai_chat_completion(
    req: OpenAICompletionRequest, x_user_id: str | None = Header(None, alias="X-User-ID")
) -> OpenAICompletionResponse | StreamingResponse:
    """OpenAI-compatible endpoint for chat completions."""
    user_id = x_user_id or get_active_athlete_id()
    log.info(f"📩 Incoming request | User: {user_id} | Model: {req.model} | Stream: {req.stream}")

    # Extract user messages for the agent
    user_messages = [msg for msg in req.messages if msg.role == "user"]
    if not user_messages:
        raise HTTPException(status_code=400, detail="No user message provided.")

    last_query = user_messages[-1].content
    initial_state = {"messages": [HumanMessage(content=last_query)], "user_id": user_id}

    # Add config for checkpointer (required for MemorySaver)
    # Langfuse: inject callback handler to trace this agent run end-to-end.
    session_id = f"session-{user_id}"
    langfuse_cb = get_langfuse_callback(
        session_id=session_id,
        user_id=user_id,
        tags=["chat", "openai-compat"],
    )
    callbacks = [langfuse_cb] if langfuse_cb else []
    config: RunnableConfig = {
        "configurable": {"thread_id": user_id},
        "callbacks": callbacks,
        "metadata": {
            "langfuse_session_id": session_id,
            "langfuse_user_id": user_id,
            "langfuse_tags": ["chat", "openai-compat"],
            "session_id": session_id,
            "user_id": user_id,
        },
    }

    # 1. Handle Streaming Mode
    if req.stream:

        async def event_generator() -> AsyncIterator[str]:
            completion_id = f"chatcmpl-{int(time.time())}"
            created_time = int(time.time())

            async for event in graph.astream_events(
                cast(Any, initial_state), version="v2", config=config
            ):
                kind = event["event"]
                tags = event.get("tags", [])

                # Only stream tokens from the analyzer LLM
                if kind == "on_chat_model_stream" and "analyzer_llm" in tags:
                    content = event["data"]["chunk"].content
                    if isinstance(content, str) and content:
                        chunk = {
                            "id": completion_id,
                            "object": "chat.completion.chunk",
                            "created": created_time,
                            "model": req.model,
                            "choices": [
                                {"index": 0, "delta": {"content": content}, "finish_reason": None}
                            ],
                        }
                        yield f"data: {json.dumps(chunk)}\n\n"

            # Final "stop" chunk
            yield f"data: {json.dumps({'id': completion_id, 'object': 'chat.completion.chunk', 'created': created_time, 'model': req.model, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]})}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    # 2. Handle Non-Streaming Mode
    try:
        result = await graph.ainvoke(cast(Any, initial_state), config=config)

        # Find the last AI message that actually has content (ignoring internal nodes like memory_extractor)
        ai_reply = ""
        for msg in reversed(result["messages"]):
            if msg.type == "ai" and msg.content:
                # Skip internal messages
                if msg.additional_kwargs.get("is_memory_extraction") or msg.additional_kwargs.get(
                    "is_ds_report"
                ):
                    continue

                # If it's a list (rich response), join it
                if isinstance(msg.content, list):
                    text_parts = [
                        item if isinstance(item, str) else item.get("text", "")
                        for item in msg.content
                    ]
                    ai_reply = "\n".join(filter(None, text_parts))
                else:
                    ai_reply = str(msg.content)

                # If we found a non-empty AI response, we're done
                if ai_reply.strip():
                    break

        if not ai_reply:
            log.warning("⚠️ No meaningful AI response found in graph state.")
            ai_reply = "The coach prepared a report but it was empty. Please try again."

        return OpenAICompletionResponse(
            model=req.model,
            choices=[
                OpenAICompletionResponseChoice(
                    index=0,
                    message=OpenAIChatMessage(role="assistant", content=ai_reply),
                    finish_reason="stop",
                )
            ],
        )
    except HTTPException:
        raise
    except Exception as e:
        log.error(f"❌ LangGraph invocation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    import uvicorn

    _api_host = os.getenv("API_HOST", "127.0.0.1")
    _api_port = int(os.getenv("API_PORT", "8000"))
    _api_reload = os.getenv("API_RELOAD", "false").lower() in ("true", "1", "yes")
    uvicorn.run("main:app", host=_api_host, port=_api_port, reload=_api_reload)
