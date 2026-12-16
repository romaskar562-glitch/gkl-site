# -*- coding: utf-8 -*-
"""Ведомость материалов по проекту: справочник норм + базы проекта.

Данные проектов лежат в projects_data/<id>.json, нормы — в norms.json.
Расчёт: база × норма × (1 + запас), округление до упаковки.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
NORMS_PATH = BASE_DIR / "norms.json"
PROJECTS_DIR = BASE_DIR / "projects_data"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_norms() -> dict:
    return _load(NORMS_PATH)


def list_projects() -> list[dict]:
    """Краткий список проектов для страницы калькулятора."""
    items = []
    for path in sorted(PROJECTS_DIR.glob("*.json")):
        project = _load(path)
        items.append(
            {
                "id": project.get("id") or path.stem,
                "object": project.get("object", ""),
                "bases_count": len(project.get("bases", {})),
            }
        )
    return items


def get_project(project_id: str) -> dict | None:
    if not project_id or "/" in project_id or "\\" in project_id or ".." in project_id:
        return None
    path = PROJECTS_DIR / f"{project_id}.json"
    if not path.is_file():
        return None
    return _load(path)


def ceil_to(value: float, step: float) -> float:
    return math.ceil(value / step - 1e-9) * step


def calculate(project: dict, norms: dict | None = None) -> list[dict]:
    norms = norms or load_norms()
    bases = project.get("bases", {})
    rows: list[dict] = []
    for group in norms["groups"]:
        for rule in group["rules"]:
            base = bases.get(rule["base"])
            if base is None or float(base.get("value", 0)) == 0:
                continue
            base_value = float(base["value"])
            net = base_value * float(rule["norm"])
            with_reserve = net * (1.0 + float(rule["reserve"]))
            pack = rule.get("pack")
            pack_name = rule.get("pack_name") or ""
            if pack:
                pack_count = math.ceil(with_reserve / float(pack) - 1e-9)
                order = pack_count * float(pack)
            else:
                pack_count = 0
                unit = rule["unit"]
                if unit in ("шт.", "лист", "рулон", "мешок"):
                    order = float(math.ceil(with_reserve - 1e-9))
                else:
                    order = ceil_to(with_reserve, 0.1)
            rows.append(
                {
                    "group": group["name"],
                    "name": rule["name"],
                    "unit": rule["unit"],
                    "base_key": rule["base"],
                    "base_value": base_value,
                    "base_unit": base.get("unit", ""),
                    "base_source": base.get("source", ""),
                    "norm": float(rule["norm"]),
                    "reserve": float(rule["reserve"]),
                    "net": round(net, 2),
                    "with_reserve": round(with_reserve, 2),
                    "pack": pack,
                    "pack_name": pack_name,
                    "pack_count": pack_count,
                    "order": round(order, 2),
                    "norm_source": rule.get("norm_source", ""),
                }
            )
    return rows


def calculate_project(project_id: str) -> dict:
    project = get_project(project_id)
    if project is None:
        raise KeyError("Проект не найден.")
    norms = load_norms()
    rows = calculate(project, norms)
    groups: list[dict] = []
    for row in rows:
        if not groups or groups[-1]["name"] != row["group"]:
            groups.append({"name": row["group"], "items": []})
        groups[-1]["items"].append(row)
    return {
        "project": {
            "id": project.get("id", project_id),
            "object": project.get("object", ""),
            "smeta_totals": project.get("smeta_totals", {}),
        },
        "norms_version": norms.get("version", ""),
        "groups": groups,
        "rows": rows,
        "rows_count": len(rows),
    }
