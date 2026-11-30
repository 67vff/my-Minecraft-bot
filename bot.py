#!/usr/bin/env python3
"""
MakaCraft Telegram-бот — работает через RCON, БЕЗ доступа к БД.
Один процесс делает всё:
  • поллинг Telegram (команды /start, /link, /buy и т.д.);
  • HTTP-сервер BotHost: POST /ban от плагина → уведомление в admin_chat;
  • GET /health для проверки живости.

Настройки — config.json рядом с bot.py:
{
  "token": "123456:ABC",
  "rcon": {"host": "127.0.0.1", "port": 25578, "password": "rcon пароль"},
  "admin_chat": "123456789",
  "payments_enabled": false,
  "bothost": {"enabled": true, "host": "0.0.0.0", "port": 8080, "secret": "МойСекретныйКлюч"}
}

Переменные окружения (переопределяют config.json, удобно для панели):
  TELEGRAM_TOKEN, ADMIN_CHAT_ID, BOTHOST_SECRET, BOTHOST_HOST, BOTHOST_PORT (или PORT)

Запуск:
  python bot.py              — обычный режим (Telegram-поллинг + BotHost)
  python bot.py --bothost    — только приёмник /ban (без Telegram-поллинга)
  python bot.py --selftest   — проверка RCON
"""
import json
import os
import socket
import struct
import sys
import time
import urllib.parse
import urllib.request
import hmac
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://api.telegram.org/bot"
LINKS_FILE = os.path.join(HERE, "links.json")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ---------------- Конфиг ----------------

def load_config():
    path = os.path.join(HERE, "config.json")
    cfg = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    # Переопределение переменными окружения (для панели BotHost)
    if os.environ.get("TELEGRAM_TOKEN"):
        cfg["token"] = os.environ["TELEGRAM_TOKEN"]
    if os.environ.get("ADMIN_CHAT_ID"):
        cfg["admin_chat"] = os.environ["ADMIN_CHAT_ID"]
    bc = cfg.get("bothost") or {}
    if os.environ.get("BOTHOST_SECRET"):
        bc["secret"] = os.environ["BOTHOST_SECRET"]
    if os.environ.get("BOTHOST_HOST"):
        bc["host"] = os.environ["BOTHOST_HOST"]
    if os.environ.get("BOTHOST_PORT"):
        bc["port"] = int(os.environ["BOTHOST_PORT"])
    elif os.environ.get("PORT"):
        bc["port"] = int(os.environ["PORT"])
    cfg["bothost"] = bc
    return cfg


# ---------------- RCON ----------------

def _send_packet(sock, req_id, ptype, body):
    payload = struct.pack("<ii", req_id, ptype) + body.encode("utf-8") + b"\x00\x00"
    sock.sendall(struct.pack("<i", len(payload)) + payload)


def _read_packet(sock):
    raw = sock.recv(4)
    if len(raw) < 4:
        return -1, ""
    (length,) = struct.unpack("<i", raw)
    data = b""
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            break
        data += chunk
    if len(data) < 8:
        return -1, ""
    req_id, _typ = struct.unpack("<ii", data[0:8])
    text = data[8:-2]
    try:
        return req_id, text.decode("utf-8", "replace")
    except Exception:
        return req_id, text.decode("cp866", "replace")


def rcon_exec(cfg, command):
    rc = cfg.get("rcon", {})
    host = rc.get("host", "127.0.0.1")
    port = rc.get("port", 25578)
    password = rc.get("password", "")
    try:
        with socket.create_connection((host, port), timeout=10) as sock:
            _send_packet(sock, 1, 3, password)
            req_id, _ = _read_packet(sock)
            if req_id == -1:
                return "FAIL auth"
            _send_packet(sock, 2, 2, command)
            deadline = time.time() + 10
            output = []
            while time.time() < deadline:
                req_id, text = _read_packet(sock)
                if req_id == 2:
                    output.append(text)
                    break
            return " ".join(x.strip() for x in output).strip()
    except Exception as e:
        return "FAIL " + str(e)


# ---------------- Telegram ----------------

def api(cfg, method, **params):
    url = API + cfg["token"] + "/" + method
    data = urllib.parse.urlencode(params).encode()
    try:
        with urllib.request.urlopen(url, data=data, timeout=30) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        print("[bot] API error:", e, flush=True)
        return {}


def send(cfg, chat, text):
    api(cfg, "sendMessage", chat_id=chat, text=text)


# ---------------- BotHost: приём банов ----------------

