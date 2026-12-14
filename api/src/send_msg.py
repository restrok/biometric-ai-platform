import logging
import os
import sys

import httpx
from dotenv import load_dotenv

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger(__name__)


def send_custom(message: str) -> None:
    # Load config from the local .env
    load_dotenv("/app/.env")
    url = os.getenv("ORCHESTRATOR_NOTIFY_URL")

    if not url:
        log.error("❌ Error: ORCHESTRATOR_NOTIFY_URL not found in .env")
        return

    payload = {
        "user_id": os.getenv("DEFAULT_USER_ID", "default_user"),
        "agent_id": "biometric-coach",
        "message": message,
    }

    try:
        resp = httpx.post(url, json=payload, timeout=10.0)
        if resp.status_code == 200:
            log.info(f"✅ Mensaje enviado exitosamente a {url}")
        else:
            log.error(f"❌ Error del Orchestrator ({resp.status_code}): {resp.text}")
    except Exception as e:
        log.error(f"❌ Falló la conexión: {e}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        log.info("Uso: python3 send_msg.py 'Tu mensaje aquí'")
    else:
        send_custom(sys.argv[1])
