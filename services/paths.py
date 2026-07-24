"""Filesystem locations for repo-shipped assets (playbooks, prompts, templates)."""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLAYBOOKS_DIR = REPO_ROOT / "playbooks"
PROMPTS_DIR = REPO_ROOT / "prompts"
TEMPLATES_DIR = REPO_ROOT / "templates"
VAR_DIR = REPO_ROOT / "var"
