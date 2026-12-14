# -*- coding: utf-8 -*-
"""Локальный сервер калькулятора материалов и запуска SketchUp."""

from __future__ import annotations

import json
import io
import mimetypes
import os
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from pypdf import PdfReader

from engine import ZoneInput, calculate_zone, combine, extract_page_areas, ruby_for_zones

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "sketchup-out"
SKETCHUP = Path(r"C:\Program Files\SketchUp\SketchUp 2027\SketchUp\SketchUp.exe")
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8765"))
MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024


def read_pdf(data: bytes) -> dict:
    reader = PdfReader(io.BytesIO(data))
    pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        info = extract_page_areas(text, index)
        if info["areas"] or info["ceiling_hint"]:
            pages.append(info)
    return {"pages": pages, "page_count": len(reader.pages)}


def parse_zones(raw_zones: list) -> list[ZoneInput]:
    if not isinstance(raw_zones, list):
        raise ValueError("Некорректный список зон.")
    zones = []
    for index, item in enumerate(raw_zones, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Зона {index}: некорректные данные.")
        if not item.get("include", True):
            continue
        try:
            width = float(item["width_m"])
            length = float(item["length_m"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Зона {index}: укажите длину и ширину в метрах.") from None
        if width <= 0.2 or length <= 0.2 or width > 100 or length > 100:
            raise ValueError(f"Зона {index}: укажите длину и ширину в метрах.")
        pdf_area_raw = item.get("pdf_area_m2")
        try:
            pdf_area = float(pdf_area_raw) if pdf_area_raw not in (None, "") else None
        except (TypeError, ValueError):
            raise ValueError(f"Зона {index}: укажите корректную площадь.") from None
        page_raw = item.get("page")
        try:
            page = int(page_raw) if page_raw else None
        except (TypeError, ValueError):
            raise ValueError(f"Зона {index}: некорректный номер листа.") from None
        zones.append(
            ZoneInput(
                name=str(item.get("name") or f"Зона {index}")[:80],
                width_m=width,
                length_m=length,
                pdf_area_m2=pdf_area,
                page=page,
            )
        )
    if not zones:
        raise ValueError("Отметьте хотя бы одну зону и заполните её размеры.")
    return zones


def sketchup_running() -> bool:
    result = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq SketchUp.exe", "/NH"],
        capture_output=True,
        text=True,
        check=False,
    )
    return "SketchUp.exe" in (result.stdout or "")


def build_in_sketchup(zones: list[dict]) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    skp = OUT / f"karkas-{stamp}.skp"
    script = OUT / f"karkas-{stamp}.rb"
    done = Path(str(skp) + ".done")
    error = Path(str(skp) + ".error")
    for path in (done, error):
        if path.exists():
            path.unlink()
    script.write_text(ruby_for_zones(zones, str(skp)), encoding="utf-8")
    if not SKETCHUP.exists():
        return {
            "started": False,
            "message": "SketchUp 2027 не найден. Скрипт модели сохранён рядом с сайтом.",
            "script": str(script),
        }
    if sketchup_running():
        return {
            "started": False,
            "message": "SketchUp уже открыт. Закройте его и повторите сборку, иначе второй экземпляр не заберёт новый скрипт.",
            "script": str(script),
        }
    subprocess.Popen([str(SKETCHUP), "-RubyStartup", str(script)])
    deadline = time.time() + 90
    while time.time() < deadline:
        if done.exists() or skp.exists():
            return {
                "started": True,
                "message": "SketchUp собрал каркас и сохранил модель.",
                "model": str(skp),
                "script": str(script),
            }
        if error.exists():
            return {
                "started": False,
                "message": error.read_text(encoding="utf-8", errors="replace")[:2000],
                "script": str(script),
            }
        time.sleep(1)
    return {
        "started": True,
        "message": "SketchUp запущен. Если модель ещё не сохранилась, проверьте окно программы: его мог остановить экран приветствия или запрос лицензии.",
        "script": str(script),
        "model": str(skp) if skp.exists() else "",
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, payload: bytes, content_type: str, cache_control: str = "no-store") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, code: int, data: dict) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/health":
            self._json(200, {"status": "ok"})
            return
        if path in ("/", ""):
            # Главная сайта. Страница расчёта материалов открывается по своему адресу.
            path = "/index.html"
        target = (ROOT / path.lstrip("/")).resolve()
        if not target.is_relative_to(ROOT) or not target.is_file():
            self._json(404, {"error": "Файл не найден."})
            return
        kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if kind.startswith("text/") or kind in ("application/javascript", "image/svg+xml"):
            kind += "; charset=utf-8"
        cache_control = "no-store" if target.suffix in (".html", "") else "public, max-age=86400"
        self._send(200, target.read_bytes(), kind, cache_control)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in ("/api/pdf", "/api/calculate"):
            self._json(404, {"error": "Неизвестный запрос."})
            return
        limit = MAX_PDF_BYTES if path == "/api/pdf" else MAX_JSON_BYTES
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"error": "Некорректная длина запроса."})
            return
        if length <= 0:
            self._json(400, {"error": "Пустой запрос."})
            return
        if length > limit:
            self._json(413, {"error": "Слишком большой запрос."})
            return
        body = self.rfile.read(length)
        try:
            if path == "/api/pdf":
                if not body.startswith(b"%PDF-"):
                    self._json(400, {"error": "Загрузите файл PDF."})
                    return
                self._json(200, read_pdf(body))
                return
            try:
                data = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"error": "Некорректный запрос."})
                return
            if not isinstance(data, dict):
                self._json(400, {"error": "Некорректный запрос."})
                return
            zones = [calculate_zone(zone) for zone in parse_zones(data.get("zones") or [])]
            result = {
                "zones": zones,
                "totals": combine(zones),
                "assumptions": [
                    "Один уровень, ячейка 400×400 мм, крабы, нониус через 1 м по несущему профилю.",
                    "Два слоя листа 12,5 мм, формат 1200×2500. Запас 10 % на расходные материалы.",
                    "Контур зоны — прямоугольник заданных ширины и длины. Кривые, ниши и коммуникации сюда не входят.",
                    "Перед закупкой ведомость проверяет Георгий.",
                ],
            }
            if data.get("build_sketchup"):
                result["sketchup"] = build_in_sketchup(zones)
            self._json(200, result)
            return
        except ValueError as error:
            self._json(400, {"error": str(error)})
        except Exception as error:
            sys.stderr.write(f"Ошибка обработки запроса: {type(error).__name__}\n")
            self._json(500, {"error": "Не удалось обработать запрос."})


def main() -> None:
    os.chdir(ROOT)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://127.0.0.1:{PORT}/материалы-по-проекту.html"
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    print(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
