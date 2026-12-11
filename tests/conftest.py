"""Shared test fixtures and helpers for the mcode-test-brain test suite."""
import os
import sys
from pathlib import Path

# Ensure the tests package is importable
TEST_DIR = Path(__file__).resolve().parent
ROOT_DIR = TEST_DIR.parent
sys.path.insert(0, str(ROOT_DIR))

# Global tools path
GLOBAL_TOOLS = os.path.join(os.path.expanduser("~"), ".minimax", "tools")
LOCAL_TOOLS = str(ROOT_DIR / "tools")
TEMPLATE_DIR = str(ROOT_DIR / "brain-template")
