# -*- coding: utf-8 -*-
"""Локальный сервер калькулятора материалов и запуска SketchUp."""

from __future__ import annotations

import hashlib
import json
import io
import mimetypes
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from pypdf import PdfReader

from engine import ZoneInput, calculate_zone, combine, extract_page_areas, ruby_for_zones
import project_calc

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "sketchup-out"
SKETCHUP = Path(r"C:\Program Files\SketchUp\SketchUp 2027\SketchUp\SketchUp.exe")
HOST = "0.0.0.0"
PORT = int(os.environ.get("PORT", "8765"))
MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024


def load_dotenv() -> None:
    """Читает локальный .env (в git не попадает) с токеном бота."""
    path = ROOT / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv()
SITE_URL = os.environ.get("SITE_URL", "https://gkl-site-w3kn.onrender.com").rstrip("/")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_SECRET = hashlib.sha256(TELEGRAM_TOKEN.encode()).hexdigest()[:40] if TELEGRAM_TOKEN else ""
BOT_USERNAME: dict[str, str | None] = {"value": None}
CALCULATOR_URL = os.environ.get(
    "CALCULATOR_URL", "https://gkl-premium-work-calculator.onrender.com/"
).strip()
CALCULATOR_BASE = CALCULATOR_URL.rstrip("/")
CALC_STATE: dict = {"ready": False, "busy": False, "checked": 0.0}
CALC_LOCK = threading.Lock()
TELEGRAM_WELCOME_TEXT = (
    "Здравствуйте! Это бот ГКЛ Премиум — монтаж ГКЛ и малярные работы в Нижнем Новгороде.\n\n"
    "Предлагаем вам поучаствовать в тесте нашего калькулятора стоимости работ и материалов "
    "по PDF-дизайн-проекту. Результат можно обсудить в чате."
)
TELEGRAM_SHORT_DESCRIPTION = (
    "Монтаж ГКЛ и малярные работы в Нижнем Новгороде. Калькулятор стоимости по PDF-проекту."
)
TELEGRAM_WELCOME_FILE = ROOT / "images" / "bot-welcome.jpg"
TELEGRAM_AVATAR_FILE = ROOT / "images" / "bot-avatar.jpg"
TELEGRAM_STATE: dict = {"chat_id": None, "text": "", "error": "", "updated": ""}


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


def telegram_call(method: str, payload: dict | None = None) -> dict:
    if not TELEGRAM_TOKEN:
        raise RuntimeError("Telegram-бот не настроен")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}",
        data=json.dumps(payload or {}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        raise RuntimeError(f"Telegram API {method}: {body[:300]}") from None
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API: {data.get('description', 'ошибка')}")
    return data


def telegram_call_file(method: str, fields: dict, files: dict) -> dict:
    """Запрос к Telegram с загрузкой файлов (multipart/form-data)."""
    if not TELEGRAM_TOKEN:
        raise RuntimeError("Telegram-бот не настроен")
    boundary = "----GklBot" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        parts.append(str(value).encode("utf-8"))
        parts.append(b"\r\n")
    for name, (filename, content_type, content) in files.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
        )
        parts.append(content)
        parts.append(b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}",
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        raise RuntimeError(f"Telegram API {method}: {body[:300]}") from None
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API {method}: {data.get('description', 'ошибка')}")
    return data


def telegram_username() -> str | None:
    if BOT_USERNAME["value"] or not TELEGRAM_TOKEN:
        return BOT_USERNAME["value"]
    try:
        result = telegram_call("getMe").get("result") or {}
        BOT_USERNAME["value"] = result.get("username")
    except Exception as error:
        sys.stderr.write(f"Telegram getMe: {type(error).__name__}\n")
    return BOT_USERNAME["value"]


def telegram_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "Калькулятор ПДФ", "url": f"{SITE_URL}/calculator"},
                {"text": "Сайт ГКЛ Премиум", "url": f"{SITE_URL}/"},
            ]
        ]
    }


def telegram_reply(chat_id, text: str = "") -> None:
    if not chat_id:
        return
    command = text.strip().split(maxsplit=1)[0].lower() if text.strip() else ""
    if command in ("", "/start"):
        if TELEGRAM_WELCOME_FILE.is_file():
            try:
                telegram_call_file(
                    "sendPhoto",
                    {
                        "chat_id": chat_id,
                        "caption": TELEGRAM_WELCOME_TEXT,
                        "reply_markup": json.dumps(telegram_keyboard(), ensure_ascii=False),
                    },
                    {"photo": ("bot-welcome.jpg", "image/jpeg", TELEGRAM_WELCOME_FILE.read_bytes())},
                )
                return
            except Exception as error:
                sys.stderr.write(f"Telegram sendPhoto: {type(error).__name__}\n")
        # Если фото не ушло, присылаем хотя бы текст с кнопками.
    telegram_call(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": TELEGRAM_WELCOME_TEXT,
            "reply_markup": telegram_keyboard(),
        },
    )


