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

    async def reply(self, chat, text, deadline=None):
        return await self.telegram('sendMessage', {'chat_id': chat, 'text': text[:3800]}, deadline)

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
        if name == 'telegram_message':
            try:
                chat = int(payload['chat_id'])
                if not 0 < chat < 2**63:
                    return False
            except (KeyError, ValueError, TypeError):
                return False
            match = re.search(r'/confirm\s+([0-9]{6})(?![0-9])', text)
            if match:
                if not self.cfg['ENABLE_PLAYER_2FA']:
                    # Do not transmit a login code when player 2FA is disabled.
                    return self.record_ignored(eid, name, chat, server)
                code = match.group(1)
                text = re.sub(r'/confirm\s+([0-9]{6})(?![0-9])', r'/confirm ' + server + r' \1', text)
        elif name == 'confirm_request':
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
            self.db.execute('INSERT INTO events(id,name,chat,text,code,created,state,server,session) VALUES(?,?,?,?,?,?,?,?,?)', (eid,name,chat,text[:3500],code,time.time(),'queued',server,self.sessions[server]))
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
            if row['code'] and time.time() - row['created'] > 120:
                with self.db:
                    self.db.execute("UPDATE events SET state='expired',text='',code=NULL WHERE id=?", (row['id'],))
                continue
            with self.db:
                self.db.execute("UPDATE events SET state='sending' WHERE id=?", (row['id'],))
            state, result = await self.reply(row['chat'], row['text'], row['created']+120 if row['code'] else None)
            with self.db:
                self.db.execute('UPDATE events SET state=?,error=?,message_id=? WHERE id=?', (state, '' if state=='delivered' else state, result.get('message_id') if isinstance(result,dict) else None,row['id']))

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
            with suppress(Exception):
                await ws.close()

    async def command(self, chat, command, event_id=None, server=None):
        # Do not retry commands on ambiguous loss or reconnect. Java's result cache is volatile.
        if not re.fullmatch(r'(?:approve|confirm2fa) [0-9]{6}|linkcode [0-9]{6} [0-9]{1,20}', command):
            return 'Команда запрещена.'
        if command.startswith(('approve ', 'confirm2fa ')) and not event_id:
            return 'Требуется актуальный запрос.'
        if command.startswith('approve ') and chat != self.cfg['ADMIN_ID']:
            return 'Команда запрещена.'
        if command.startswith('linkcode ') and (not self.cfg['ENABLE_PLAYER_LINKING'] or chat not in self.cfg['LINK_IDS'] or command.split()[-1] != str(chat)):
            return 'Привязка запрещена.'
        if command.startswith('confirm2fa ') and not self.cfg['ENABLE_PLAYER_2FA']:
            return 'Подтверждение входа отключено.'
        if server not in self.locks:
            return 'Неизвестный сервер.'
        cid = uuid.uuid4().hex
        async with self.locks[server]:
            ws = self.sockets.get(server)
            if ws is None:
                return 'Minecraft не подключён. Команда не отправлена.'
            if len(self.pending) >= 32:
                return 'Слишком много ожидающих команд.'
            with self.db:
                if event_id:
                    if self.db.execute('SELECT 1 FROM commands WHERE event_id=?', (event_id,)).fetchone():
                        return 'Запрос уже обработан или отправлен.'
                    name = 'confirm_request' if command.startswith('approve ') else 'telegram_message'
                    if not self.db.execute("SELECT 1 FROM events WHERE id=? AND server=? AND session=? AND chat=? AND name=? AND code=? AND state='delivered' AND created>?", (event_id,server,self.sessions[server],chat,name,command.split()[-1],time.time()-120)).fetchone():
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
            return ('Команда обработана плагином. Фактический результат проверь в Minecraft.' if ok else 'Плагин отклонил команду.')
        except asyncio.TimeoutError:
            state = 'uncertain'
            return 'Подтверждение не получено. Проверь Minecraft; автоматического повтора нет.'
        finally:
            self.pending.pop(cid,None)
            with self.db:
                self.db.execute('UPDATE commands SET state=? WHERE id=?', (locals().get('state','uncertain'),cid))

    async def update(self, u):
        m = u.get('message')
        if not isinstance(m,dict) or not isinstance(u.get('update_id'),int) or not 0 <= u['update_id'] < 2**63:
            return
        chat = m.get('chat',{}).get('id')
        if m.get('chat',{}).get('type') != 'private' or chat != m.get('from',{}).get('id') or not isinstance(chat,int) or not 0 < chat < 2**63:
            return
        if not isinstance(m.get('date'),int) or abs(time.time()-m['date'])>180:
            return
        text = m.get('text','')
        if not isinstance(text,str) or not text.startswith('/'):
            return
        parts = text.split()
        cmd = parts[0].split('@')[0].lower()
        admin = chat == self.cfg['ADMIN_ID']
        if chat != self.cfg['ADMIN_ID'] and not (self.cfg['ENABLE_PLAYER_LINKING'] and chat in self.cfg['LINK_IDS']) and not (self.cfg['ENABLE_PLAYER_2FA'] and self.db.execute("SELECT 1 FROM events WHERE chat=? AND name='telegram_message' AND code IS NOT NULL AND created>? LIMIT 1", (chat,time.time()-120)).fetchone()):
            return  # unauthorized updates never reach SQLite writes or Telegram
        with self.db:
            if not self.db.execute('INSERT OR IGNORE INTO updates VALUES(?,?)',(u['update_id'],time.time())).rowcount:
                return
        if cmd in ('/start','/help','/admin'):
            msg = 'MakaCore'
            if self.cfg['ENABLE_PLAYER_LINKING'] and chat in self.cfg['LINK_IDS']:
                msg += '\n/link СЕРВЕР КОД — привязка'
            if self.cfg['ENABLE_PLAYER_2FA']:
                msg += '\n/confirm СЕРВЕР КОД — подтвердить вход\nЕсли вход не ваш — не подтверждайте.'
            if admin:
                msg += '\n/status — подключение\n/approve СЕРВЕР КОД — одобрить запрос\n/reject СЕРВЕР КОД — не одобрять\n/failed — ошибки уведомлений'
            await self.reply(chat,msg)
        elif admin and cmd == '/status':
            counts = dict(self.db.execute('SELECT state,count(*) FROM events GROUP BY state').fetchall())
            lines = [f'{sid}: {"подключён" if sid in self.sockets else "не подключён"}' for sid in self.cfg['SERVER_IDS']]
            await self.reply(chat, 'Minecraft:\n'+'\n'.join(lines)+f'\nОчередь: {counts.get("queued",0)}\nОшибки: {sum(counts.get(k,0) for k in ("failed","uncertain","rate_limited"))}')
        elif admin and cmd == '/failed':
            rows=self.db.execute("SELECT id,name,error FROM events WHERE state IN ('failed','uncertain','rate_limited') ORDER BY created DESC LIMIT 10").fetchall()
            await self.reply(chat,'Последние ошибки доставки:\n'+'\n'.join(f'{r["name"]}: {r["error"]} ({r["id"]})' for r in rows) if rows else 'Ошибок доставки нет.')
        elif cmd == '/link' and self.cfg['ENABLE_PLAYER_LINKING'] and chat in self.cfg['LINK_IDS'] and len(parts)==3 and parts[1] in self.locks and CODE.fullmatch(parts[2]):
            if time.monotonic()-self.last_link < 15:
                await self.reply(chat,'Повтори не раньше чем через 15 секунд.')
                return
            self.last_link=time.monotonic()
            await self.reply(chat,await self.command(chat,f'linkcode {parts[2]} {chat}',server=parts[1]))
        elif cmd in ('/approve','/reject','/confirm') and len(parts) in (2,3) and CODE.fullmatch(parts[-1]):
            is_admin_action=cmd in ('/approve','/reject')
            if (is_admin_action and not admin) or (not is_admin_action and not self.cfg['ENABLE_PLAYER_2FA']):
                return
            name='confirm_request' if is_admin_action else 'telegram_message'
            code = parts[-1]
            target = parts[1] if len(parts)==3 else None
            if target is not None and target not in self.locks:
                await self.reply(chat,'Неизвестный сервер.')
                return
            rows=self.db.execute("SELECT id,server FROM events WHERE chat=? AND name=? AND code=? AND created>? AND state='delivered' AND (? IS NULL OR server=?) LIMIT 2",(chat,name,code,time.time()-120,target,target)).fetchall()
            if len(rows)!=1:
                await self.reply(chat,'Нет однозначного актуального запроса для этого чата.')
                return
            eid=rows[0]['id']
            if cmd=='/reject':
                with self.db:
                    if self.db.execute('SELECT 1 FROM commands WHERE event_id=?',(eid,)).fetchone():
                        message='Запрос уже отправлен на исполнение. Отменить его через бота нельзя.'
                    else:
                        self.db.execute('UPDATE events SET code=NULL WHERE id=?',(eid,))
                        message='Не одобрено. Запрос истечёт в Minecraft.'
                await self.reply(chat,message)
                return
            command={'/approve':'approve','/confirm':'confirm2fa'}[cmd]
            await self.reply(chat,await self.command(chat,command+' '+code,eid,server=rows[0]['server']))
        else:
            await self.reply(chat,'Команда недоступна. /help')


@asynccontextmanager
async def lifespan(app):
    cfg=settings()
    async with httpx.AsyncClient(timeout=12, follow_redirects=False) as http:
        bridge=Bridge(cfg,http)
        app.state.bridge=bridge
        state,_=await bridge.telegram('setWebhook',{'url':cfg['PUBLIC_URL']+'/telegram/webhook','secret_token':cfg['WEBHOOK_SECRET'],'allowed_updates':['message'],'drop_pending_updates':False,'max_connections':4})
        if state!='delivered':
            bridge.db.close()
            raise RuntimeError('Telegram webhook registration failed: '+state)
        bridge.webhook_ready = True
        bridge.wake.set()
        tasks=[asyncio.create_task(bridge.worker()),asyncio.create_task(bridge.maintenance())]
        try:
            yield
        finally:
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
