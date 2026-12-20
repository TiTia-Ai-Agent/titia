"""Shared test setup: one temporary data folder for every test module in this process."""
import os
import pathlib
import sys
import tempfile

if "TITIA_TEST_TMP" not in os.environ:
    os.environ["TITIA_TEST_TMP"] = tempfile.mkdtemp(prefix="titia-test-")
TMP = os.environ["TITIA_TEST_TMP"]
os.environ.update({"DATA_DIR": TMP, "AGENT_PROVIDER": "demo", "AGENT_API_KEY": "test-key", "PORT": "0"})
for k in list(os.environ):
    if k.endswith("_API_KEY") and k != "AGENT_API_KEY" or k in ("HF_TOKEN",):
        os.environ.pop(k, None)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
