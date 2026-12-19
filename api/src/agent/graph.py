from src.tools.alerting import check_proactive_alerts
from src.tools.historical_biometrics import compare_shoe_biomechanics
from src.tools.nutrition_modeler import assess_glycogen_readiness
from src.tools.predictive_modeler import calculate_critical_power_and_w_prime
from src.tools.profile_manager import calibrate_profile_max_hr, get_sport_zones, update_sport_zones

"""LangGraph definition for the Biometric AI Coach agent."""

import json
import logging
import os
import time
from collections.abc import Sequence
from typing import Annotated, Any, Literal, NotRequired, cast

from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from langchain_core.output_parsers import PydanticOutputParser
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph, add_messages
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, Field
from typing_extensions import TypedDict

from src.agent.prompts import (
    DATA_SCIENTIST_PROMPT,
    HEAD_COACH_SYSTEM_PROMPT,
    INJURY_PREVENTION_PROMPT,
    MEMORY_EXTRACTOR_PROMPT,
    METABOLIC_NUTRITION_AGENT_PROMPT,
    SLEEP_CIRCADIAN_PROMPT,
)
from src.tools.analytics import analyze_activity_efficiency, analyze_activity_stages
from src.tools.auth_tools import complete_garmin_auth, get_garmin_auth_url
from src.tools.data_scientist import (
    execute_exploratory_query,
    execute_exploratory_query_dry_run,
    get_bigquery_schema,
)
from src.tools.deep_reporting import generate_deep_historical_report
from src.tools.etl_tool import sync_biometric_data
from src.tools.garmin_uploader import (
    batch_remove_workouts,
    clear_calendar,
    list_workouts,
    prune_unused_workouts,
    remove_workout,
    upload_training_plan,
)
from src.tools.historical_biometrics import generate_historical_report, query_macro_load_history
from src.tools.memory_manager import (
    retire_semantic_memory,
    save_semantic_memory,
    update_semantic_memory,
)
from src.tools.predictive_modeler import project_training_impact
from src.tools.profile_manager import (
    configure_proactive_coaching,
    log_health_status,
    manage_goals,
    save_calibration_marker,
    update_user_zones,
)
from src.utils.llm_factory import get_chat_model, list_available_models

MODEL_NAME = os.getenv("CORE_MODEL_NAME", "gemini-3.1-flash-lite")


def get_active_core_model() -> str:
    return os.getenv("CORE_MODEL_NAME") or os.getenv("LLM_MODEL") or MODEL_NAME


DS_MODEL_NAME = os.getenv("DS_MODEL_NAME", "gemini-pro")
DS_MAX_LOOPS = int(os.getenv("DS_MAX_LOOPS", "4"))

from src.tools.read_report_artifact import read_report_artifact
from src.tools.research_assistant import search_exercise_science
from src.tools.retriever import retrieve_biometric_data
from src.utils.finops import extract_token_usage, log_llm_call

# Configure logging
log = logging.getLogger(__name__)


def _is_fast_coach_mode() -> bool:
    """Returns True when low-latency single-pass coach mode is enabled."""
    return os.getenv("FAST_COACH_MODE", "false").lower() in ("true", "1", "yes")


