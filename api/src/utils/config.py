import base64
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

log = logging.getLogger(__name__)


def get_secret(secret_id: str, default: str | None = None) -> str | None:
    """
    Retrieves a secret from GCP Secret Manager.
    Falls back to environment variables if Secret Manager fails or is unavailable.
    """
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT")
    if project_id:
        try:
            from google.cloud import secretmanager

            client = secretmanager.SecretManagerServiceClient()
            name = f"projects/{project_id}/secrets/{secret_id}/versions/latest"
            response = client.access_secret_version(request={"name": name})
            return response.payload.data.decode("UTF-8")
        except Exception as e:
            log.debug(f"Secret Manager access failed for {secret_id}: {e}")

    # Fallback to environment variables
    # Map secret-manager-style names to env-style names if needed
    env_name = secret_id.upper().replace("-", "_")
    return os.getenv(env_name) or os.getenv(secret_id) or default


def set_secret(secret_id: str, payload: str) -> bool:
    """
    Updates a secret in GCP Secret Manager by adding a new version.
    If the secret doesn't exist, it attempts to create it (if permissions allow).
    """
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT")
    if not project_id:
        log.warning(f"GOOGLE_CLOUD_PROJECT not set. Cannot update secret {secret_id}.")
        return False

    try:
        from google.api_core import exceptions
        from google.cloud import secretmanager

        client = secretmanager.SecretManagerServiceClient()
        parent_project = f"projects/{project_id}"
        secret_path = f"{parent_project}/secrets/{secret_id}"

        # 1. Check if secret exists, if not create it
        try:
            client.get_secret(request={"name": secret_path})
        except exceptions.NotFound:
            log.info(f"Creating missing secret: {secret_id}")
            client.create_secret(
                request={
                    "parent": parent_project,
                    "secret_id": secret_id,
                    "secret": {"replication": {"automatic": {}}},
                }
            )

        # 2. Add the secret version
        response = client.add_secret_version(
            request={
                "parent": secret_path,
                "payload": {"data": payload.encode("UTF-8")},
            }
        )

        log.info(f"✅ Successfully updated secret version: {response.name}")

        # CLEANUP: Only keep the LATEST version to minimize costs
        # We destroy all other enabled versions immediately
        try:
            versions = list(client.list_secret_versions(request={"parent": secret_path}))
            # Sort by create_time (newest first)
            active_versions = [v for v in versions if v.state.name == "ENABLED"]
            if len(active_versions) > 1:
                active_versions.sort(key=lambda v: v.create_time, reverse=True)
                # The first one is the one we just created, destroy all others
                for old_v in active_versions[1:]:
                    client.destroy_secret_version(request={"name": old_v.name})
                    log.info(f"🧹 Destroyed old secret version to save costs: {old_v.name}")
        except Exception as e:
            log.debug(f"Secret version cleanup failed (non-critical): {e}")

        return True
    except Exception as e:
        log.error(f"❌ Failed to update secret {secret_id} in Secret Manager: {e}")
        return False


def setup_environment() -> None:
    """
    Loads environment variables and decodes the AI Studio API Key if necessary.
    Should be called at the entry point of the application or scripts.
    """
    # Find .env file (assuming it's in the api directory)
    env_path = Path(__file__).parent.parent.parent / ".env"
    load_dotenv(env_path)

    # Load persistent system configuration if saved by Setup Wizard
    data_dirs: list[Path] = []
    if bio_dir := os.getenv("BIOMETRIC_DATA_DIR"):
        data_dirs.append(Path(bio_dir))
    data_dirs.extend(
        [
            Path(os.getenv("LOCAL_STORAGE_DIR", "/app/data")),
            Path(__file__).parent.parent.parent / "data",
        ]
    )
    for d in data_dirs:
        cfg_file = d / "system_config.json"
        if cfg_file.exists():
            try:
                import json

                with open(cfg_file, encoding="utf-8") as f:
                    saved_cfg = json.load(f)
                for k, v in saved_cfg.items():
                    if v is not None:
                        os.environ[k] = str(v)
                log.info(f"⚙️ Loaded persistent system configuration from {cfg_file}")
                break
            except Exception as e:
                log.warning(f"Could not load persistent system config from {cfg_file}: {e}")

    # Load encrypted LLM API key from LocalSecureVault if present
    try:
        from src.utils.vault import get_vault

        stored_llm = get_vault().retrieve_tokens("llm_api_key", "system")
        if isinstance(stored_llm, dict) and stored_llm.get("api_key"):
            key_val = str(stored_llm["api_key"])
            os.environ.setdefault("OLLAMA_API_KEY", key_val)
            os.environ.setdefault("OPENAI_API_KEY", key_val)
            os.environ.setdefault("GOOGLE_API_KEY", key_val)
            log.info("🔐 Loaded encrypted LLM API key from LocalSecureVault")
    except Exception as e:
        log.debug(f"Skipping vault LLM API key load: {e}")

    # Handle GOOGLE_APPLICATION_CREDENTIALS container vs host path mismatch
    gac = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if gac and not os.path.exists(gac):
        docker_fallback = "/root/.config/gcloud/application_default_credentials.json"
        if os.path.exists(docker_fallback):
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = docker_fallback
            log.info(
                f"🔄 Resolved GOOGLE_APPLICATION_CREDENTIALS to container path: {docker_fallback}"
            )

    # Set system timezone if TZ is provided
    tz = os.getenv("TZ")
    if tz:
        try:
            import time

            os.environ["TZ"] = tz
            time.tzset()
            log.info(f"🌍 Timezone set to: {tz} ({time.strftime('%Z %z')})")
        except Exception as e:
            log.warning(f"Failed to set timezone {tz}: {e}")

    # 1. Try to get AI Studio API Key from Secret Manager using configurable name
    secret_name = os.getenv("AISTUDIO_API_KEY_SECRET_NAME", "aistudio-api-key")
    api_key = get_secret(secret_name) or os.getenv("GOOGLE_API_KEY")

    if api_key:
        try:
            # Check if it looks like base64
            decoded_bytes = base64.b64decode(api_key, validate=True)
            decoded_str = decoded_bytes.decode("utf-8")
            if decoded_str.startswith("AIza"):
                os.environ["GOOGLE_API_KEY"] = decoded_str
                log.info("Successfully loaded GOOGLE_API_KEY (AI Studio API Key)")
        except Exception:
            # If it fails to decode, we assume it's already plain text
            os.environ["GOOGLE_API_KEY"] = api_key
            log.info("Successfully loaded GOOGLE_API_KEY from plain text")


def get_config() -> dict[str, str | None]:
    """
    Returns common configuration values.
    """
    project_id = os.getenv("GOOGLE_CLOUD_PROJECT")
    if not project_id:
        # Don't raise error here, let the caller decide if it's critical
        log.warning("GOOGLE_CLOUD_PROJECT environment variable is not set.")

    return {
        "project_id": project_id,
        "dataset_id": os.getenv("BQ_DATASET", "biometric_data_dev"),
        "knowledge_base_table": os.getenv("BQ_KB_TABLE", "knowledge_base"),
        "finops_table": os.getenv("BQ_FINOPS_TABLE", "finops_logs"),
    }
