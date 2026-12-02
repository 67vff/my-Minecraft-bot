"""MakaCore v2 bridge. Single process, multiple configured Minecraft servers."""
import asyncio
import hmac
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect, HTTPException

log = logging.getLogger('makacore')
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)
CODE = re.compile(r'[0-9]{6}')
ID = re.compile(r'[A-Za-z0-9_-]{1,80}')
MAX_PENDING = 2000
MAX_HISTORY = 20000
MODES = {"standard": "Штатный режим", "allow": "Разрешить команды", "sleep": "Безопасный сон"}
CATALOG = {'captcha': {'description': 'Ввод кода капчи', 'usage': '/captcha <код>'}, 'xran': {'description': 'Личное хранилище', 'usage': '/xran'}, 'ec': {'description': 'Эндер-сундук (свой или чужой для админа)', 'usage': '/ec [ник]'}, 'craft': {'usage': '/craft'}, 'loom': {'usage': '/loom'}, 'carttable': {'usage': '/carttable'}, 'grindstone': {'usage': '/grindstone'}, 'exps': {'description': 'Конвертация опыта в монеты', 'usage': '/exps <15|30|50|100|all>'}, 'pl1': {'description': 'Печка Шахтёра 1', 'usage': '/pl1'}, 'pl2': {'usage': '/pl2'}, 'pl3': {'usage': '/pl3'}, 'rtp': {'description': 'Случайная телепортация', 'usage': '/rtp'}, 'rtpmenu': {'description': 'Выбор измерения для случайной телепортации', 'usage': '/rtpmenu [world|world_nether|world_the_end]'}, 'sethome': {'usage': '/sethome [имя]'}, 'home': {'usage': '/home [имя]'}, 'delhome': {'usage': '/delhome <имя>'}, 'balanse': {'usage': '/balanse <ник>'}, 'ext': {'description': 'Потушить себя', 'usage': '/ext'}, 'near': {'description': 'Кто рядом (радиус 100)', 'usage': '/near'}, 'ptime': {'usage': '/ptime <day|night|reset|число>'}, 'pweather': {'usage': '/pweather <clear|rain|reset>'}, 'ignore': {'usage': '/ignore <ник>'}, 'seen': {'usage': '/seen <ник>'}, 'tpa': {'usage': '/tpa <ник>'}, 'tpahere': {'usage': '/tpahere <ник>'}, 'tpaccept': {'usage': '/tpaccept'}, 'tpdeny': {'usage': '/tpdeny'}, 'kit': {'description': 'Меню китов', 'usage': '/kit'}, 'grant': {'usage': '/grant <ник> <coins|nuggets|privilege|case|kit> <значение> [кол-во]', 'permission': 'makacore.admin'}, 'linkcode': {'usage': '/linkcode <код>', 'permission': 'makacore.admin'}, 'deny2fa': {'usage': '/deny2fa <код>', 'permission': 'makacore.admin'}, 'confirm2fa': {'usage': '/confirm2fa <код>', 'permission': 'makacore.admin'}, 'twofa': {'usage': '/twofa <on|off>'}, 'shop': {'description': 'Магазин за самородки', 'usage': '/shop'}, 'ah': {'description': 'Аукцион', 'usage': '/ah | /ah sell <цена> [coins|nuggets] | /ah my | /ah cancel <id> | /ah claim', 'aliases': ['auction']}, 'makaver': {'description': 'Показать сборку плагина', 'usage': '/makaver'}, 'servers': {'description': 'Меню выбора сервера сети', 'usage': '/servers'}, 'hub': {'description': 'Переход в Лобби', 'usage': '/hub', 'aliases': ['lobby']}, 'survival': {'description': 'Переход на сервер Выживания', 'usage': '/survival'}, 'admin': {'description': 'Админ-панель', 'usage': '/admin'}, 'buildlobby': {'description': 'Построить лобби-спавн', 'usage': '/buildlobby', 'permission': 'makacore.admin'}, 'logibot': {'description': 'Код авторизации через Telegram', 'usage': '/logibot'}, 'makabackup': {'description': 'Мощный бэкап миров (дедупликация, проверка, восстановление)', 'usage': '/makabackup <create [full]|list|verify <id>|restore <id>|prune|status>', 'aliases': ['mbackup'], 'permission': 'makacore.admin'}, 'blocklog': {'description': 'Лог изменений блоков и откат гриферства', 'usage': '/blocklog <rollback <ник> [мин]|inspect <ник>|purge <дней>|stats>', 'permission': 'makacore.admin'}, 'makaledger': {'description': 'Криптографический журнал (проверка целостности)', 'usage': '/makaledger <verify|status|anchor|trust>', 'aliases': ['ledger'], 'permission': 'makacore.admin'}, 'kill': {'usage': '/kill <ник> | /kill mobs peaceful|hostile|all', 'permission': 'makacore.admin'}, 'makareload': {'description': 'Перечитать config.yml', 'usage': '/makareload', 'permission': 'makacore.admin'}, 'approve': {'usage': '/approve <код>', 'permission': 'makacore.admin'}, 'serwarp': {'usage': '/serwarp <имя>', 'permission': 'makacore.admin'}, 'invsee': {'usage': '/invsee <ник>', 'permission': 'makacore.admin'}, 'repair': {'usage': '/repair [all]', 'permission': 'makacore.admin'}, 'feed': {'usage': '/feed', 'permission': 'makacore.admin'}, 'heal': {'usage': '/heal', 'permission': 'makacore.admin'}, 'day': {'usage': '/day', 'permission': 'makacore.admin'}, 'night': {'usage': '/night', 'permission': 'makacore.admin'}, 'tpaall': {'usage': '/tpaall', 'permission': 'makacore.admin'}, 'gm': {'usage': '/gm <0|1|2|3>', 'permission': 'makacore.admin'}, 'setspawnl': {'usage': '/setspawnl', 'permission': 'makacore.admin'}, 'border': {'usage': '/border <мир> <радиус>', 'permission': 'makacore.admin'}, 'case': {'usage': '/case set <donate|coins|nuggets> | /case key <ник> <тип> <кол-во>', 'permission': 'makacore.admin'}, 'ban': {'description': 'Забанить игрока (аккаунт) и уведомить Telegram-бота', 'usage': '/ban <ник> [причина]', 'permission': 'makacore.admin'}, 'banip': {'description': 'Забанить по IP и уведомить Telegram-бота', 'usage': '/banip <ник|IP> [причина]', 'permission': 'makacore.admin'}, 'banhwid': {'description': 'Забанить по HWID и уведомить Telegram-бота', 'usage': '/banhwid <ник|HWID> [причина]', 'permission': 'makacore.admin'}, 'unban': {'description': 'Снять бан по нику, UUID, IP или HWID', 'usage': '/unban <ник|UUID|IP|HWID>', 'permission': 'makacore.admin'}, 'hologram': {'description': 'Голограммы (текст + вращающийся предмет)', 'usage': '/hologram <create|add|set|remove|delete|list|tp|move|item|spawn|reload>', 'aliases': ['holo'], 'permission': 'makacore.admin'}, 'login': {'usage': '/login <пароль>'}, 'register': {'usage': '/register <пароль>'}}
OK = "Команда обработана плагином. Фактический результат проверь в Minecraft."
LOCAL_ONLY = {"captcha","login","register","linkcode","logibot","twofa","approve","confirm2fa","deny2fa"}

