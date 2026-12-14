import os
import shutil
import tempfile

import pytest

# Set standard test defaults
os.environ.setdefault("GOOGLE_CLOUD_PROJECT", "bio-intelligence-dev")
os.environ.setdefault("BIGQUERY_DATASET", "biometric_data_dev")

# Isolate local DuckDB/SQLite and Vault storage per xdist worker away from repo api/data/
_TEST_STORAGE_ROOT: str = os.environ.get("_BIOMETRIC_TEST_ROOT") or tempfile.mkdtemp(
    prefix="biometric_test_storage_"
)
os.environ["_BIOMETRIC_TEST_ROOT"] = _TEST_STORAGE_ROOT

_WORKER_ID = os.environ.get("PYTEST_XDIST_WORKER", "master")
_WORKER_STORAGE_DIR = os.path.join(_TEST_STORAGE_ROOT, _WORKER_ID)
os.environ["BIOMETRIC_DATA_DIR"] = _WORKER_STORAGE_DIR
os.environ["VAULT_DIR"] = os.path.join(_WORKER_STORAGE_DIR, "vault")


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        shutil.rmtree(_TEST_STORAGE_ROOT, ignore_errors=True)
