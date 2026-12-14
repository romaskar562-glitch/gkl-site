# -*- coding: utf-8 -*-
"""Дымовая проверка движка материалов: расчёт зоны, подвесы и разбор PDF.

Запуск: python check_calc.py [путь к PDF]
Без PDF проверяются только расчёты — скрипт не падает.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from engine import ZoneInput, calculate_zone, extract_page_areas, hanger_count

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PDF = ROOT / "РП_Баня_Анненка_ 31.10.24.pdf"


def check_zone() -> None:
    zone = calculate_zone(ZoneInput("тест", 4, 3))
    print("AREA", zone["area_m2"], "carriers", zone["carriers"], "cross", zone["crosses"])
    for item in zone["items"]:
        print(item["name"], item["net"], item["order"], item["unit"])
    assert zone["area_m2"] == 12.0
    assert zone["carriers"] == 9 and zone["crosses"] == 7


def check_hangers() -> None:
    # Крайний подвес не дальше 1 м от стены, поэтому пролёт 1–2 м требует минимум один подвес.
    expected = {1000: 1, 1000.1: 1, 1500: 1, 2000: 1, 2001: 2, 3000: 2, 4000: 3}
    for span, count in expected.items():
        actual = hanger_count(span)
        assert actual == count, f"подвесы для пролёта {span} мм: {actual}, ожидалось {count}"
    print("HANGERS ok:", expected)


def check_pdf(path: Path) -> None:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    for index, page in enumerate(list(reader.pages)[:8], start=1):
        info = extract_page_areas(page.extract_text() or "", index)
        if info["areas"] or info["ceiling_hint"]:
            areas = [area["m2"] for area in info["areas"]]
            print("PAGE", index, areas, "hint", info["ceiling_hint"])


def main() -> int:
    check_zone()
    check_hangers()
    pdf = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PDF
    if pdf.is_file():
        check_pdf(pdf)
    else:
        print(f"PDF не найден: {pdf}. Проверка разбора листов пропущена.")
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
