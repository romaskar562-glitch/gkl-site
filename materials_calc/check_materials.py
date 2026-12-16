# -*- coding: utf-8 -*-
"""Быстрая проверка ведомости материалов по внесённым проектам."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import project_calc  # noqa: E402


def main() -> None:
    projects = project_calc.list_projects()
    print("Проектов:", len(projects))
    for item in projects:
        result = project_calc.calculate_project(item["id"])
        print(f"{item['id']}: {item['object']} — строк {result['rows_count']}, групп {len(result['groups'])}")
        for row in result["rows"]:
            if row["order"] <= 0:
                raise SystemExit(f"Нулевое количество: {item['id']} / {row['name']}")
    print("OK")


if __name__ == "__main__":
    main()
