#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Сборка index.html: встроенные копии скриптов и стилей берутся из файлов.

Что подставляется:
  quick-estimate.js -> <script id="quick-estimate">  (+ вызов updateQuick();)
  rates.js          -> <script id="rates">
  app.js            -> <script id="app">
  materials.js      -> <script id="materials-script">
  sample-adapt.css  -> <style id="sample-adapt">

Запуск:
  python build.py           пересобрать index.html и «ОТКРЫТЬ САЙТ.html»
  python build.py --check   только проверить, что index.html не отстал от исходников
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INDEX = ROOT / "index.html"
LOCAL_COPY = ROOT / "ОТКРЫТЬ САЙТ.html"

# id тега в index.html -> (файл-источник, суффикс после содержимого файла)
SCRIPTS = {
    "quick-estimate": ("quick-estimate.js", "\nupdateQuick();"),
    "rates": ("rates.js", ""),
    "app": ("app.js", ""),
    "materials-script": ("materials.js", ""),
}
STYLES = {
    "sample-adapt": ("sample-adapt.css", ""),
}


def read_text(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as file:
        return file.read()


def normalize(text: str) -> str:
    """Приводит переводы строк к LF, чтобы сборка не зависела от настроек git на Windows."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def write_text(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as file:
        file.write(text)


def block_pattern(tag: str, ident: str) -> re.Pattern:
    return re.compile(
        rf'(<{tag}\b[^>]*\bid="{re.escape(ident)}"[^>]*>)(.*?)(</{tag}>)',
        re.S,
    )


def replace_blocks(html: str, tag: str, targets: dict) -> str:
    for ident, (filename, suffix) in targets.items():
        source_path = ROOT / filename
        if not source_path.is_file():
            raise SystemExit(f"Не найден исходник: {filename}")
        content = normalize(read_text(source_path)) + suffix
        if f"</{tag}>" in content:
            raise SystemExit(f"{filename}: внутри файла не должно быть </{tag}>")
        pattern = block_pattern(tag, ident)
        matches = pattern.findall(html)
        if len(matches) != 1:
            raise SystemExit(
                f'В index.html должен быть ровно один <{tag} id="{ident}">, найдено {len(matches)}'
            )
        html = pattern.sub(lambda match: match.group(1) + content + match.group(3), html, count=1)
    return html


def build() -> str:
    html = normalize(read_text(INDEX))
    html = replace_blocks(html, "script", SCRIPTS)
    html = replace_blocks(html, "style", STYLES)
    return html


def main() -> int:
    html = build()
    current = normalize(read_text(INDEX))
    if "--check" in sys.argv[1:]:
        if html != current:
            print("index.html отстал от исходников. Запустите: python build.py")
            return 1
        print("index.html актуален.")
        return 0
    if html == current:
        print("index.html уже актуален.")
    else:
        write_text(INDEX, html)
        print(f"index.html обновлён: {len(html)} символов.")
    write_text(LOCAL_COPY, html)
    print(f"{LOCAL_COPY.name} синхронизирован.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