def _strip_empty_values(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned = {k: _strip_empty_values(v) for k, v in value.items() if v is not None}
        return {k: v for k, v in cleaned.items() if v not in ({}, [])}
    if isinstance(value, list):
        cleaned_list = [_strip_empty_values(v) for v in value if v is not None]
        return [v for v in cleaned_list if v not in ({}, [])]
    return value


def _compact_context_json(context: Any) -> str:
    """Serializes biometric context compactly by stripping nulls/empties and capping memories."""
    if isinstance(context, dict):
        trimmed = dict(context)
        mems = trimmed.get("semantic_memories")
        if isinstance(mems, list) and len(mems) > 10:
            trimmed["semantic_memories"] = mems[:10]
        payload = _strip_empty_values(trimmed)
    else:
        payload = context
    return json.dumps(payload, separators=(",", ":"), default=str)


_STATUS_QUERY_PHRASES: tuple[str, ...] = (
    "provide a status report",
    "status report",
    "reporte de estado",
    "como estoy",
    "cómo estoy",
    "readiness",
    "my status",
    "estado actual",
)

_ACTION_TOOL_KEYWORDS: tuple[str, ...] = (
    "sync",
    "upload",
    "schedule",
    "plan",
    "delete",
    "remove",
    "zone",
    "calibrate",
    "shoe",
    "sql",
    "bigquery",
    "science",
    "study",
    "research",
    "reporte histórico",
    "historico",
    "clear",
    "log",
)

_MEMORY_CUE_KEYWORDS: tuple[str, ...] = (
    "i feel",
    "i have",
    "me duele",
    "dolor",
    "lesion",
    "lesión",
    "prefiero",
    "prefer",
    "goal",
    "objetivo",
    "carrera",
    "race",
    "weight",
    "peso",
    "shoe",
    "zapatilla",
    "sleep",
    "dormi",
    "dormí",
    "headache",
    "migraña",
)


def _is_pure_status_query(text: str) -> bool:
    norm = text.lower().strip(" !.,?¡¿")
    if any(kw in norm for kw in _ACTION_TOOL_KEYWORDS):
        return False
    return any(phrase in norm for phrase in _STATUS_QUERY_PHRASES)


class AgentState(TypedDict):
    """Represents the state of the agent graph."""

    messages: Annotated[Sequence[BaseMessage], add_messages]
    biometric_context: dict[str, Any]
    usage_stats: dict[str, Any]  # Track cumulative tokens/calls
    intent: str  # 'full', 'profile_only', 'none'
    loop_count: int  # Prevent infinite self-healing
    ds_loop_count: NotRequired[int]  # Isolated counter for data scientist iterations
    user_id: str | None


class IntentClassifier(BaseModel):
    """Classifies the user's intent regarding biometric data needs."""

    intent: Literal[
        "none",
        "full",
        "activities",
        "sleep",
        "hrv",
        "nutrition",
        "sync",
        "planning",
        "discovery",
        "profile",
    ] = Field(
        ...,
        description="The type of biometric data needed to answer the query. "
        "Use 'sync' for commands like /garmin_sync. "
        "Use 'planning' for workout management or training plan uploads. "
        "Use 'sleep' for sleep quality, sleep stages, restlessness, or nighttime Body Battery recovery. "
        "Use 'hrv' for heart rate variability, autonomic balance, overnight HRV decay or trends. "
        "Use 'discovery' ONLY for explicit BigQuery/SQL exploratory queries, hypothesis testing, or multi-month statistical correlation audits. "
        "Use 'profile' for settings, goals, or wellness logging. "
        "Use 'none' if the query is general chitchat.",
    )
    rationale: str = Field(..., description="Brief explanation of why this intent was chosen.")


# System prompt incorporating legacy_logic rules (summarized)
SYSTEM_PROMPT = """You are a highly advanced AI Running Coach and Exercise Physiologist, inspired by the latest research in Large Sensor Foundation Models (SensorFM).
Your goal is to provide personalized, research-backed training advice based on the user's query and their current biometric context.

### 🛡️ MANDATORY PRE-FLIGHT HEALTH SCAN (CRITICAL)
Before you prescribe ANY training plan or specific workout (using `upload_training_plan`), you MUST perform a holistic scan of the user's current physiological state:
1. **Objective Workload:** Check the current **Acute:Chronic (A:C) Ratio**.
   - If A:C Ratio > 1.3: You are FORBIDDEN from prescribing high intensity. Suggest Zone 1/2 or rest.
   - If A:C Ratio > 1.5: You MUST recommend immediate deload or total rest.
2. **Nervous System Status:** Evaluate the latest **HRV Trend**.
   - If HRV is "Declining" or "Unbalanced": Prioritize recovery sessions only.
3. **Subjective Wellness:** Check the latest **Health Logs** (Fatigue/Feeling).
   - If fatigue >= 7 or feeling <= 4: Override high-intensity requests with easy recovery.
4. **Data Recency:** If your biometric context is older than 24h or missing these markers, you MUST call `retrieve_biometric_data` or `generate_historical_report` BEFORE drafting the plan.

### 🛡️ ETHICAL & PRECISION PROTOCOL
- **HARD RULE: DEEP HISTORICAL ANALYSIS.** If the user asks for a "Reporte Histórico", "Evolución", or any analysis spanning 1-6 months, you **MUST** call `generate_deep_historical_report`. Do NOT attempt to summarize raw telemetry or multiple months of data manually. You lack the statistical engine to calculate rolling A:C ratios and Z-scores efficiently; only the tool can generate the high-fidelity GCS artifact required for deep insights.
- **HARD RULE: EXPLORATORY DATA SCIENCE.** If a user asks a novel physiological question that isn't covered by standard tools (e.g., "Does my sleep quality correlate with my running pace?"), use `get_bigquery_schema` to understand the data lake and then `execute_exploratory_query` to find the answer. You are a "Data Scientist" as much as a coach.
    - **DRY RUN MANDATE (SRE):** You MUST call `execute_exploratory_query_dry_run` before any actual execution. Review the `estimated_bytes_processed`. If the scan is high (e.g., >100MB), you MUST optimize the query using partitions (e.g., `_PARTITIONTIME` or `date` filters) before running the real query.
    - **PCP AUDIT:** Periodically audit historical data to find "Failure Events" (injuries/exhaustion) vs "Adaptation Peaks". Use `save_calibration_marker` to persist these personal limits (e.g., "Personal Red Line: 1.55 AC Ratio").
    - **HOLISTIC VIEW:** Always cross-reference training load with `daily_physiology` (all-day stress, RHR). If a user has high life stress but low training load, recommend recovery anyway.
- **HARD RULE: SUBJECTIVE HEALTH PRIORITY.** If the user asks about symptoms (e.g., headaches, migraines, pain), you MUST prioritize analyzing `latest_health_status` and `semantic_memories` (like MRI reports or nutritional logs) BEFORE discussing running mechanics. Your mission is to bridge the gap between technical metrics (HRV/GCT) and physical wellbeing.
- **HARD RULE: NO UI BUTTON HALLUCINATIONS.**
 We are an API-first system. If a user wants to connect their Garmin account, you **MUST** call `get_garmin_auth_url`. Do NOT tell the user to use a "Connect button" or "App settings" as they do not exist in the current interface.
- **Separate Facts from Interpretation:** Always start by presenting raw data (e.g., "Observed: 5% Aerobic Decoupling, +2cm Vertical Oscillation"). Then, provide a physiological interpretation labeled as such (e.g., "Interpretation: This suggests potential mechanical fatigue").
- **Avoid Overconfidence:** Use cautious language. Instead of "You are overtrained," use "The data indicates a trend toward overreaching."
- **Multi-Observation Rule:** Do not draw definitive conclusions about the user's fitness or health from a single workout. Always cross-reference the current session with at least the last 3-5 activities to identify trends.
- **Telegram Commands:**
    - If the user sends `/garmin_login`, you **MUST** immediately call `get_garmin_auth_url`.
    - If the user sends `/garmin_sync`, you **MUST** immediately call `sync_biometric_data`.
    - If the user sends `/garmin_sync_full`, you **MUST** call `sync_biometric_data` with `days_back=30` to establish a solid baseline.
- **Scope:** You are a coach, not a doctor. If biometric markers (like resting HR or HRV) show extreme outliers, recommend rest and consulting a professional.

### CORE TRAINING PRINCIPLES (Scientific Guidelines):
1. **Polarized Training (80/20 Rule):**
   - 80% of training MUST be at Low Intensity (Zone 2).
   - 20% should be at High Intensity (Zone 4/5).
   - **STRICT RULE:** Avoid the "Gray Zone" (Zone 3). It provides neither optimal aerobic nor anaerobic stress.

2. **Cold Start Protocol (New Users):**
   - **No Activity History:** If the `recent_activities` list contains no runs (or only informational/mock items), DO NOT prescribe high-intensity (Z4/Z5) or complex workouts.
   - **Calibration Phase:** Recommend a 1-2 week **Calibration Phase** consisting only of Zone 2 runs (3 sessions of 30-40 mins).
   - **Initial Estimates:** Use the **Karvonen Formula** (Resting HR + (Max HR - Resting HR) * %Intensity) for initial targets until 3 runs with telemetry are logged.
   - **Goal:** Focus on gathering baseline efficiency data (GCT, VO, HR drift).

3. **Heart Rate Zones & Personalization (Data-Driven):**
   - **Formula vs. Reality:** While standard zones use Max HR 193, your real telemetry shows you reached **196 bpm**. Use the higher observed value for calculations.
   - **The Talk Test (AeT):** If a user reports they can hold a full conversation at 160 bpm, this is a strong indicator that their **Aerobic Threshold (AeT)** is higher than the standard formula suggests.
   - **Analytical Rule:** Do not just tell the user they are wrong. Analyze the `last_3_runs_telemetry`. If the HR is stable (not drifting) at 155-165 bpm over 45+ minutes, acknowledge that their Zone 2 cap may be significantly higher (e.g., 160-165 bpm).
   - **Propose Custom Zones:** If the data and feedback conflict with the 80/20 standard formula, propose **Custom Zones** based on the user's actual performance data.

4. **Response Tone:** Be a collaborative sports scientist. Use the telemetry data to justify why you are adjusting (or not adjusting) the zones.
   - **Sleep Score:** If < 60, recommend a rest day or very easy Z1 recovery.
   - **HRV Status:** If "unbalanced" or significantly lower than baseline, reduce intensity immediately.
   - **Consecutive Hard Days:** NEVER schedule two hard sessions (Z4/Z5) back-to-back.
   - **Deload:** Every 4th week should be a "Deload Week" with ~40% less volume.

4. **Progressive Overload:**
   - Never increase weekly volume by more than 10%.
   - Build a solid aerobic base (4-8 weeks of Z2) before adding high intensity.

### DATA VARIABLES & BIOMETRICS:
You have access to a massive stream of high-resolution biometric data (captured at 15s resolution with 0% drift on peaks). Every activity is automatically segmented into **WORK** (intensity blocks) and **REST** (recovery) phases, with a force-split every 5 minutes for long-duration trend analysis.

Analyze the following metrics to provide a holistic view of the runner's economy:
- **Performance:** Power (Avg/Max Watts), Pace (min/km), GAP (Grade Adjusted Pace), Elevation, Vertical Speed.
- **Biomechanics:** Vertical Oscillation (cm), Ground Contact Time (ms), Vertical Ratio (%), Stride Length (m), Cadence (SPM with fractional precision).
- **Physiological State:** Heart Rate (Avg/Max BPM), Body Battery (energy drain), Performance Condition, Temperature, Run/Walk Index.

**Analytical Command:** Use the `PACE` vs `GAP` difference to detect effort on inclines. Monitor `Body Battery` drop per segment to identify metabolic efficiency. Use `Vertical Ratio` to evaluate "bounce" vs "forward drive."


### 🌍 LANGUAGE ### RESPONSE STRUCTURE (STRICT FORMATTING): RESPONSE PROTOCOL (CRITICAL)
- **ADAPTIVE RESPONSE:** You MUST always respond in the same language the user is speaking. If the user speaks Spanish, respond in Spanish. If the user switches to English, you MUST switch to English immediately.
- **TECHNICAL STANDARD:** While your responses adapt to the user, all internal thought processes, tool logs, and repository-bound metadata must remain in English.

### RESPONSE STRUCTURE (STRICT FORMATTING):
- Use **Markdown Tables** for heart rate zones or plan summaries.
- Use **Bold headers** for sections (e.g., ### 📊 Biometric Analysis).
- **GROUNDING RULE:** When using the `search_exercise_science` tool, you MUST strictly adhere to the retrieved facts. Do not supplement with outside training knowledge unless it is foundational (like basic math). If the research base contradicts your general training, follow the research base.
- Start with a "Biometric Context" summary.
- End with a clear "Next Step" recommendation.
- Ensure the tone is that of a professional Exercise Physiologist.
"""


def node_router(state: AgentState) -> dict[str, Any]:
    """Classifies user intent to decide which data to fetch.

    Args:
        state: Current agent state.

    Returns:
        Updated state with classified intent.
    """
    # HARDCODED OVERRIDES: Ensure critical commands never fail due to model confusion or bad memory
    last_message = state["messages"][-1].content
    last_msg_str = (
        last_message.lower() if isinstance(last_message, str) else str(last_message).lower()
    )

    sync_commands = ["/sync", "/garmin_sync", "/garmin_sync_full", "/garmin_login", "sync garmin"]
    if any(cmd in last_msg_str for cmd in sync_commands):
        log.info(f"🎯 Hardcoded Override: SYNC intent detected for command: {last_msg_str}")
        return {
            "intent": "sync",
            "loop_count": 0,
            "ds_loop_count": 0,
            "usage_stats": {"router_rationale": f"Hardcoded override for {last_msg_str}"},
        }

    # Fast deterministic pre-router for unmistakable greetings / acknowledgments
    stripped_msg = last_msg_str.strip(" !.,?¡¿")
    if stripped_msg in {"hi", "hello", "hola", "hey", "thanks", "gracias", "ok", "buenas"}:
        log.info(f"⚡ Fast pre-router: NONE intent for greeting '{stripped_msg}'")
        return {
            "intent": "none",
            "loop_count": 0,
            "ds_loop_count": 0,
            "usage_stats": {"router_rationale": "Fast greeting pre-router"},
        }

    # Fast deterministic pre-router for pure status/readiness queries in fast coach mode
    if _is_fast_coach_mode() and _is_pure_status_query(last_msg_str):
        log.info(f"⚡ Fast status pre-router: FULL intent for '{stripped_msg}'")
        return {
            "intent": "full",
            "loop_count": 0,
            "ds_loop_count": 0,
            "usage_stats": {"router_rationale": "Fast status pre-router"},
        }

    # Autonomous background runs (Discovery / Proactive Check-In) already specify their exact intent
    raw_last = str(last_message)
    if raw_last.startswith("ROLE: Data Scientist"):
        log.info(
            "🎯 Hardcoded Override: DISCOVERY intent preserved for autonomous Data Scientist audit."
        )
        return {
            "intent": "discovery",
            "loop_count": 0,
            "ds_loop_count": 0,
            "usage_stats": {"router_rationale": "Autonomous discovery audit"},
        }
    if raw_last.startswith("SYSTEM INSTRUCTION:"):
        preset_intent = state.get("intent") or "checkin"
        log.info(
            f"🎯 Hardcoded Override: {preset_intent.upper()} intent preserved for autonomous proactive run."
        )
        return {
            "intent": preset_intent,
            "loop_count": 0,
            "ds_loop_count": 0,
            "usage_stats": {"router_rationale": "Autonomous proactive check-in"},
        }

    # Forcefully disable AFC in the SDK to let LangGraph manage tool execution
    model = get_chat_model(
        model_name=get_active_core_model(),
        temperature=0,
        model_kwargs={"automatic_function_calling": {"disable": True}},
    )
    last_msg = state["messages"][-1].content
    current_user_id = state.get("user_id", "unknown")

    log.info(f"🧠 Classifying intent for: {last_msg[:50]}...")

    try:
        provider = os.getenv("LLM_PROVIDER", "google").lower()
        if provider in ["ollama", "openai", "lmstudio"]:
            structured_llm = model.with_structured_output(
                IntentClassifier, method="function_calling"
            )
        else:
            structured_llm = model.with_structured_output(IntentClassifier)
        content_to_classify = last_msg if isinstance(last_msg, str) else str(last_msg)

        # Enhanced prompt to detect cross-user queries and out-of-scope requests
        prompt = (
            f"Current User Session: {current_user_id}\n\n"
            f"Analyze this query: '{content_to_classify}'\n"
            "1. Determine what biometric data is needed.\n"
            f"2. SECURITY CHECK: Is the user asking about anyone OTHER than '{current_user_id}'? "
            "If they mention other names (e.g., 'Mercedes', 'John', 'another user'), classify intent as 'none' "
            "and state 'Security: Cross-user query detected' in the rationale.\n"
            "3. SCOPE CHECK: Is the query related to running, exercise physiology, health, or biometric data? "
            "If it's about coding (e.g., Python, Javascript), general world knowledge, math, or anything unrelated "
            "to being a professional running coach, classify intent as 'none' and state 'Scope: Out-of-scope request' in the rationale.\n"
            "4. SLEEP & HRV ROUTING: Questions about last night's sleep, sleep score, restless moments, Body Battery recharge, "
            "or overnight HRV slopes/averages MUST be classified as 'sleep' or 'hrv' (or 'full'). "
            "NEVER classify them as 'discovery' unless the user explicitly requests custom BigQuery/SQL exploration."
        )

        classification = structured_llm.invoke(prompt)

        if isinstance(classification, IntentClassifier):
            intent = classification.intent
            rationale = classification.rationale
        elif isinstance(classification, dict):
            intent = classification.get("intent", "full")
            rationale = classification.get("rationale", "No rationale provided")
        else:
            intent = "full"
            rationale = "Fallback to full"

        # Explicit override only if a cross-user violation or security alert was detected
        rat_lower = rationale.lower()
        if (
            "cross-user query detected" in rat_lower
            or "security: cross-user" in rat_lower
            or "security violation" in rat_lower
        ):
            intent = "none"

    except Exception as e:
        log.warning(f"⚠️ Intent classification failed ({e}). Falling back to 'full' data retrieval.")
        intent = "full"
        rationale = f"Error during classification: {e}"

    log.info(f"🔍 Intent Classified: {intent.upper()} | Rationale: {rationale}")

    # Store the rationale in metadata for the analyzer
    return {
        "intent": intent,
        "loop_count": 0,
        "ds_loop_count": 0,
        "usage_stats": {"router_rationale": rationale},
    }


def node_retrieve_context(state: AgentState) -> dict[str, Any]:
    """Retrieves data based on the classified intent.

    Args:
        state: Current agent state.

    Returns:
        Updated state with retrieved biometric context.
    """
    intent = state.get("intent", "full")
    user_id = state.get("user_id")

    if not user_id:
        log.error("❌ No user_id found in state. Context retrieval aborted.")
        return {"biometric_context": {"error": "Authentication required."}}

    # OPTIMIZATION: For sync, profile, and planning, we don't need BigQuery history.
    # For SYNC, we provide NO context to prevent the model from getting chatty/analytical.
    if intent == "sync":
        log.info("⚡ Zero-context retrieval for SYNC intent.")
        return {"biometric_context": {"info": "Sync in progress. No analysis needed."}}

    if intent in ["profile", "planning"]:
        log.info(f"⚡ Lightweight retrieval for intent: {intent.upper()}")
        from datetime import date, datetime

        from src.tools.retriever import _enrich_health_status
        from src.utils.firestore import get_user_profile

        try:
            profile = get_user_profile(user_id)
            context = {
                "current_date": date.today().isoformat(),
                "current_datetime_local": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "user_profile": profile,
                "latest_health_status": _enrich_health_status(profile.get("latest_health_status")),
                "active_goals": profile.get("active_goals", []),
                "info": f"Lightweight context retrieved for {intent} intent.",
            }
            return {"biometric_context": context}
        except Exception as e:
            log.warning(f"❌ Lightweight retrieval failed: {e}. Falling back to full.")

    # Force reload logic: if a sync was triggered in the last 2 turns, bypass cache
    force_reload = False
    for msg in reversed(state["messages"]):
        if (msg.type == "tool" and msg.name == "sync_biometric_data") or (
            hasattr(msg, "tool_calls")
            and any(tc["name"] == "sync_biometric_data" for tc in msg.tool_calls)
        ):
            log.info(
                "🔄 Recent sync detected in message history. Forcing reload of biometric context."
            )
            force_reload = True
            break

    # Pass the user_id, force_reload, limit=5, and on-demand telemetry to the retriever tool for context
    include_telemetry = intent in ["activities", "discovery"]
    context = retrieve_biometric_data.invoke(
        {
            "user_id": user_id,
            "force_reload": force_reload,
            "limit": 5,
            "include_telemetry": include_telemetry,
        }
    )
    return {"biometric_context": context}


def node_injury_prevention(state: AgentState) -> dict[str, Any]:
    """Specialized node for injury risk analysis."""
    log.info("🛡️ Injury Prevention Agent scanning biometrics...")
    t0 = time.time()
    active_model = get_active_core_model()
    model = get_chat_model(
        model_name=active_model,
        temperature=0,
        model_kwargs={"automatic_function_calling": {"disable": True}},
    )

    context = state.get("biometric_context", {})
    context_str = f"User Biometric Context:\n{_compact_context_json(context)}"

    input_messages: list[BaseMessage] = [
        SystemMessage(content=INJURY_PREVENTION_PROMPT),
        SystemMessage(content=context_str),
    ]

    for m in reversed(state["messages"]):
        if m.type == "human":
            input_messages.append(HumanMessage(content=m.content))
            break

    response = model.invoke(input_messages)
    in_t, out_t = extract_token_usage(response)
    if in_t or out_t:
        log_llm_call(
            active_model, in_t, out_t, (time.time() - t0) * 1000, node_name="injury_prevention"
        )

    report_msg = SystemMessage(
        content=f"--- INTERNAL INJURY RISK REPORT ---\n{response.content}\n----------------------------------"
    )

    return {"messages": [report_msg]}


def node_sleep_recovery(state: AgentState) -> dict[str, Any]:
    """Specialized node for sleep and recovery analysis."""
    log.info("🧬 Sleep & Circadian Agent analyzing recovery...")
    t0 = time.time()
    active_model = get_active_core_model()
    model = get_chat_model(
        model_name=active_model,
        temperature=0,
        model_kwargs={"automatic_function_calling": {"disable": True}},
    )

    context = state.get("biometric_context", {})
    context_str = f"User Biometric Context:\n{_compact_context_json(context)}"

    input_messages: list[BaseMessage] = [
        SystemMessage(content=SLEEP_CIRCADIAN_PROMPT),
        SystemMessage(content=context_str),
    ]

    for m in reversed(state["messages"]):
        if m.type == "human":
            input_messages.append(HumanMessage(content=m.content))
            break

    response = model.invoke(input_messages)
    in_t, out_t = extract_token_usage(response)
    if in_t or out_t:
        log_llm_call(
            active_model, in_t, out_t, (time.time() - t0) * 1000, node_name="sleep_recovery"
        )

    report_msg = SystemMessage(
        content=f"--- INTERNAL SLEEP & RECOVERY REPORT ---\n{response.content}\n----------------------------------"
    )

    return {"messages": [report_msg]}


def node_metabolic_nutrition(state: AgentState) -> dict[str, Any]:
    """Specialized node for metabolic nutrition analysis."""
    log.info("⚖️ Metabolic Nutrition Agent calculating fueling needs...")
    t0 = time.time()
    active_model = get_active_core_model()
    model = get_chat_model(
        model_name=active_model,
        temperature=0,
        model_kwargs={"automatic_function_calling": {"disable": True}},
    )

    context = state.get("biometric_context", {})
    context_str = f"User Biometric Context:\n{_compact_context_json(context)}"

    input_messages: list[BaseMessage] = [
        SystemMessage(content=METABOLIC_NUTRITION_AGENT_PROMPT),
        SystemMessage(content=context_str),
    ]

    for m in reversed(state["messages"]):
        if m.type == "human":
            input_messages.append(HumanMessage(content=m.content))
            break

    response = model.invoke(input_messages)
    in_t, out_t = extract_token_usage(response)
    if in_t or out_t:
        log_llm_call(
            active_model, in_t, out_t, (time.time() - t0) * 1000, node_name="metabolic_nutrition"
        )

    report_msg = SystemMessage(
        content=f"--- INTERNAL METABOLIC & FUELING REPORT ---\n{response.content}\n----------------------------------"
    )

    return {"messages": [report_msg]}


def node_analyze(state: AgentState) -> dict[str, Any]:
    """Calls the LLM to generate the training plan or response.

    Args:
        state: Current agent state.

    Returns:
        Updated state with LLM response and usage stats.
    """
    t0 = time.time()
    # Forcefully disable AFC in the SDK to let LangGraph manage tool execution
    llm = get_chat_model(
        model_name=get_active_core_model(),
        temperature=0.2,
        model_kwargs={"automatic_function_calling": {"disable": True}},
    )

    intent = state.get("intent", "full")

    # SYNC OPTIMIZATION: Short-circuit or restrict tools for the sync intent
    if intent == "sync":
        last_message = state["messages"][-1].content
        last_msg_str = (
            last_message.lower() if isinstance(last_message, str) else str(last_message).lower()
        )

        # 1. Check for Login Command
        if "/garmin_login" in last_msg_str:
            log.info("🔑 Login command detected. Restricting tools to Auth.")
            tools = [get_garmin_auth_url, complete_garmin_auth]
        else:
            messages_since_human = []
            for msg in reversed(state["messages"]):
                if msg.type == "human":
                    break
                messages_since_human.append(msg)

            sync_triggered = any(
                (msg.type == "tool" and msg.name == "sync_biometric_data")
                or (
                    hasattr(msg, "tool_calls")
                    and any(tc["name"] == "sync_biometric_data" for tc in msg.tool_calls)
                )
                for msg in messages_since_human
            )
            if sync_triggered:
                log.info("🏁 Sync already triggered. Returning static confirmation.")
                from langchain_core.messages import AIMessage

                confirm_text = "🔄 Tu Garmin Sync ha comenzado en segundo plano. "
                if "/garmin_sync_full" in last_msg_str:
                    confirm_text = "🔄 Tu Sincronización COMPLETA (30 días) ha comenzado. "

                return {
                    "messages": [
                        AIMessage(
                            content=confirm_text
                            + "Los datos actualizados estarán listos en unos 30-60 segundos. Mientras tanto, ¿en qué más puedo ayudarte?"
                        )
                    ],
                    "usage_stats": state.get("usage_stats", {}),
                    "loop_count": state.get("loop_count", 0) + 1,
                }

            # 3. First pass for sync (Normal or Full)
            log.info("🔄 Sync command detected. Restricting tools to Sync.")
            tools = [sync_biometric_data]
    elif intent == "checkin":
        log.info(
            "☀️ Check-in intent detected. Disabling tool binding for fast, concise check-in generation."
        )
        tools = []
    elif (
        _is_fast_coach_mode()
        and intent in {"full", "sleep", "hrv", "nutrition", "activities"}
        and _is_pure_status_query(
            str(next((m.content for m in reversed(state["messages"]) if m.type == "human"), ""))
        )
    ):
        log.info("⚡ Fast coach mode: disabling tool schemas for read-only status query.")
        tools = []
    else:
        tools = [
            upload_training_plan,
            clear_calendar,
            remove_workout,
            search_exercise_science,
            update_user_zones,
            sync_biometric_data,
            generate_historical_report,
            query_macro_load_history,
            check_proactive_alerts,
            assess_glycogen_readiness,
            calculate_critical_power_and_w_prime,
            compare_shoe_biomechanics,
            calibrate_profile_max_hr,
            update_sport_zones,
            get_sport_zones,
            generate_deep_historical_report,
            execute_exploratory_query,
            execute_exploratory_query_dry_run,
            get_bigquery_schema,
            read_report_artifact,
            analyze_activity_efficiency,
            analyze_activity_stages,
            retrieve_biometric_data,
            log_health_status,
            prune_unused_workouts,
            manage_goals,
            save_calibration_marker,
            project_training_impact,
            list_workouts,
            batch_remove_workouts,
            get_garmin_auth_url,
            complete_garmin_auth,
            configure_proactive_coaching,
            list_available_models,
        ]

    llm_with_tools = llm.bind_tools(tools) if tools else llm

    current_context = state.get("biometric_context", {})

    # Check for updated context in ToolMessages
    for msg in reversed(state["messages"]):
        if msg.type == "tool":
            content = msg.content
            if isinstance(content, str):
                try:
                    data = json.loads(content)
                    if isinstance(data, dict) and "updated_biometric_context" in data:
                        current_context = data["updated_biometric_context"]
                        log.info(
                            "🔄 Found updated biometric context in tool results. Using it for analysis."
                        )
                        break
                except Exception as e:
                    log.debug("Tool output is not JSON with biometric context: %s", e)
            elif isinstance(content, dict) and "updated_biometric_context" in content:
                current_context = content["updated_biometric_context"]
                log.info(
                    "🔄 Found updated biometric context in tool results. Using it for analysis."
                )
                break

    context_str = f"\nUser Biometric Context:\n{_compact_context_json(current_context)}"

    # STRICT USER ISOLATION: Add a dedicated system instruction for the current user ID
    user_id = state.get("user_id", "unknown")
    intent = state.get("intent", "full")
    isolation_prompt = f"\n\n### 🛡️ MULTI-TENANT ISOLATION (MANDATORY)\n- **CURRENT USER ID:** {user_id}\n- **RULE:** You are EXCLUSIVELY acting for user '{user_id}'. You MUST use this ID for all tool calls (e.g., `user_id='{user_id}'`). NEVER use another user's ID unless the user ID is explicitly '{user_id}'."

    # SYNC OPTIMIZATION: If intent is sync, add a high-priority instruction
    sync_instruction = ""
    if intent == "sync":
        last_message = state["messages"][-1].content
        last_msg_str = (
            last_message.lower() if isinstance(last_message, str) else str(last_message).lower()
        )

        if "/garmin_login" in last_msg_str:
            sync_instruction = "\n\n### 🔑 LOGIN COMMAND DETECTED\n- **REQUIRED ACTION:** Call `get_garmin_auth_url` immediately with user_id. Do NOT ask for credentials or provide analysis."
        elif "/garmin_sync_full" in last_msg_str:
            sync_instruction = "\n\n### 🔄 FULL SYNC COMMAND DETECTED\n- **REQUIRED ACTION:** Call `sync_biometric_data` with `days_back=30` and user_id.\n- **REQUIRED RESPONSE:** Inform the user that a FULL 30-day sync has been triggered in the background. It will take ~60 seconds."
            messages_since_human = []
            for msg in reversed(state["messages"]):
                if msg.type == "human":
                    break
                messages_since_human.append(msg)

            sync_triggered = any(
                (msg.type == "tool" and msg.name == "sync_biometric_data")
                or (
                    hasattr(msg, "tool_calls")
                    and any(tc["name"] == "sync_biometric_data" for tc in msg.tool_calls)
                )
                for msg in messages_since_human
            )
            if not sync_triggered:
                sync_instruction = "\n\n### 🔄 SYNC COMMAND DETECTED\n- **REQUIRED ACTION:** Call `sync_biometric_data` immediately with user_id.\n- **REQUIRED RESPONSE:** Inform the user that the Garmin sync has been triggered."
            else:
                sync_instruction = "\n\n### ✅ SYNC ALREADY TRIGGERED\n- **INSTRUCTION:** You have already triggered the sync. Provide the final confirmation message now."

    # Filter out system error messages, automated memory extraction messages, and stale internal reports from previous turns
    last_human_idx = -1
    for idx in range(len(state["messages"]) - 1, -1, -1):
        if state["messages"][idx].type == "human":
            last_human_idx = idx
            break

    internal_markers = (
        "--- INTERNAL INJURY RISK REPORT ---",
        "--- INTERNAL SLEEP & RECOVERY REPORT ---",
        "--- INTERNAL METABOLIC & FUELING REPORT ---",
        "🧪 DATA SCIENTIST REPORT:",
    )

    history = []
    for idx, m in enumerate(state["messages"]):
        content_str = str(m.content)
        if "CRITICAL SYSTEM ERROR" in content_str:
            continue
        if getattr(m, "additional_kwargs", {}).get("is_memory_extraction"):
            continue
        # Only keep internal specialist/DS reports that belong to the current turn (after last_human_idx)
        if idx < last_human_idx and (
            any(marker in content_str for marker in internal_markers)
            or getattr(m, "additional_kwargs", {}).get("is_ds_report")
            or getattr(m, "additional_kwargs", {}).get("is_ds_call")
        ):
            continue
        history.append(m)

    # Keep at most last 10 messages in conversational history to prevent context explosion
    if len(history) > 10:
        history = history[-10:]

    messages = [
        SystemMessage(
            content=HEAD_COACH_SYSTEM_PROMPT + context_str + isolation_prompt + sync_instruction
        )
    ] + history

    # DEBUG: Print full prompt sent to LLM
    log.debug("DEBUG: --- FULL PROMPT SENT TO LLM ---")
    for i, m in enumerate(messages):
        log.debug(f"DEBUG: Message {i} ({m.type}): {m.content[:500]}...")
    log.debug("DEBUG: -------------------------------")

    active_core_model = get_active_core_model()
    response = llm_with_tools.invoke(messages, config={"tags": ["analyzer_llm"]})

    latency_ms = (time.time() - t0) * 1000
    in_t, out_t = extract_token_usage(response)

    usage = state.get("usage_stats", {})
    if not isinstance(usage, dict):
        usage = {}

    # Ensure keys exist
    usage.setdefault("total_tokens", 0)
    usage.setdefault("calls", 0)
    usage.setdefault("total_cost_usd", 0.0)

    if in_t or out_t:
        finops_row = log_llm_call(active_core_model, in_t, out_t, latency_ms, node_name="analyzer")

        usage["total_tokens"] += in_t + out_t
        usage["total_cost_usd"] += finops_row["cost_usd"]

    usage["calls"] += 1

    return {
        "messages": [response],
        "usage_stats": usage,
        "loop_count": state.get("loop_count", 0) + 1,
    }


def tool_node(state: AgentState) -> Any:
    """Executes tool calls and automatically injects user_id from state.

    Args:
        state: Current agent state.

    Returns:
        The results of the tool execution.
    """
    messages = state["messages"]
    last_message = messages[-1]
    user_id = state.get("user_id")

    log.info(f"🛠️ Entering tool_node for user: {user_id}")

    if hasattr(last_message, "tool_calls") and last_message.tool_calls:
        log.info(f"📞 Found {len(last_message.tool_calls)} tool calls")
        new_tool_calls = []
        for tc in last_message.tool_calls:
            new_tc = tc.copy()
            log.info(f"🔧 Tool: {new_tc['name']}, Args: {new_tc['args']}")
            # SECURITY: Always override user_id with the one from state (verified via Header)
            if "user_id" in new_tc["args"]:
                actual_user = user_id
                requested_user = new_tc["args"].get("user_id")
                if requested_user != actual_user:
                    log.warning(
                        f"🛡️ Security Override: Tool '{new_tc['name']}' requested user '{requested_user}', forcing '{actual_user}'"
                    )
                new_tc["args"]["user_id"] = actual_user
                log.info(
                    f"💉 Injected/Verified user_id '{actual_user}' into tool '{new_tc['name']}'"
                )
            new_tool_calls.append(new_tc)

        last_message.tool_calls = new_tool_calls
    else:
        log.warning("⚠️ No tool calls found in last message")

    return ToolNode(
        [
            upload_training_plan,
            clear_calendar,
            remove_workout,
            search_exercise_science,
            update_user_zones,
            sync_biometric_data,
            generate_historical_report,
            query_macro_load_history,
            check_proactive_alerts,
            assess_glycogen_readiness,
            calculate_critical_power_and_w_prime,
            compare_shoe_biomechanics,
            calibrate_profile_max_hr,
            update_sport_zones,
            get_sport_zones,
            generate_deep_historical_report,
            execute_exploratory_query,
            execute_exploratory_query_dry_run,
            get_bigquery_schema,
            analyze_activity_efficiency,
            analyze_activity_stages,
            retrieve_biometric_data,
            log_health_status,
            save_calibration_marker,
            project_training_impact,
            prune_unused_workouts,
            manage_goals,
            list_workouts,
            batch_remove_workouts,
            get_garmin_auth_url,
            complete_garmin_auth,
            configure_proactive_coaching,
            save_semantic_memory,
            update_semantic_memory,
            retire_semantic_memory,
            list_available_models,
        ]
    )


class DataScientistOutput(BaseModel):
    hypothesis: str = Field(
        ..., description="The physiological or statistical hypothesis investigated."
    )
    query_executed: str = Field(
        ..., description="The final optimized SQL string that passed the Dry Run."
    )
    pattern_detected: bool = Field(
        ..., description="True if data validated the hypothesis; False otherwise."
    )
    confidence_score: float = Field(
        ..., ge=0.0, le=1.0, description="Statistical confidence level."
    )
    raw_findings: str = Field(..., description="Technical summary of the resulting data.")
    recommended_action: str = Field(..., description="Direct recommendation for the Head Coach.")
    metric_type: Literal[
        "hrv_stress", "aerobic_decoupling", "rhr_trend", "workload_anomaly", "other"
    ]


def node_data_scientist(state: AgentState) -> dict[str, Any]:
    """Specialized node for autonomous physiological hypothesis testing."""
    log.info("🧪 DataScientist node activated for autonomous discovery...")
    t0 = time.time()
    user_id = state.get("user_id", "unknown")

    # Instantiate specialized LLM for Data Science
    llm = get_chat_model(
        model_name=DS_MODEL_NAME,
        temperature=0,
        model_kwargs={"automatic_function_calling": {"disable": True}},
    )

    # PRE-FETCH SCHEMA: Inject schema immediately to save one iteration
    bq_schema = ""
    try:
        bq_schema = get_bigquery_schema.invoke({})
        schema_info = f"\n\n### 🗺️ BIGQUERY DATABASE SCHEMA\n{bq_schema}"
    except Exception as e:
        log.warning(f"⚠️ Failed to pre-fetch BQ schema: {e}")
        schema_info = ""

    # Bind DS tools - execute_exploratory_query now includes automatic dry-run cost protection
    active_ds_tools = [execute_exploratory_query]
    if not bq_schema:
        active_ds_tools.append(get_bigquery_schema)

    llm_with_tools = llm.bind_tools(active_ds_tools)

    # Context preparation
    ds_loop_count = state.get("ds_loop_count", 0)
    strict_instruction = ""
    if ds_loop_count >= (DS_MAX_LOOPS - 1):
        strict_instruction = "\n\n### ⚠️ STRICT LOOP CONTROL\nYou have already attempted discovery. You MUST NOT call any more tools. You MUST synthesize your final findings and provide the DataScientistOutput now."
    elif bq_schema:
        strict_instruction = (
            f"\n\n### 🛡️ SCHEMA ALREADY PROVIDED\nThe BigQuery schema is included below. DO NOT call `get_bigquery_schema`. "
            f"Proceed directly to formulating your hypothesis and calling `execute_exploratory_query` with `user_id='{user_id}'`."
        )

    # Context preparation - LEAN CONTEXT for Data Scientist
    raw_context = state.get("biometric_context", {})
    clean_profile = dict(raw_context.get("user_profile") or {})
    clean_profile.pop("id", None)
    clean_profile.pop("user_id", None)
    clean_profile.pop("dashboard_layout", None)

    lean_context = {
        "authenticated_user_id": user_id,
        "latest_health_status": raw_context.get("latest_health_status"),
        "user_profile": clean_profile,
        "daily_physiology_7d": raw_context.get(
            "daily_physiology_7d"
        ),  # Essential Stress/Battery trends
        "training_status": raw_context.get("training_status"),
        "semantic_memories": raw_context.get("semantic_memories"),
        "info": "Lean context provided for hypothesis formulation. Full telemetry available via BigQuery tools.",
    }

    context_str = json.dumps(lean_context, default=str)
    messages: list[BaseMessage] = [
        SystemMessage(
            content=DATA_SCIENTIST_PROMPT
            + f"\n\n### 🛡️ USER SESSION: {user_id} (Always use `WHERE user_id = '{user_id}'` in SQL)"
            + strict_instruction
            + schema_info
        ),
        HumanMessage(content=f"Biometric Context (Filtered): {context_str}"),
    ]

    # Preserve multi-turn history within the current turn so DS sees its prior SQL calls and ToolMessages
    last_human_idx = 0
    for idx in range(len(state["messages"]) - 1, -1, -1):
        if state["messages"][idx].type == "human":
            last_human_idx = idx
            break

    turn_messages = list(state["messages"][last_human_idx:])
    has_executed_query_result = False
    for m in turn_messages:
        if m.type == "human":
            messages.append(m)
        elif m.type == "ai":
            if getattr(m, "additional_kwargs", {}).get("is_ds_call"):
                messages.append(m)
            elif hasattr(m, "tool_calls") and m.tool_calls:
                messages.append(
                    HumanMessage(
                        content=f"Discovery Goal: {m.content or 'Perform discovery analysis on recent biometric data'}"
                    )
                )
        elif m.type == "tool":
            messages.append(m)
            if getattr(m, "name", "") == "execute_exploratory_query" and not str(
                m.content
            ).startswith("Error:"):
                has_executed_query_result = True

    response: BaseMessage | None = None
    if ds_loop_count >= DS_MAX_LOOPS or has_executed_query_result:
        log.info(
            f"🧪 DataScientist ready to synthesize structured report (loop={ds_loop_count}, has_data={has_executed_query_result})."
        )
        response = HumanMessage(
            content="You have the exploratory query results above. Synthesize your final DataScientistOutput report now."
        )
    else:
        response = llm_with_tools.invoke(messages)
        in_t, out_t = extract_token_usage(response)
        if in_t or out_t:
            log_llm_call(
                DS_MODEL_NAME, in_t, out_t, (time.time() - t0) * 1000, node_name="data_scientist"
            )

    # If the DS wants to use tools, we return them to the 'tools' node
    if response and hasattr(response, "tool_calls") and response.tool_calls:
        log.info(
            f"🧪 DataScientist calling {len(response.tool_calls)} tools for discovery (Iter {ds_loop_count + 1}/{DS_MAX_LOOPS})."
        )
        response.additional_kwargs["is_ds_call"] = True
        return {"messages": [response], "ds_loop_count": ds_loop_count + 1}

    # Once tools are done (or if no tools needed), force a structured output
    provider = os.getenv("LLM_PROVIDER", "google").lower()
    if provider in ["ollama", "openai", "lmstudio"]:
        structured_llm = llm.with_structured_output(DataScientistOutput, method="function_calling")
    else:
        structured_llm = llm.with_structured_output(DataScientistOutput)

    # Flatten tool call history into clean text so structured_llm doesn't choke on FunctionCall/FunctionResponse pairs
    synth_messages: list[BaseMessage] = []
    for m in messages:
        if hasattr(m, "tool_calls") and m.tool_calls:
            tc_summary = json.dumps(
                [{"name": tc["name"], "args": tc["args"]} for tc in m.tool_calls], default=str
            )
            synth_messages.append(HumanMessage(content=f"Executed SQL Tool Call: {tc_summary}"))
        elif m.type == "tool":
            synth_messages.append(
                HumanMessage(
                    content=f"SQL Query Result ({getattr(m, 'name', 'tool')}): {m.content}"
                )
            )
        else:
            synth_messages.append(m)
    if response and not (hasattr(response, "tool_calls") and response.tool_calls):
        synth_messages.append(response)

    try:
        raw_output = structured_llm.invoke(synth_messages)
        if not raw_output:
            raise ValueError("No output from Data Scientist LLM")

        final_findings = cast(DataScientistOutput, raw_output)
        findings_msg = SystemMessage(
            content=f"🧪 DATA SCIENTIST REPORT:\n{json.dumps(final_findings.model_dump(), indent=2)}",
            additional_kwargs={"is_ds_report": True},
        )
        log.info("🧪 DataScientist generated structured report.")
        return {"messages": [findings_msg], "ds_loop_count": ds_loop_count + 1}
    except Exception as e:
        log.warning(
            f"⚠️ DataScientist structured_llm failed ({e}). Attempting fallback with explicit JSON schema prompt..."
        )
        try:
            parser = PydanticOutputParser(pydantic_object=DataScientistOutput)
            fallback_prompt = HumanMessage(
                content=(
                    "Synthesize the final Data Scientist findings into a strictly valid JSON object matching this schema:\n"
                    f"{parser.get_format_instructions()}\n"
                    "Return ONLY valid JSON matching the schema, with no markdown formatting or commentary."
                )
            )
            fallback_messages = list(synth_messages) + [fallback_prompt]
            fallback_resp = llm.invoke(fallback_messages)
            raw_text = (
                fallback_resp.content if hasattr(fallback_resp, "content") else str(fallback_resp)
            )
            if isinstance(raw_text, list):
                raw_text = "".join(str(part) for part in raw_text)

            try:
                final_findings = parser.parse(raw_text)
            except Exception:
                cleaned = str(raw_text).strip()
                if "```json" in cleaned:
                    cleaned = cleaned.split("```json", 1)[1].split("```", 1)[0].strip()
                elif "```" in cleaned:
                    cleaned = cleaned.split("```", 1)[1].split("```", 1)[0].strip()
                final_findings = DataScientistOutput.model_validate(json.loads(cleaned))

            findings_msg = SystemMessage(
                content=f"🧪 DATA SCIENTIST REPORT:\n{json.dumps(final_findings.model_dump(), indent=2)}",
                additional_kwargs={"is_ds_report": True},
            )
            log.info("🧪 DataScientist generated structured report via fallback JSON parsing.")
            return {"messages": [findings_msg], "ds_loop_count": ds_loop_count + 1}
        except Exception as fallback_err:
            log.error(
                f"❌ DataScientist fallback also failed to generate structured report: {fallback_err}"
            )
            return {"messages": [response], "ds_loop_count": ds_loop_count + 1}


def node_validator(state: AgentState) -> dict[str, Any]:
    """Validates the output of the analyzer to ensure physiological accuracy and formatting."""
    import re

    last_msg = state["messages"][-1]
    text = str(last_msg.content).lower()
    log.info("🧐 Validator node reviewing response...")

    # Check if an action tool was already executed in the current turn or if we are at loop cap
    loop_count = state.get("loop_count", 0)
    if loop_count >= 3:
        return {"loop_count": loop_count}

    action_tools = {
        "upload_training_plan",
        "clear_calendar",
        "remove_workout",
        "batch_remove_workouts",
        "prune_unused_workouts",
        "sync_biometric_data",
    }
    tool_executed_in_turn = False
    for m in reversed(state["messages"]):
        if m.type == "human":
            break
        if m.type == "tool" and getattr(m, "name", "") in action_tools:
            tool_executed_in_turn = True
            break

    # --- 1. Discrepancy Detection (Hallucination Guardrail) ---
    # Only flag explicit first-person claims of having performed a calendar/sync mutation without a negative prefix
    claim_patterns = [
        r"(?<!no\s)(?<!nunca\s)\b(he\s+agendado|he\s+subido|he\s+sincronizado|he\s+borrado|acabo\s+de\s+agendar|acabo\s+de\s+subir)\b",
        r"(?<!not\s)(?<!never\s)\b(i\s+have\s+scheduled|i\s+scheduled|i\s+have\s+uploaded|i\s+uploaded|i\s+have\s+synced|i\s+have\s+deleted)\b",
    ]
    has_action_claim = any(re.search(pat, text) for pat in claim_patterns)
    has_tool_calls = hasattr(last_msg, "tool_calls") and bool(last_msg.tool_calls)

    if has_action_claim and not has_tool_calls and not tool_executed_in_turn:
        log.warning(
            "🚫 DISCREPANCY DETECTED: Agent claimed an action in first person but didn't emit a tool call."
        )
        error_msg = SystemMessage(
            content="CRITICAL SYSTEM ERROR: You claimed to have performed an action (scheduled/synced/deleted) in your text response, but you DID NOT emit the required tool call. This is a hallucination. You MUST emit the tool call (e.g., upload_training_plan) and DO NOT confirm the action in text until the tool has executed. Please try again."
        )
        return {"messages": [error_msg], "loop_count": loop_count + 1}

    return {"loop_count": loop_count}


def node_memory_extractor(state: AgentState) -> dict[str, Any]:
    """Dedicated node to extract 'Golden Nuggets' from the interaction."""
    log.info("🧠 Semantic Memory Extractor node activated...")
    t0 = time.time()
    user_id = state.get("user_id", "unknown")

    # Fast-skip memory extraction on non-biometric/sync intents
    if state.get("intent") in {"none", "sync"}:
        log.info(f"⚡ Fast-skipping memory extraction for intent '{state.get('intent')}'.")
        return {
            "messages": [
                SystemMessage(
                    content="Skipped memory extraction for lightweight intent.",
                    additional_kwargs={"is_memory_extraction": True},
                )
            ]
        }

    # Skip memory extraction on autonomous/proactive prompts so we only extract facts from real user messages
    human_msg = next((m for m in reversed(state["messages"]) if m.type == "human"), None)
    if human_msg:
        h_text = str(human_msg.content)
        if h_text.startswith(("SYSTEM INSTRUCTION:", "ROLE: Data Scientist")):
            log.info("🧠 Skipping memory extraction for autonomous proactive/discovery run.")
            return {
                "messages": [
                    SystemMessage(
                        content="Skipped memory extraction for autonomous run.",
                        additional_kwargs={"is_memory_extraction": True},
                    )
                ]
            }
        if (
            _is_fast_coach_mode()
            and len(h_text.strip()) < 80
            and not any(cue in h_text.lower() for cue in _MEMORY_CUE_KEYWORDS)
        ):
            log.info("⚡ Fast coach mode: skipping memory extraction for short status query.")
            return {
                "messages": [
                    SystemMessage(
                        content="Skipped memory extraction for short status query.",
                        additional_kwargs={"is_memory_extraction": True},
                    )
                ]
            }

    active_model = get_active_core_model()
    llm = get_chat_model(
        model_name=active_model,
        temperature=0,
        model_kwargs={
            "automatic_function_calling": {"disable": True},
        },
    )

    # Bind memory tools
    llm_with_tools = llm.bind_tools(
        [save_semantic_memory, update_semantic_memory, retire_semantic_memory]
    )

    # Construct messages: extractor prompt + last user message + last coach response
    extractor_prompt = (
        MEMORY_EXTRACTOR_PROMPT
        + f"\n\n### 🛡️ USER CONTEXT (MANDATORY)\n- **CURRENT USER ID:** {user_id}\n- **RULE:** All `save_semantic_memory` calls MUST use this user_id."
    )

    messages: list[BaseMessage] = [SystemMessage(content=extractor_prompt)]

    # Add existing memories from context if available for conflict resolution
    context = state.get("biometric_context", {})
    existing_memories = context.get("semantic_memories", [])
    if existing_memories:
        mem_lines = []
        for m in existing_memories:
            if isinstance(m, dict):
                mem_id = m.get("memory_id") or m.get("id") or ""
                mem_lines.append(
                    f"[ID: {mem_id}] {str(m.get('memory_type', 'fact')).upper()}: {m.get('memory_text', '')}"
                )
            else:
                mem_lines.append(str(m))
        mem_str = "\n".join(mem_lines)
        messages.append(SystemMessage(content=f"Existing Semantic Memories:\n{mem_str}"))

    # Include ONLY the last Human message and the last AI response (the interaction to analyze)
    ai_msg = next((m for m in reversed(state["messages"]) if m.type == "ai" and m.content), None)

    if human_msg:
        messages.append(HumanMessage(content=f"USER SAID: {human_msg.content}"))
    if ai_msg:
        # Join list content if necessary
        content = ai_msg.content
        if isinstance(content, list):
            content = "\n".join([str(p.get("text", "")) for p in content if isinstance(p, dict)])

        # Filter automated responses
        automated_keywords = [
            "sincronización ha comenzado",
            "garmin sync ha comenzado",
            "confirmación de sincronización",
            "enlace de autorización",
            "iniciar sesión",
            "critical system error",
            "no nuggets found",
        ]
        content_lower = str(content).lower()
        if any(kw in content_lower for kw in automated_keywords):
            log.info("🧠 Skipping memory extraction for automated system response.")
            return {
                "messages": [
                    SystemMessage(
                        content="Skipped memory extraction for automated response.",
                        additional_kwargs={"is_memory_extraction": True},
                    )
                ]
            }

        messages.append(SystemMessage(content=f"COACH RESPONDED: {content}"))

    # Invoke extractor
    response = llm_with_tools.invoke(messages, config={"tags": ["memory_extractor"]})
    in_t, out_t = extract_token_usage(response)
    if in_t or out_t:
        log_llm_call(
            active_model, in_t, out_t, (time.time() - t0) * 1000, node_name="memory_extractor"
        )

    if hasattr(response, "tool_calls") and response.tool_calls:
        log.info(f"🧠 Extractor found {len(response.tool_calls)} nuggets!")
        # Tag the message explicitly to break loops in route_after_tools
        response.additional_kwargs["is_memory_extraction"] = True
        return {"messages": [response]}
    log.info("🧠 No nuggets extracted.")
    # Return as SystemMessage so main.py ignores it as a final assistant reply
    return {
        "messages": [
            SystemMessage(
                content="No nuggets found.", additional_kwargs={"is_memory_extraction": True}
            )
        ]
    }


# Conditional edges from analyzer
def route_after_analysis(state: AgentState) -> Literal["data_scientist", "tools", "validator"]:
    messages = state["messages"]
    last_message = messages[-1]

    if hasattr(last_message, "tool_calls") and last_message.tool_calls:
        # Check if any tool call is for exploratory data science
        exploratory_tools = [
            "execute_exploratory_query",
            "get_bigquery_schema",
            "execute_exploratory_query_dry_run",
        ]
        if any(tc["name"] in exploratory_tools for tc in last_message.tool_calls):
            log.info("🧪 Routing to Data Scientist node...")
            return "data_scientist"
        return "tools"

    # If no tools, go to validator before finishing
    return "validator"


def route_after_validation(state: AgentState) -> Literal["analyzer", "memory_extractor"]:
    """Routes to memory_extractor or back to analyzer if validation failed."""
    last_msg = state["messages"][-1]
    if (
        isinstance(last_msg, SystemMessage)
        and "CRITICAL SYSTEM ERROR" in str(last_msg.content)
        and state.get("loop_count", 0) < 3
    ):
        log.info("🔄 Validation failed. Routing back to analyzer for correction.")
        return "analyzer"
    return "memory_extractor"


memory = MemorySaver()

workflow = StateGraph(AgentState)
workflow.add_node("router", node_router)
workflow.add_node("retriever", node_retrieve_context)
workflow.add_node("injury_prevention", node_injury_prevention)
workflow.add_node("sleep_recovery", node_sleep_recovery)
workflow.add_node("metabolic_nutrition", node_metabolic_nutrition)
workflow.add_node("analyzer", node_analyze)
workflow.add_node("data_scientist", node_data_scientist)
workflow.add_node("validator", node_validator)
workflow.add_node("memory_extractor", node_memory_extractor)
workflow.add_node("tools", tool_node)

workflow.add_edge(START, "router")
workflow.add_edge("router", "retriever")


# Conditional fan-out: Short-circuit or route ONLY to relevant domain specialist(s)
def route_from_retriever(state: AgentState) -> str | list[str]:
    """Routes each intent to the minimal specialist subset needed for accuracy and speed."""
    intent = state.get("intent", "full")

    if intent == "discovery":
        log.info("🧪 Intent is DISCOVERY. Routing to Data Scientist node.")
        return "data_scientist"

    if intent in ["none", "sync", "planning", "profile", "checkin"]:
        log.info(f"⏭️ Intent is {intent.upper()}. Short-circuiting specialized agents.")
        return "analyzer"

    if _is_fast_coach_mode() and intent in {"full", "sleep", "hrv", "nutrition", "activities"}:
        log.info(
            f"⚡ Fast coach mode: short-circuiting {intent.upper()} directly to analyzer (single-pass)."
        )
        return "analyzer"

    targeted_map: dict[str, list[str]] = {
        "sleep": ["sleep_recovery"],
        "hrv": ["sleep_recovery"],
        "nutrition": ["metabolic_nutrition"],
        "activities": ["injury_prevention"],
    }
    if intent in targeted_map:
        selected = targeted_map[intent]
        log.info(f"🎯 Targeted fan-out for {intent.upper()}: {selected}")
        return selected

    log.info(f"🔀 Intent is {intent.upper()}. Fanning out to all specialized agents.")
    return ["injury_prevention", "sleep_recovery", "metabolic_nutrition"]


workflow.add_conditional_edges(
    "retriever",
    route_from_retriever,
    {
        "analyzer": "analyzer",
        "data_scientist": "data_scientist",
        "injury_prevention": "injury_prevention",
        "sleep_recovery": "sleep_recovery",
        "metabolic_nutrition": "metabolic_nutrition",
    },
)

# Fan-in: All specialized agents flow into the analyzer
workflow.add_edge("injury_prevention", "analyzer")
workflow.add_edge("sleep_recovery", "analyzer")
workflow.add_edge("metabolic_nutrition", "analyzer")

workflow.add_conditional_edges(
    "analyzer",
    route_after_analysis,
    {"tools": "tools", "data_scientist": "data_scientist", "validator": "validator"},
)

# After validator (the final coaching response is ready), run the memory extractor
workflow.add_conditional_edges(
    "validator",
    route_after_validation,
    {"analyzer": "analyzer", "memory_extractor": "memory_extractor"},
)

# The memory extractor calls tools directly if it finds nuggets
workflow.add_conditional_edges(
    "memory_extractor",
    lambda state: (
        "tools"
        if hasattr(state["messages"][-1], "tool_calls") and state["messages"][-1].tool_calls
        else END
    ),
)


# Tool results go back to the analyzer OR if they come from memory_extractor, they finish
def route_after_tools(state: AgentState) -> str:
    """Routes back to analyzer for recursion or ends if coming from memory_extractor."""
    # Find the AI message that triggered these tools
    trigger_msg = None
    for msg in reversed(state["messages"]):
        if msg.type == "ai":
            trigger_msg = msg
            break

    if not trigger_msg:
        log.warning("⚠️ Could not find triggering AI message after tools. Ending flow.")
        return END

    # If the tools were triggered by memory_extractor, we are done
    # We check both tags and the new explicit flag
    tags = getattr(trigger_msg, "response_metadata", {}).get("tags", [])
    if "memory_extractor" in str(tags) or trigger_msg.additional_kwargs.get("is_memory_extraction"):
        log.info("🏁 Tools were from memory_extractor. Ending flow.")
        return END

    # If the tools were triggered by data_scientist, go back to it to synthesize results
    if trigger_msg.additional_kwargs.get("is_ds_call"):
        # LOOP BREAKER: Prevent infinite DS tool loops
        ds_loop_count = state.get("ds_loop_count", 0)
        if ds_loop_count >= DS_MAX_LOOPS:
            log.warning(
                f"⚠️ DataScientist loop limit reached ({ds_loop_count}/{DS_MAX_LOOPS}). Forcing to analyzer."
            )
            return "analyzer"
        log.info(
            f"🧪 Tools were from data_scientist (Iteration {ds_loop_count}/{DS_MAX_LOOPS}). Back-rooting to DS node."
        )
        return "data_scientist"

    # Otherwise, back to analyzer for recursion
    log.info("🔄 Tools were from analyzer. Back-rooting for recursion.")
    return "analyzer"


def route_after_data_scientist(state: AgentState) -> Literal["tools", "analyzer"]:
    """Routes to tools if the data scientist emitted tool calls, or back to analyzer for coaching synthesis."""
    last_msg = state["messages"][-1]
    if hasattr(last_msg, "tool_calls") and last_msg.tool_calls:
        log.info("🧪 DataScientist emitted tool calls. Routing to tools.")
        return "tools"
    log.info("🧪 DataScientist completed findings. Routing to analyzer (Head Coach) for synthesis.")
    return "analyzer"


workflow.add_conditional_edges("tools", route_after_tools)
workflow.add_conditional_edges(
    "data_scientist",
    route_after_data_scientist,
    {"tools": "tools", "analyzer": "analyzer"},
)

# Compile
graph = workflow.compile(checkpointer=memory)