def setup_telegram() -> None:
    """Ставит вебхук, команды, описание и аватар бота. Вызывается только на публичном сервере."""
    if not TELEGRAM_TOKEN:
        return
    telegram_username()
    calls = [
        (
            "setWebhook",
            {
                "url": f"{SITE_URL}/api/telegram/webhook",
                "secret_token": TELEGRAM_SECRET,
                "allowed_updates": ["message"],
            },
        ),
        (
            "setMyCommands",
            {
                "commands": [
                    {"command": "start", "description": "Начать и открыть кнопки"},
                    {"command": "site", "description": "Перейти на сайт"},
                    {"command": "calc", "description": "Открыть калькулятор"},
                ]
            },
        ),
        ("setMyDescription", {"description": TELEGRAM_WELCOME_TEXT}),
        ("setMyShortDescription", {"short_description": TELEGRAM_SHORT_DESCRIPTION}),
    ]
    for method, payload in calls:
        try:
            telegram_call(method, payload)
        except Exception as error:
            sys.stderr.write(f"Telegram {method}: {type(error).__name__}\n")
    try:
        set_telegram_avatar()
    except Exception as error:
        sys.stderr.write(f"Telegram setMyProfilePhoto: {type(error).__name__}\n")


def set_telegram_avatar() -> None:
    """Ставит аватар бота. Telegram принимает его только загрузкой файла (attach://), не по ссылке."""
    if not TELEGRAM_TOKEN or not TELEGRAM_AVATAR_FILE.is_file():
        return
    telegram_call_file(
        "setMyProfilePhoto",
        {"photo": json.dumps({"type": "static", "photo": "attach://avatar"})},
        {"avatar": ("bot-avatar.jpg", "image/jpeg", TELEGRAM_AVATAR_FILE.read_bytes())},
    )


def calculator_check() -> bool:
    try:
        request = urllib.request.Request(
            f"{CALCULATOR_BASE}/health", headers={"User-Agent": "GKL-Premium/1.0"}
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            ok = response.status == 200
    except Exception:
        ok = False
    CALC_STATE["ready"] = ok
    CALC_STATE["checked"] = time.time()
    return ok


def calculator_wake() -> None:
    """Пингует калькулятор, пока он не проснётся; вызывается в фоне."""
    try:
        deadline = time.time() + 180
        while time.time() < deadline:
            if calculator_check():
                return
            time.sleep(3)
    finally:
        with CALC_LOCK:
            CALC_STATE["busy"] = False


def start_calculator_wake() -> None:
    with CALC_LOCK:
        if CALC_STATE["busy"]:
            return
        CALC_STATE["busy"] = True
    threading.Thread(target=calculator_wake, daemon=True).start()


def calculator_status() -> dict:
    fresh = time.time() - CALC_STATE["checked"] < 60
    ready = bool(CALC_STATE["ready"] and fresh)
    if not ready and not CALC_STATE["busy"]:
        start_calculator_wake()
    return {"ready": ready, "busy": CALC_STATE["busy"], "url": CALCULATOR_URL}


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

    def _telegram_webhook(self) -> None:
        if not TELEGRAM_TOKEN:
            self._json(404, {"error": "Неизвестный запрос."})
            return
        if self.headers.get("X-Telegram-Bot-Api-Secret-Token") != TELEGRAM_SECRET:
            self._json(403, {"error": "Доступ запрещён."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"error": "Некорректная длина запроса."})
            return
        if not 0 < length <= MAX_JSON_BYTES:
            self._json(413 if length > MAX_JSON_BYTES else 400, {"error": "Некорректный запрос."})
            return
        try:
            update = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(400, {"error": "Некорректный запрос."})
            return
        self._json(200, {"ok": True})
        message = update.get("message") if isinstance(update, dict) else None
        chat = message.get("chat") if isinstance(message, dict) else None
        text = message.get("text") if isinstance(message, dict) else ""
        chat_id = chat.get("id") if isinstance(chat, dict) else None
        TELEGRAM_STATE.update(
            chat_id=chat_id,
            text=(text or "")[:80],
            updated=time.strftime("%Y-%m-%d %H:%M:%S"),
        )
        try:
            telegram_reply(chat_id, text or "")
            TELEGRAM_STATE["error"] = ""
        except Exception as error:
            TELEGRAM_STATE["error"] = f"{type(error).__name__}: {error}"[:300]
            sys.stderr.write(f"Telegram reply: {type(error).__name__}\n")

    def do_GET(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/health":
            self._json(200, {"status": "ok"})
            return
        if path == "/calculator":
            # Короткий адрес калькулятора материалов по проекту.
            self.send_response(302)
            self.send_header("Location", "/" + quote("материалы-по-проекту.html"))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if path == "/calc":
            page = ROOT / "calc.html"
            if page.is_file():
                self._send(200, page.read_bytes(), "text/html; charset=utf-8")
            else:
                self._json(404, {"error": "Файл не найден."})
            return
        if path == "/api/calc-status":
            self._json(200, calculator_status())
            return
        if path == "/api/materials/projects":
            self._json(200, {"projects": project_calc.list_projects()})
            return
        if path == "/api/telegram/status":
            if not TELEGRAM_TOKEN or self.headers.get("X-Telegram-Bot-Api-Secret-Token") != TELEGRAM_SECRET:
                self._json(404, {"error": "Файл не найден."})
                return
            self._json(200, {"bot": BOT_USERNAME["value"], **TELEGRAM_STATE})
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
        if path == "/api/telegram/webhook":
            self._telegram_webhook()
            return
        if path not in ("/api/pdf", "/api/calculate", "/api/materials/calculate"):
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
            if path == "/api/materials/calculate":
                project_id = str(data.get("project_id") or "").strip()
                try:
                    self._json(200, project_calc.calculate_project(project_id))
                except KeyError:
                    self._json(404, {"error": "Проект не найден."})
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
    if os.environ.get("PORT") or os.environ.get("RENDER"):
        # На публичном хостинге сервер сам поднимает вебхук Telegram.
        setup_telegram()
    url = f"http://127.0.0.1:{PORT}/материалы-по-проекту.html"
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    print(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