def game_command(text):
    if not isinstance(text,str) or not text.startswith("/") or len(text)>900 or any(ord(c)<32 or 127<=ord(c)<=159 for c in text):return False
    root=text[1:].split(" ",1)[0].lower()
    return root in CATALOG and root not in LOCAL_ONLY


def same(a, b):
    return isinstance(a, str) and hmac.compare_digest(a.encode(), b.encode())


def settings():
    required = ('BOT_TOKEN', 'ADMIN_ID', 'PUBLIC_URL', 'API_SECRET', 'WEBHOOK_SECRET')
    s = {k: os.environ.get(k, '') for k in required}
    if not all(s.values()):
        raise RuntimeError('Missing required environment variables: ' + ', '.join(k for k in required if not s[k]))
    if any(v.startswith('REPLACE_WITH') for v in s.values()):
        raise RuntimeError('Replace placeholder environment variables')
    s['ADMIN_ID'] = int(s['ADMIN_ID'])
    s['PUBLIC_URL'] = s['PUBLIC_URL'].rstrip('/')
    u = urlsplit(s['PUBLIC_URL'])
    if u.scheme != 'https' or not u.hostname or u.path or u.query or u.fragment or u.username:
        raise RuntimeError('PUBLIC_URL must be an HTTPS origin')
    if len(s['API_SECRET']) < 32 or not re.fullmatch(r'[A-Za-z0-9_-]{32,256}', s['WEBHOOK_SECRET']) or same(s['API_SECRET'], s['WEBHOOK_SECRET']):
        raise RuntimeError('Use two separate strong secrets')
    s['SERVER_ID'] = os.getenv('SERVER_ID', 'survival')  # legacy database owner
    raw = os.getenv('SERVER_IDS', 'survival,lobby,auth')
    s['SERVER_IDS'] = tuple(dict.fromkeys(v.strip() for v in raw.split(',') if v.strip()))
    if not s['SERVER_IDS'] or len(s['SERVER_IDS']) > 16 or any(not ID.fullmatch(v) for v in s['SERVER_IDS']):
        raise RuntimeError('Invalid SERVER_IDS')
    s['DATABASE_PATH'] = os.getenv('DATABASE_PATH', 'data/makacore.db')
    s['ENABLE_PLAYER_LINKING'] = os.getenv('ENABLE_PLAYER_LINKING', 'false').lower() == 'true'
    s['ENABLE_PLAYER_2FA'] = os.getenv('ENABLE_PLAYER_2FA', 'false').lower() == 'true'
    s['LINK_IDS'] = {s['ADMIN_ID']} | {int(v) for v in os.getenv('LINK_ALLOWED_IDS', '').split(',') if v.strip()}
    if s['ADMIN_ID'] <= 0 or not ID.fullmatch(s['SERVER_ID']) or any(i <= 0 for i in s['LINK_IDS']):
        raise RuntimeError('Invalid ADMIN_ID, SERVER_ID or LINK_ALLOWED_IDS')
    return s


