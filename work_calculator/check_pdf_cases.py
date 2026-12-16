# -*- coding: utf-8 -*-
"""Простые проверки парсера на двух реальных PDF.

Запуск из папки work_calculator:
    python check_pdf_cases.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import parser  # noqa: E402
import server_v2  # noqa: E402

CASES = [
    {
        "name": "Славянская, 35/1",
        "path": ROOT.parents[1] / "projects/slavyanskaya-35/inputs/design.pdf",
        "rooms": 14,
        "rooms_area": 171.5,
        "scale": (0.035, 0.045),
        "ceiling_area": (50.0, 60.0),
        "expect_gkl": True,
        "items_min": 1,
        "total_min": 1.0,
    },
    {
        "name": "Дом с террасами",
        "path": ROOT.parents[1] / "projects/dom-s-terrasami/inputs/design.pdf",
        "rooms": 7,
        "rooms_area": 74.71,
        "scale": (0.05, 0.062),
        "ceiling_area": (0.0, 0.0),
        "expect_gkl": False,
        "items_min": 0,
        "total_min": 0.0,
    },
]


def check_case(case: dict) -> None:
    pdf = case["path"]
    if not pdf.is_file():
        raise SystemExit(f"Нет файла: {pdf}")
    data = pdf.read_bytes()
    project = parser.parse_pdf(data)

    ceiling_sheets = [s for s in project.sheets if s["kind"] == "plan_ceilings"]
    assert ceiling_sheets, f"{case['name']}: лист plan_ceilings не найден"
    assert ceiling_sheets[0]["page"] == 13, (
        f"{case['name']}: plan_ceilings на стр. {ceiling_sheets[0]['page']}, ожидалась 13"
    )

    rooms = project.rooms
    rooms_area = round(sum(r.get("area_m2") or 0 for r in rooms), 2)
    assert len(rooms) == case["rooms"], f"{case['name']}: помещений {len(rooms)}, ожидалось {case['rooms']}"
    assert abs(rooms_area - case["rooms_area"]) <= 0.05, (
        f"{case['name']}: сумма площадей {rooms_area}, ожидалось {case['rooms_area']}"
    )

    zones = project.flooring_zones.get("sheets", [])
    assert zones, f"{case['name']}: зона потолка не разобрана"
    zone = zones[0]
    scale = zone["scale_pt_per_mm"]
    assert case["scale"][0] <= scale <= case["scale"][1], (
        f"{case['name']}: масштаб {scale}, ожидался диапазон {case['scale']}"
    )
    area_m2 = round(zone["area_pt2"] / (scale * scale) / 1_000_000, 2) if scale else 0.0
    assert case["ceiling_area"][0] <= area_m2 <= case["ceiling_area"][1], (
        f"{case['name']}: площадь ГКЛ {area_m2}, ожидался диапазон {case['ceiling_area']}"
    )
    if case["expect_gkl"]:
        assert zone["area_pt2"] > 0, f"{case['name']}: area_pt2 должен быть больше нуля"
        assert not zone["warnings"], f"{case['name']}: неожиданные предупреждения {zone['warnings']}"
    else:
        assert zone["area_pt2"] == 0, f"{case['name']}: на листе нет ГКЛ-зоны, area_pt2 должен быть 0"
        assert any("зоны ГКЛ" in w or "ГКЛ" in w for w in zone["warnings"]), (
            f"{case['name']}: нет предупреждения об отсутствии зоны ГКЛ"
        )

    parsed = server_v2.read_pdf_bytes(data)
    calc = server_v2.make_calculation(parsed)
    assert len(calc["items"]) >= case["items_min"], (
        f"{case['name']}: позиций {len(calc['items'])}, ожидалось не меньше {case['items_min']}"
    )
    assert calc["total_price"] >= case["total_min"], (
        f"{case['name']}: итог {calc['total_price']}, ожидалось не меньше {case['total_min']}"
    )
    print(
        f"OK {case['name']}: помещений {len(rooms)}, площадь {rooms_area} м², "
        f"масштаб {scale}, ГКЛ {area_m2} м², позиций {len(calc['items'])}, итог {calc['total_price']:.2f} ₽"
    )


def main() -> None:
    for case in CASES:
        check_case(case)
    print("OK: все проверки пройдены")


if __name__ == "__main__":
    main()
