from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Optional

from config import PROJECTS_DIR
from models import ProjectRecord

_LOCK = threading.Lock()


def _project_path(project_id: str) -> Path:
    safe = "".join(ch for ch in project_id if ch.isalnum() or ch in ("-", "_"))
    return PROJECTS_DIR / f"{safe}.json"


def save_project(project: ProjectRecord) -> None:
    with _LOCK:
        path = _project_path(project.id)
        path.write_text(project.model_dump_json(indent=2), encoding="utf-8")


def load_project(project_id: str) -> Optional[ProjectRecord]:
    path = _project_path(project_id)
    if not path.exists():
        return None
    try:
        return ProjectRecord.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def list_projects() -> list[ProjectRecord]:
    projects: list[ProjectRecord] = []
    for p in sorted(PROJECTS_DIR.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            projects.append(ProjectRecord.model_validate_json(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    return projects


def delete_project(project_id: str) -> bool:
    path = _project_path(project_id)
    if path.exists():
        path.unlink()
        return True
    return False