class Bridge:
    def __init__(self, cfg, http):
        self.cfg, self.http = cfg, http
        self.sockets = {}
        self.sessions = {}
        self.locks = {sid: asyncio.Lock() for sid in cfg['SERVER_IDS']}
        self.telegram_lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.next_send = 0.0
        self.pending = {}
        self.last_link = float('-inf')
        self.webhook_ready = False
        self.mode_lock = asyncio.Lock()
        self.mode_confirmed = {}
        self.sync_tasks = set()
        self.allow_ticket = None
        path = cfg['DATABASE_PATH']
        if path != ':memory:':
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=1)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        PRAGMA secure_delete=ON;
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, name TEXT, chat INTEGER, text TEXT, code TEXT, created REAL, state TEXT, error TEXT DEFAULT '', message_id INTEGER);
        CREATE INDEX IF NOT EXISTS event_state ON events(state,created);
        CREATE INDEX IF NOT EXISTS event_challenge ON events(chat,code,created);
        CREATE TABLE IF NOT EXISTS updates(id INTEGER PRIMARY KEY, created REAL);
        CREATE TABLE IF NOT EXISTS commands(id TEXT PRIMARY KEY, chat INTEGER, event_id TEXT, created REAL, state TEXT);
        CREATE INDEX IF NOT EXISTS command_created ON commands(created);
        UPDATE events SET state='uncertain', error='restart during send' WHERE state='sending';
        UPDATE commands SET state='uncertain' WHERE state='sent';
        ''')
        # Upgrade the old single-server database transactionally. Old challenges
        # are invalidated because their live connection cannot be established.
        with self.db:
            cols = {r[1] for r in self.db.execute('PRAGMA table_info(events)')}
            if 'server' not in cols:
                self.db.execute("ALTER TABLE events ADD COLUMN server TEXT NOT NULL DEFAULT ''")
                legacy = cfg['SERVER_ID']
                self.db.execute("UPDATE commands SET event_id=? || ':' || event_id WHERE event_id IS NOT NULL", (legacy,))
                self.db.execute("UPDATE events SET id=? || ':' || id, server=?", (legacy,legacy))
            if 'session' not in cols:
                self.db.execute("ALTER TABLE events ADD COLUMN session TEXT NOT NULL DEFAULT ''")
            self.db.execute("UPDATE events SET state='expired',code=NULL,text='' WHERE code IS NOT NULL AND state IN ('queued','delivered','sending','uncertain')")
            self.db.execute('CREATE INDEX IF NOT EXISTS event_server_code ON events(server,chat,code,created)')
            if 'button' not in cols:
                self.db.execute("ALTER TABLE events ADD COLUMN button TEXT")
            self.db.execute('CREATE UNIQUE INDEX IF NOT EXISTS event_button ON events(button)')
            self.db.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        saved = self.db.execute("SELECT value FROM settings WHERE key='mode'").fetchone()
        self.desired_mode = saved[0] if saved and saved[0] in MODES else None

    async def telegram(self, method, data, deadline=None):
        # Never log HTTP exceptions/URLs: the URL contains the bot token.
        async with self.telegram_lock:
            for attempt in range(3):
                wait = max(0, self.next_send - time.monotonic())
                if wait > 10:
                    return 'rate_limited', None
                if deadline is not None and time.time() + wait >= deadline:
                    return 'expired', None
                await asyncio.sleep(wait)
                if deadline is not None and time.time() >= deadline:
                    return 'expired', None
                self.next_send = time.monotonic() + 1.05
                try:
                    r = await self.http.post('https://api.telegram.org/bot' + self.cfg['BOT_TOKEN'] + '/' + method, json=data)
                    j = r.json()
                    if not isinstance(j, dict):
                        return 'uncertain', None
                except (httpx.HTTPError, ValueError):
                    return 'uncertain', None
                if r.status_code == 429 or j.get('error_code') == 429:
                    try:
                        delay = max(1, int(j.get('parameters', {}).get('retry_after', 1)))
                    except (ValueError, TypeError, AttributeError):
                        delay = 60
                    self.next_send = max(self.next_send, time.monotonic() + delay)
                    if delay > 10 or attempt == 2:
                        return 'rate_limited', None
                    continue
                if r.is_success and j.get('ok') is True:
                    return 'delivered', j.get('result')
                return ('uncertain' if r.status_code >= 500 else 'failed'), None
        return 'failed', None

    async def reply(self, chat, text, deadline=None, keyboard=None):
        data = {'chat_id': chat, 'text': text[:3800]}
        if keyboard: data['reply_markup'] = {'inline_keyboard': keyboard}
        return await self.telegram('sendMessage', data, deadline)

    @staticmethod
    def button(text, data):
        return {'text': text, 'callback_data': data}

    def menu(self):
        b = self.button
        return [[b('📊 Серверы','menu:status'), b('📚 Команды','menu:catalog')],
                [b('✅ Разрешить команды','mode:askallow')],
                [b('🔐 Штатный режим','mode:standard')],
                [b('🌙 Безопасный сон','mode:sleep')],
                [b('🔑 2FA / привязка','menu:2fa'),b('⚠️ Ошибки','menu:failed')]]

    async def mode_sync(self, server):
        async with self.mode_lock:
            value = self.desired_mode
            if value is None or server not in self.sockets: return False
            if self.mode_confirmed.get(server)==(self.sessions.get(server),value):return True
            session = self.sessions.get(server)
            result = await self.command(self.cfg['ADMIN_ID'], 'makasecurity-mode '+value, server=server)
            if result == OK and self.sessions.get(server) == session and self.desired_mode == value:
                self.mode_confirmed[server] = (session,value)
                return True
            self.mode_confirmed.pop(server,None)
            return False

    async def set_mode(self, chat, value):
        if chat != self.cfg['ADMIN_ID'] or value not in MODES: return
        async with self.mode_lock:
            with self.db:
                self.db.execute("INSERT INTO settings(key,value) VALUES('mode',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(value,))
                self.db.execute("UPDATE events SET state='expired',code=NULL,text='' WHERE code IS NOT NULL AND state IN ('queued','sending','delivered','uncertain')")
            self.desired_mode=value
            self.mode_confirmed.clear()
            async def apply(server):
                session=self.sessions.get(server)
                if session is None: return server,False
                result=await self.command(chat,'makasecurity-mode '+value,server=server)
                success=result==OK and self.sessions.get(server)==session
                if success:self.mode_confirmed[server]=(session,value)
                return server,success
            results=await asyncio.gather(*(apply(s) for s in self.cfg['SERVER_IDS']))
        await self.reply(chat, MODES[value]+'\n'+'\n'.join(s+': '+('подтверждено' if ok else 'НЕ подтверждено; проверь подключение') for s,ok in results),keyboard=self.menu())

    async def catalog(self, chat):
        rows=['/'+name+' — '+str(info.get('usage','')).replace('\n',' ') for name,info in CATALOG.items()]
        intro='Справочник всех '+str(len(rows))+' команд Java-плагина. /mc СЕРВЕР /команда — выполнить или запросить подтверждение от имени своего привязанного онлайн-администратора с включённой 2FA. Команды входа, привязки и подтверждения выполняются только в своих меню.\n'
        msg=intro
        for row in rows:
            if len(msg)+len(row)>3500:
                await self.reply(chat,msg);msg=''
            msg+=row+'\n'
        if msg:await self.reply(chat,msg)

    async def twofa_help(self, chat):
        await self.reply(chat,'2FA: /logibot в Minecraft, затем /link СЕРВЕР КОД в Telegram (разрешённым аккаунтам). После привязки /twofa on в игре. Вход подтверждается кнопкой в личном чате. Если это не ваш вход — отклоните.\nПривязка: '+('включена' if self.cfg['ENABLE_PLAYER_LINKING'] else 'отключена')+'; 2FA: '+('включена' if self.cfg['ENABLE_PLAYER_2FA'] else 'отключена'))

    async def status(self,chat):
        counts = dict(self.db.execute('SELECT state,count(*) FROM events GROUP BY state').fetchall())
        lines=[]
        for sid in self.cfg['SERVER_IDS']:
            connected=sid in self.sockets
            confirmed=self.mode_confirmed.get(sid)==(self.sessions.get(sid),self.desired_mode) and self.desired_mode is not None
            lines.append(f'{sid}: {"подключён" if connected else "не подключён"}; режим: '+(MODES[self.desired_mode] if confirmed else 'не подтверждён'))
        await self.reply(chat,'Minecraft:\n'+'\n'.join(lines)+f'\nОчередь: {counts.get("queued",0)}\nОшибки: {sum(counts.get(k,0) for k in ("failed","uncertain","rate_limited"))}',keyboard=self.menu())

    async def failed(self,chat):
        rows=self.db.execute("SELECT id,name,error FROM events WHERE state IN ('failed','uncertain','rate_limited') ORDER BY created DESC LIMIT 10").fetchall()
        await self.reply(chat,'Последние ошибки доставки:\n'+'\n'.join(f'{r["name"]}: {r["error"]} ({r["id"]})' for r in rows) if rows else 'Ошибок доставки нет.')


    def accept_event(self, server, m):
        eid, name = m.get('id'), m.get('name')
        if not isinstance(eid, str) or not ID.fullmatch(eid) or not isinstance(name, str) or len(name) > 80:
            return False
        eid = server + ':' + eid
        if self.db.execute('SELECT 1 FROM events WHERE id=?', (eid,)).fetchone():
            return True
        if self.db.execute("SELECT count(*) FROM events WHERE state IN ('queued','sending')").fetchone()[0] >= MAX_PENDING:
            return False  # no ACK: Java can retry while its own queue permits
        text = m.get('text') if isinstance(m.get('text'), str) else ''
        payload = m.get('payload') if isinstance(m.get('payload'), dict) else {}
        chat, code = self.cfg['ADMIN_ID'], None
        if name == 'login_request':
            try:
                chat=int(payload['chat_id']);c=payload['code']
                if not 0<chat<2**63 or not isinstance(c,str) or not CODE.fullmatch(c):return False
            except (KeyError,ValueError,TypeError):return False
            if not self.cfg['ENABLE_PLAYER_2FA'] or self.desired_mode=='sleep':return self.record_ignored(eid,name,chat,server)
            code=c
            text='Подтвердите вход 2FA: '+str(payload.get('player','?'))[:80]+'\nЕсли это не вы, отклоните запрос.'
        elif name == 'telegram_message':
            try:
                chat = int(payload['chat_id'])
                if not 0 < chat < 2**63:
                    return False
            except (KeyError, ValueError, TypeError):
                return False
            if re.search(r'/confirm\s+([0-9]{6})(?![0-9])',text):
                return self.record_ignored(eid,name,chat,server)
        elif name == 'confirm_request':
            if self.desired_mode=='sleep':return self.record_ignored(eid,name,chat,server)
            c = payload.get('code')
            if not isinstance(c, str) or not CODE.fullmatch(c):
                return False
            code = c
            # Preserve the command and requester even if the plugin text is truncated.
            text = ('Запрос подтверждения\nИгрок: ' + str(payload.get('player', '?'))[:80] + '\nКоманда: ' + str(payload.get('command', '?'))[:1000] + '\nПодтвердить: /approve ' + server + ' ' + c + '\nНе одобрять: /reject ' + server + ' ' + c)
        elif name == 'ban':
            # Never forward IP/HWID/UUID to Telegram.
            text = 'Блокировка: ' + str(payload.get('player_name', '?')) + '\nПричина: ' + str(payload.get('reason', 'не указана'))
        elif name == 'unban':
            text = 'Снятие блокировки (подробности в Minecraft).'
        if not text:
            text = 'Событие MakaCore: ' + name
        text = '[' + server + '] ' + text
        with self.db:
            self.db.execute('INSERT INTO events(id,name,chat,text,code,created,state,server,session,button) VALUES(?,?,?,?,?,?,?,?,?,?)', (eid,name,chat,text[:3500],code,time.time(),'queued',server,self.sessions[server],uuid.uuid4().hex if code else None))
        self.wake.set()
        return True

    def record_ignored(self, eid, name, chat, server):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO events(id,name,chat,text,created,state,server) VALUES(?,?,?,?,?,?,?)", (eid,name,chat,'',time.time(),'ignored',server))
        return True

    async def worker(self):
        while True:
            await self.wake.wait()
            self.wake.clear()
            try:
                await self.drain()
            except sqlite3.Error:
                log.error('SQLite unavailable; notification worker paused')
                while True:
                    await asyncio.sleep(30)
                    try:
                        with self.db:
                            self.db.execute("UPDATE events SET state='uncertain',error='disk error during send' WHERE state='sending'")
                        self.wake.set()
                        break
                    except sqlite3.Error:
                        pass

    async def drain(self):
        while (row := self.db.execute("SELECT * FROM events WHERE state='queued' ORDER BY CASE WHEN code IS NOT NULL THEN 0 ELSE 1 END,created LIMIT 1").fetchone()):
            ttl=60 if row['name']=='login_request' else 120
            if row['code'] and time.time() - row['created'] > ttl:
                with self.db:
                    self.db.execute("UPDATE events SET state='expired',text='',code=NULL WHERE id=?", (row['id'],))
                continue
            with self.db:
                self.db.execute("UPDATE events SET state='sending' WHERE id=?", (row['id'],))
            keyboard=None
            if row['code'] and row['button']:
                keyboard=[[self.button('✅ Подтвердить','yes:'+row['button']),self.button('❌ Отклонить','no:'+row['button'])]]
            state, result = await self.reply(row['chat'], row['text'], row['created']+ttl if row['code'] else None, keyboard)

            with self.db:
                self.db.execute("UPDATE events SET state=?,error=?,message_id=? WHERE id=? AND state='sending'", (state, '' if state=='delivered' else state, result.get('message_id') if isinstance(result,dict) else None,row['id']))

    async def maintenance(self):
        while True:
            await asyncio.sleep(300)
            try:
                with self.db:
                    now = time.time()
                    self.db.execute("UPDATE events SET code=NULL,text='' WHERE code IS NOT NULL AND created<? AND state NOT IN ('queued','sending')", (now-120,))
                    self.db.execute("DELETE FROM events WHERE id IN (SELECT id FROM events WHERE state NOT IN ('queued','sending') AND created<? LIMIT 1000)", (now-7*86400,))
                    self.db.execute("DELETE FROM events WHERE id IN (SELECT id FROM events WHERE state NOT IN ('queued','sending') ORDER BY created LIMIT max(0,(SELECT count(*) FROM events)-?))", (MAX_HISTORY,))
                    self.db.execute('DELETE FROM updates WHERE created<?', (now-2*86400,))
                    self.db.execute('DELETE FROM commands WHERE created<?', (now-7*86400,))
            except sqlite3.Error:
                log.error('SQLite maintenance failed; will retry at next interval')

    async def socket(self, ws):
        server = ws.query_params.get('server')
        if server not in self.locks or not same(ws.headers.get('authorization'), 'Bearer '+self.cfg['API_SECRET']):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            hello = await asyncio.wait_for(ws.receive_json(), 10)
            if not isinstance(hello,dict) or hello.get('type') != 'hello' or hello.get('protocol') != 2 or hello.get('role') != server or not same(hello.get('token'),self.cfg['API_SECRET']):
                await ws.close(code=1008)
                return
            async with self.locks[server]:
                old = self.sockets.get(server)
                self.sockets[server] = ws
                self.sessions[server] = uuid.uuid4().hex
                if old is not None:
                    with suppress(Exception):
                        await asyncio.wait_for(old.close(code=1000), 2)
                await asyncio.wait_for(ws.send_json({'type':'ready'}), 5)
                self.mode_confirmed.pop(server,None)
                if self.desired_mode is not None:
                    task=asyncio.create_task(self.mode_sync(server));self.sync_tasks.add(task);task.add_done_callback(self.sync_tasks.discard)
            while True:
                m = await asyncio.wait_for(ws.receive_json(), 150)
                if not isinstance(m,dict):
                    continue
                async with self.locks[server]:
                    if self.sockets.get(server) is not ws:
                        break
                    kind = m.get('type')
                    if kind == 'heartbeat':
                        await asyncio.wait_for(ws.send_json({'type':'heartbeat'}), 5)
                    elif kind == 'event' and self.accept_event(server, m):
                        await asyncio.wait_for(ws.send_json({'type':'event_ack','id':m['id']}), 5)
                    elif kind == 'result' and isinstance(m.get('id'), str):
                        entry = self.pending.get(m['id'])
                        if entry and entry[0] is ws and not entry[1].done():
                            entry[1].set_result(m.get('ok') is True)
        except sqlite3.Error:
            log.error('SQLite error; event not acknowledged')
        except (WebSocketDisconnect, asyncio.TimeoutError, ValueError, RuntimeError):
            pass
        finally:
            async with self.locks[server]:
                if self.sockets.get(server) is ws:
                    self.sockets.pop(server, None)
                    self.sessions.pop(server, None)
                    self.mode_confirmed.pop(server,None)
            with suppress(Exception):
                await ws.close()

    async def command(self, chat, command, event_id=None, server=None):
        # Restricted command channel: no arbitrary console dispatch.
        action=command.split()[0] if command.split() else ''
        control=bool(re.fullmatch(r'makasecurity-(?:mode|check) (?:standard|allow|sleep)',command))
        admin_action=bool(re.fullmatch(r'(?:approve|reject) [0-9]{6}',command))
        login_action=bool(re.fullmatch(r'(?:confirm2fa|deny2fa) [0-9]{6} [0-9]{1,19}',command))
        linking=bool(re.fullmatch(r'linkcode [0-9]{6} [0-9]{1,19}',command))
        player_request=command.split(' ',2)
        game=len(player_request)==3 and player_request[0]=='makasecurity-player' and player_request[1]==str(chat) and game_command(player_request[2])
        if not (control or admin_action or login_action or linking or game):return 'Команда запрещена.'
        if (control or admin_action or game) and chat!=self.cfg['ADMIN_ID']:return 'Команда запрещена.'
        if (admin_action or login_action) and not event_id:return 'Требуется актуальный запрос.'
        if login_action and (not self.cfg['ENABLE_PLAYER_2FA'] or command.split()[-1]!=str(chat)):return 'Подтверждение входа отключено или принадлежит другому чату.'
        if linking and (not self.cfg['ENABLE_PLAYER_LINKING'] or chat not in self.cfg['LINK_IDS'] or command.split()[-1]!=str(chat)):return 'Привязка запрещена.'
        if server not in self.locks:return 'Неизвестный сервер.'
        if game and server=='auth':return 'Игровые команды на сервере капчи запрещены.'
        if self.desired_mode=='sleep' and not control:return 'Безопасный сон: команда запрещена.'
        cid = uuid.uuid4().hex
        async with self.locks[server]:
            if self.desired_mode=='sleep' and not control:return 'Безопасный сон: команда запрещена.'
            ws = self.sockets.get(server)
            if ws is None:
                return 'Minecraft не подключён. Команда не отправлена.'
            if len(self.pending) >= 32:
                return 'Слишком много ожидающих команд.'
            with self.db:
                if event_id:
                    if self.db.execute('SELECT 1 FROM commands WHERE event_id=?', (event_id,)).fetchone():
                        return 'Запрос уже обработан или отправлен.'
                    name = 'confirm_request' if admin_action else 'login_request'
                    if not self.db.execute("SELECT 1 FROM events WHERE id=? AND server=? AND session=? AND chat=? AND name=? AND code=? AND state='delivered' AND created>?", (event_id,server,self.sessions[server],chat,name,command.split()[1],time.time()-(60 if login_action else 120))).fetchone():
                        return 'Запрос уже истёк, отклонён или относится к старому подключению.'
                self.db.execute('INSERT INTO commands VALUES(?,?,?,?,?)', (cid,chat,event_id,time.time(),'sent'))
            fut = asyncio.get_running_loop().create_future()
            self.pending[cid] = (ws, fut)
            try:
                await asyncio.wait_for(ws.send_json({'type':'command','id':cid,'command':command}), 5)
            except Exception:
                self.pending.pop(cid,None)
                with self.db:
                    self.db.execute("UPDATE commands SET state='uncertain' WHERE id=?", (cid,))
                return 'Результат неизвестен. Проверь Minecraft; автоматического повтора нет.'
        try:
            ok = await asyncio.wait_for(fut, 12)
            state = 'handled' if ok else 'rejected'
            return (OK if ok else 'Плагин отклонил команду.')
        except asyncio.TimeoutError:
            state = 'uncertain'
            return 'Подтверждение не получено. Проверь Minecraft; автоматического повтора нет.'
        finally:
            self.pending.pop(cid,None)
            with self.db:
                self.db.execute('UPDATE commands SET state=? WHERE id=?', (locals().get('state','uncertain'),cid))

    async def decide(self,chat,row,yes):
        is_admin=row['name']=='confirm_request'
        if is_admin and chat!=self.cfg['ADMIN_ID']:return
        if not is_admin and (row['name']!='login_request' or not self.cfg['ENABLE_PLAYER_2FA']):return
        command=('approve' if yes else 'reject') if is_admin else ('confirm2fa' if yes else 'deny2fa')
        command+=' '+row['code']+('' if is_admin else ' '+str(chat))
        result=await self.command(chat,command,row['id'],server=row['server'])
        if not yes:
            with self.db:self.db.execute('UPDATE events SET code=NULL WHERE id=?',(row['id'],))
        await self.reply(chat,result if yes or result!=OK else 'Запрос отклонён.')

    async def update(self, u):
        uid=u.get('update_id')
        if not isinstance(uid,int) or not 0<=uid<2**63:return
        cb=u.get('callback_query');m=u.get('message')
        if isinstance(cb,dict):
            m=cb.get('message');sender=cb.get('from',{});data=cb.get('data')
            if not isinstance(m,dict) or not isinstance(data,str) or len(data)>64:return
        elif isinstance(m,dict):sender=m.get('from',{});data=None
        else:return
        if not isinstance(sender,dict) or not isinstance(m.get('chat'),dict):return
        chat=m['chat'].get('id')
        if m['chat'].get('type')!='private' or chat!=sender.get('id') or not isinstance(chat,int) or not 0<chat<2**63:return
        if data is None and (not isinstance(m.get('date'),int) or abs(time.time()-m['date'])>180):return
        admin=chat==self.cfg['ADMIN_ID']
        if not admin and not (self.cfg['ENABLE_PLAYER_LINKING'] and chat in self.cfg['LINK_IDS']) and not (self.cfg['ENABLE_PLAYER_2FA'] and self.db.execute("SELECT 1 FROM events WHERE chat=? AND name='login_request' AND code IS NOT NULL AND created>? LIMIT 1",(chat,time.time()-60)).fetchone()):return
        with self.db:
            if not self.db.execute('INSERT OR IGNORE INTO updates VALUES(?,?)',(uid,time.time())).rowcount:return
        if data is not None:
            if not isinstance(cb.get('id'),str):return
            try:
                await self.http.post('https://api.telegram.org/bot'+self.cfg['BOT_TOKEN']+'/answerCallbackQuery',json={'callback_query_id':cb['id']},timeout=3)
            except httpx.HTTPError:pass
            if data.startswith(('yes:','no:')):
                row=self.db.execute("SELECT * FROM events WHERE button=? AND chat=? AND code IS NOT NULL AND state='delivered' AND created>?",(data.split(':',1)[1],chat,time.time()-120)).fetchone()
                if row is None:await self.reply(chat,'Запрос истёк или уже отклонён.');return
                await self.decide(chat,row,data.startswith('yes:'));return
            if not admin:return
            if data=='menu:status':self.allow_ticket=None;await self.status(chat)
            elif data=='menu:catalog':await self.catalog(chat)
            elif data=='menu:2fa':await self.twofa_help(chat)
            elif data=='menu:failed':await self.failed(chat)
            elif data=='mode:askallow':
                ticket=uuid.uuid4().hex;self.allow_ticket=(ticket,time.monotonic()+30)
                await self.reply(chat,'Разрешить команды администраторов без Telegram-подтверждения на всех серверах? Права Minecraft сохраняются.',keyboard=[[self.button('Да, разрешить','allow:'+ticket),self.button('Отмена','menu:status')]])
            elif data.startswith('allow:'):
                ticket=self.allow_ticket;self.allow_ticket=None
                if ticket and data[6:]==ticket[0] and time.monotonic()<ticket[1]:await self.set_mode(chat,'allow')
                else:await self.reply(chat,'Подтверждение устарело. Открой меню снова.')
            elif data in ('mode:standard','mode:sleep'):
                self.allow_ticket=None;await self.set_mode(chat,data[5:])
            return
        text=m.get('text','')
        if not isinstance(text,str) or not text.startswith('/'):return
        parts=text.split();cmd=parts[0].split('@')[0].lower()
        if cmd in ('/start','/help','/admin','/menu'):
            if admin:await self.reply(chat,'MakaCore MultiServer 1.2.0 — управление сетью.\n/mc СЕРВЕР /команда — команда от связанного онлайн-администратора.\n/commands — все команды.',keyboard=self.menu())
            else:await self.twofa_help(chat)
        elif admin and cmd=='/status':await self.status(chat)
        elif admin and cmd=='/failed':await self.failed(chat)
        elif admin and cmd=='/commands':await self.catalog(chat)
        elif cmd=='/2fa':await self.twofa_help(chat)
        elif admin and cmd=='/mode':await self.reply(chat,'Выбери режим кнопками.',keyboard=self.menu())
        elif admin and cmd=='/mc':
            args=text.split(maxsplit=2)
            if len(args)!=3 or args[1] not in self.locks or not game_command(args[2]):await self.reply(chat,'Использование: /mc survival /day. Список: /commands. Команды входа и привязки вводятся в игре.');return
            result=await self.command(chat,'makasecurity-player '+str(chat)+' '+args[2],server=args[1])
            if result==OK:result='Запрос передан плагину. В штатном режиме дождись кнопок подтверждения; в разрешающем проверь выполнение в Minecraft.'
            await self.reply(chat,result)
        elif cmd=='/link' and self.cfg['ENABLE_PLAYER_LINKING'] and chat in self.cfg['LINK_IDS'] and len(parts)==3 and parts[1] in self.locks and CODE.fullmatch(parts[2]):
            if time.monotonic()-self.last_link<15:await self.reply(chat,'Повтори не раньше чем через 15 секунд.');return
            self.last_link=time.monotonic()
            await self.reply(chat,await self.command(chat,f'linkcode {parts[2]} {chat}',server=parts[1]))
        elif cmd in ('/approve','/reject','/confirm','/deny') and len(parts) in (2,3) and CODE.fullmatch(parts[-1]):
            is_admin=cmd in ('/approve','/reject')
            if (is_admin and not admin) or (not is_admin and not self.cfg['ENABLE_PLAYER_2FA']):return
            name='confirm_request' if is_admin else 'login_request';code=parts[-1];target=parts[1] if len(parts)==3 else None
            rows=self.db.execute("SELECT * FROM events WHERE chat=? AND name=? AND code=? AND created>? AND state='delivered' AND (? IS NULL OR server=?) LIMIT 2",(chat,name,code,time.time()-(120 if is_admin else 60),target,target)).fetchall()
            if len(rows)!=1:await self.reply(chat,'Нет однозначного актуального запроса для этого чата.');return
            await self.decide(chat,rows[0],cmd in ('/approve','/confirm'))
        else:await self.reply(chat,'Команда недоступна. /help')


@asynccontextmanager
async def lifespan(app):
    cfg=settings()
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as http:
        bridge=Bridge(cfg,http)
        app.state.bridge=bridge
        state,_=await bridge.telegram('setWebhook',{'url':cfg['PUBLIC_URL']+'/telegram/webhook','secret_token':cfg['WEBHOOK_SECRET'],'allowed_updates':['message','callback_query'],'drop_pending_updates':False,'max_connections':4})
        if state!='delivered':
            bridge.db.close()
            raise RuntimeError('Telegram webhook registration failed: '+state)
        bridge.webhook_ready = True
        bridge.wake.set()
        tasks=[asyncio.create_task(bridge.worker()),asyncio.create_task(bridge.maintenance())]
        try:
            yield
        finally:
            tasks+=list(bridge.sync_tasks)
            for t in tasks:t.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
            bridge.db.close()


app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)

@app.get('/')
@app.get('/health')
async def health(request:Request):
    b=request.app.state.bridge
    return {'ok':True, 'webhook_registered':b.webhook_ready}

@app.websocket('/api/v2/ws')
async def websocket(ws:WebSocket):
    await ws.app.state.bridge.socket(ws)

@app.post('/telegram/webhook')
async def webhook(request:Request):
    b=request.app.state.bridge
    if not same(request.headers.get('X-Telegram-Bot-Api-Secret-Token'),b.cfg['WEBHOOK_SECRET']):
        raise HTTPException(403)
    body=bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body)>65536:raise HTTPException(413)
    try:u=json.loads(body)
    except ValueError:raise HTTPException(400)
    if not isinstance(u,dict):raise HTTPException(400)
    # Bound simultaneous webhook handlers; no unbounded task creation.
    try:
        await b.update(u)
    except sqlite3.Error:
        log.error('SQLite unavailable while processing Telegram update')
        raise HTTPException(503)
    return {'ok':True}

if __name__=='__main__':
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)
    uvicorn.run(app,host=os.getenv('HOST','0.0.0.0'),port=int(os.getenv('PORT','8000')),workers=1,access_log=False,ws_max_size=65536,ws_ping_interval=None,limit_concurrency=64)