def format_ban(data):
    return (
        "🚫 БАН НА СЕРВЕРЕ\n"
        "Игрок: {player_name}\n"
        "UUID: {uuid}\n"
        "IP: {ip}\n"
        "HWID: {hwid}\n"
        "Причина: {reason}\n"
        "Время: {time}"
    ).format(
        player_name=data.get("player_name", "?"),
        uuid=data.get("uuid", "?"),
        ip=data.get("ip", "?"),
        hwid=data.get("hwid", "N/A"),
        reason=data.get("reason", "не указана"),
        time=data.get("time", "?"),
    )


def notify_ban(cfg, data):
    text = format_ban(data)
    print("[bothost] БАН:", text.replace("\n", " | "), flush=True)
    chat = str(cfg.get("admin_chat", "") or "").strip()
    if not chat:
        print("[bothost] admin_chat не указан — уведомление только в консоль", flush=True)
        return
    send(cfg, chat, text)


def make_bothost_handler(cfg):
    secret = str((cfg.get("bothost") or {}).get("secret", "") or "")

    class Handler(BaseHTTPRequestHandler):
        def _json(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/health":
                self._json(200, {"ok": True, "service": "makacraft-bothost"})
            elif path == "/":
                self._json(200, {"ok": True, "service": "makacraft-bothost",
                                 "endpoints": ["/health", "/ban"]})
            else:
                self._json(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            if urllib.parse.urlparse(self.path).path != "/ban":
                self._json(404, {"ok": False, "error": "not found"})
                return
            if secret:
                auth = self.headers.get("Authorization", "")
                if not hmac.compare_digest(auth, "Bearer " + secret):
                    self._json(401, {"ok": False, "error": "unauthorized"})
                    return
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
            except ValueError:
                length = 0
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                self._json(400, {"ok": False, "error": "bad json"})
                return
            try:
                notify_ban(cfg, data)
            except Exception as e:
                print("[bothost] ошибка отправки:", e, flush=True)
            self._json(200, {"ok": True})

        def log_message(self, *args):
            pass

    return Handler


def start_bothost(cfg):
    bc = cfg.get("bothost") or {}
    if not bc.get("enabled", True):
        print("[bothost] выключен в конфиге", flush=True)
        return None
    host = str(bc.get("host", "0.0.0.0"))
    port = int(bc.get("port", 8080))
    try:
        server = ThreadingHTTPServer((host, port), make_bothost_handler(cfg))
    except Exception as e:
        print("[bothost] не удалось запустить на %s:%s — %s" % (host, port, e), flush=True)
        return None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print("[bothost] слушает http://%s:%s/ban (Bearer <secret>)" % (host, port), flush=True)
    return server


# ---------------- links.json ----------------

def load_links():
    if os.path.exists(LINKS_FILE):
        try:
            with open(LINKS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_links(links):
    with open(LINKS_FILE, "w", encoding="utf-8") as f:
        json.dump(links, f, ensure_ascii=False, indent=2)


# ---------------- Оплата (заготовки) ----------------

def create_invoice(cfg, chat, item, amount):
    return False


def check_payment(cfg, chat, item):
    return False


# ---------------- Команды ----------------

def handle(cfg, chat, text):
    text = (text or "").strip()
    if not text.startswith("/"):
        return
    cmd, _, arg = text[1:].partition(" ")
    cmd = cmd.lower().split("@")[0]
    arg = arg.strip()
    links = load_links()

    if cmd == "start":
        send(cfg, chat, "Привет! Бот сети MakaCraft.\n"
                        "Привязка: зайди в игру и напиши /logibot, потом сюда: /link КОД\n"
                        "Покупки: /buy privilege 2 | /buy coins 100 | /buy case donate | /buy kit vip\n"
                        "Справка: /help")

    elif cmd == "help":
        send(cfg, chat, "/link КОД — привязать аккаунт\n"
                        "/confirm КОД — подтвердить вход (2FA)\n"
                        "/approve КОД — подтвердить действие админа\n"
                        "/buy privilege N | coins N | nuggets N | case ТИП | kit КИТ\n"
                        "/status — статус\n"
                        "2FA включается в игре: /twofa on")

    elif cmd == "link":
        if not arg:
            send(cfg, chat, "Укажи код: /link 123456")
            return
        result = rcon_exec(cfg, "linkcode " + arg)
        if result.startswith("OK "):
            nick = result[3:].strip()
            links[chat] = nick
            save_links(links)
            send(cfg, chat, "Готово, аккаунт привязан: " + nick + ".\n2FA: в игре /twofa on")
        else:
            send(cfg, chat, "Код не подошёл. Возьми новый в игре: /logibot")

    elif cmd == "confirm":
        if not arg:
            send(cfg, chat, "Укажи код: /confirm 123456")
            return
        result = rcon_exec(cfg, "confirm2fa " + arg)
        send(cfg, chat, "Вход подтверждён." if result.startswith("OK") else "Код не подошёл.")

    elif cmd == "approve":
        admin_chat = str(cfg.get("admin_chat_id", "")).strip()
        if admin_chat and str(chat) != admin_chat:
            send(cfg, chat, "Нет доступа к подтверждению действий.")
            return
        if not arg:
            send(cfg, chat, "Укажи код: /approve 123456")
            return
        result = rcon_exec(cfg, "approve " + arg)
        if result.startswith("OK"):
            send(cfg, chat, "✅ Действие подтверждено и выполнено.")
        else:
            send(cfg, chat, "Не получилось: " + result.strip())

    elif cmd == "status":
        nick = links.get(chat)
        if not nick:
            send(cfg, chat, "Аккаунт не привязан. /link КОД")
            return
        send(cfg, chat, "Привязан игрок: " + nick)

    elif cmd == "twofa":
        send(cfg, chat, "2FA включается/выключается в игре командой /twofa on или /twofa off.")

    elif cmd == "buy":
        nick = links.get(chat)
        if not nick:
            send(cfg, chat, "Сначала привяжи аккаунт: /link КОД")
            return
        parts = arg.split()
        if not parts:
            send(cfg, chat, "Пример: /buy privilege 2 | /buy coins 100 | /buy kit vip")
            return
        kind = parts[0].lower()
        value = parts[1] if len(parts) > 1 else ""
        if kind not in ("privilege", "coins", "nuggets", "case", "kit") or not value:
            send(cfg, chat, "Неизвестный товар. Пример: /buy privilege 2")
            return
        if not cfg.get("payments_enabled", False):
            send(cfg, chat, "Оплата пока не подключена — этим занимается владелец сервера.")
            return
        if not check_payment(cfg, chat, kind + ":" + value):
            if not create_invoice(cfg, chat, kind + ":" + value, 0):
                send(cfg, chat, "Не удалось создать счёт на оплату.")
            return
        result = rcon_exec(cfg, "grant " + nick + " " + kind + " " + value)
        if result.startswith("OK"):
            send(cfg, chat, "Готово: " + kind + " " + value + " выдано игроку " + nick + ".")
        else:
            send(cfg, chat, "Не получилось выдать: " + result)

    else:
        send(cfg, chat, "Не знаю такую команду. /help")


def selftest(cfg):
    print("RCON:", rcon_exec(cfg, "list")[:200])
    print("grant: ", rcon_exec(cfg, "grant TestBot1 coins 1"))
    print("SELFTEST DONE")


# ---------------- main ----------------

def main():
    cfg = load_config()

    if "--selftest" in sys.argv:
        selftest(cfg)
        return

    if "--bothost" in sys.argv:
        server = start_bothost(cfg)
        if server is None:
            return
        print("[bothost] режим приёмника (без Telegram-поллинга). Ctrl+C — выход", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        server.shutdown()
        return

    # Обычный режим: BotHost в потоке + Telegram-поллинг
    start_bothost(cfg)
    offset = 0
    print("[bot] запущен (RCON-режим, Telegram-поллинг)", flush=True)

    # Проверим токен, чтобы сразу видеть проблему
    me = api(cfg, "getMe")
    if not me.get("ok"):
        print("[bot] ВНИМАНИЕ: getMe не удался — проверь token в config.json / TELEGRAM_TOKEN", flush=True)
    else:
        print("[bot] бот: @" + me["result"].get("username", "?"), flush=True)

    while True:
        try:
            resp = api(cfg, "getUpdates", offset=offset, timeout=25)
            for upd in resp.get("result", []):
                offset = max(offset, upd["update_id"] + 1)
                msg = upd.get("message") or upd.get("edited_message")
                if msg and msg.get("text"):
                    try:
                        handle(cfg, str(msg["chat"]["id"]), msg["text"])
                    except Exception as e:
                        print("[bot] handle error:", e, flush=True)
        except KeyboardInterrupt:
            break
        except Exception as e:
            print("[bot] loop:", e, flush=True)
            time.sleep(3)


if __name__ == "__main__":
    main()
