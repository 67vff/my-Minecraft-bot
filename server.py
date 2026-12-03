#!/usr/bin/env python3
"""MakaCraft Telegram bridge. One process; private bot chats only."""
import asyncio, contextlib, hashlib, hmac, json, os, re, secrets, sqlite3, time, uuid
from pathlib import Path
from urllib.parse import urlsplit
import logging
from aiohttp import web, ClientSession, ClientTimeout

NOW = lambda: int(time.time() * 1000)
NICK = re.compile(r'^[A-Za-z0-9_]{1,32}$')
CODE = re.compile(r'^[a-f0-9]{32}$')
SERVERS = ('kapcha', 'lobbi-12', 'makakawo777-world')
ALIASES = {'auth': 'kapcha', 'lobby': 'lobbi-12', 'survival': 'makakawo777-world'}
MODES = {'standard': 'Штатный режим', 'allow': 'Разрешить команды', 'sleep': 'Безопасный сон'}
CATALOG = {
    'captcha': {'description': 'Ввод кода капчи', 'usage': '/captcha <код>'},
    'xran': {'description': 'Личное хранилище', 'usage': '/xran'},
    'ec': {'description': 'Эндер-сундук (свой или чужой для админа)', 'usage': '/ec [ник]'},
    'craft': {'usage': '/craft'},
    'loom': {'usage': '/loom'},
    'carttable': {'usage': '/carttable'},
    'grindstone': {'usage': '/grindstone'},
    'exps': {'description': 'Конвертация опыта в монеты', 'usage': '/exps <15|30|50|100|all>'},
    'pl1': {'description': 'Печка Шахтёра 1', 'usage': '/pl1'},
    'pl2': {'usage': '/pl2'},
    'pl3': {'usage': '/pl3'},
    'rtp': {'description': 'Случайная телепортация', 'usage': '/rtp'},
    'rtpmenu': {'description': 'Выбор измерения для случайной телепортации',
                'usage': '/rtpmenu [world|world_nether|world_the_end]'},
    'sethome': {'usage': '/sethome [имя]'},
    'home': {'usage': '/home [имя]'},
    'delhome': {'usage': '/delhome <имя>'},
    'balanse': {'usage': '/balanse <ник>'},
    'ext': {'description': 'Потушить себя', 'usage': '/ext'},
    'near': {'description': 'Кто рядом (радиус 100)', 'usage': '/near'},
    'ptime': {'usage': '/ptime <day|night|reset|число>'},
    'pweather': {'usage': '/pweather <clear|rain|reset>'},
    'ignore': {'usage': '/ignore <ник>'},
    'seen': {'usage': '/seen <ник>'},
    'tpa': {'usage': '/tpa <ник>'},
    'tpahere': {'usage': '/tpahere <ник>'},
    'tpaccept': {'usage': '/tpaccept'},
    'tpdeny': {'usage': '/tpdeny'},
    'kit': {'description': 'Меню китов', 'usage': '/kit'},
    'grant': {'usage': '/grant <ник> <coins|nuggets|privilege|case|kit> <значение> [кол-во]',
              'permission': 'makacore.admin'},
    'linkcode': {'usage': '/linkcode <код>', 'permission': 'makacore.admin'},
    'deny2fa': {'usage': '/deny2fa <код>', 'permission': 'makacore.admin'},
    'confirm2fa': {'usage': '/confirm2fa <код>', 'permission': 'makacore.admin'},
    'twofa': {'usage': '/twofa <on|off>'},
    'shop': {'description': 'Магазин за самородки', 'usage': '/shop'},
    'ah': {'description': 'Аукцион',
           'usage': '/ah | /ah sell <цена> [coins|nuggets] | /ah my | /ah cancel <id> | /ah claim',
           'aliases': ['auction']},
    'makaver': {'description': 'Показать сборку плагина', 'usage': '/makaver'},
    'servers': {'description': 'Меню выбора сервера сети', 'usage': '/servers'},
    'hub': {'description': 'Переход в Лобби', 'usage': '/hub', 'aliases': ['lobby']},
    'survival': {'description': 'Переход на сервер Выживания', 'usage': '/survival'},
    'admin': {'description': 'Админ-панель', 'usage': '/admin'},
    'buildlobby': {'description': 'Построить лобби-спавн',
                   'usage': '/buildlobby',
                   'permission': 'makacore.admin'},
    'logibot': {'description': 'Код авторизации через Telegram', 'usage': '/logibot'},
    'makabackup': {'description': 'Мощный бэкап миров (дедупликация, проверка, восстановление)',
                   'usage': '/makabackup <create [full]|list|verify <id>|restore <id>|prune|status>',
                   'aliases': ['mbackup'],
                   'permission': 'makacore.admin'},
    'blocklog': {'description': 'Лог изменений блоков и откат гриферства',
                 'usage': '/blocklog <rollback <ник> [мин]|inspect <ник>|purge <дней>|stats>',
                 'permission': 'makacore.admin'},
    'makaledger': {'description': 'Криптографический журнал (проверка целостности)',
                   'usage': '/makaledger <verify|status|anchor|trust>',
                   'aliases': ['ledger'],
                   'permission': 'makacore.admin'},
    'kill': {'usage': '/kill <ник> | /kill mobs peaceful|hostile|all', 'permission': 'makacore.admin'},
    'makareload': {'description': 'Перечитать config.yml',
                   'usage': '/makareload',
                   'permission': 'makacore.admin'},
    'approve': {'usage': '/approve <код>', 'permission': 'makacore.admin'},
    'serwarp': {'usage': '/serwarp <имя>', 'permission': 'makacore.admin'},
    'invsee': {'usage': '/invsee <ник>', 'permission': 'makacore.admin'},
    'repair': {'usage': '/repair [all]', 'permission': 'makacore.admin'},
    'feed': {'usage': '/feed', 'permission': 'makacore.admin'},
    'heal': {'usage': '/heal', 'permission': 'makacore.admin'},
    'day': {'usage': '/day', 'permission': 'makacore.admin'},
    'night': {'usage': '/night', 'permission': 'makacore.admin'},
    'tpaall': {'usage': '/tpaall', 'permission': 'makacore.admin'},
    'gm': {'usage': '/gm <0|1|2|3>', 'permission': 'makacore.admin'},
    'setspawnl': {'usage': '/setspawnl', 'permission': 'makacore.admin'},
    'border': {'usage': '/border <мир> <радиус>', 'permission': 'makacore.admin'},
    'case': {'usage': '/case set <donate|coins|nuggets> | /case key <ник> <тип> <кол-во>',
             'permission': 'makacore.admin'},
    'ban': {'description': 'Забанить игрока (аккаунт) и уведомить Telegram-бота',
            'usage': '/ban <ник> [причина]',
            'permission': 'makacore.admin'},
    'banip': {'description': 'Забанить по IP и уведомить Telegram-бота',
              'usage': '/banip <ник|IP> [причина]',
              'permission': 'makacore.admin'},
    'banhwid': {'description': 'Забанить по HWID и уведомить Telegram-бота',
                'usage': '/banhwid <ник|HWID> [причина]',
                'permission': 'makacore.admin'},
    'unban': {'description': 'Снять бан по нику, UUID, IP или HWID',
              'usage': '/unban <ник|UUID|IP|HWID>',
              'permission': 'makacore.admin'},
    'hologram': {'description': 'Голограммы (текст + вращающийся предмет)',
                 'usage': '/hologram <create|add|set|remove|delete|list|tp|move|item|spawn|reload>',
                 'aliases': ['holo'],
                 'permission': 'makacore.admin'},
    'login': {'usage': '/login <пароль>'},
    'register': {'usage': '/register <пароль>'}
}
LOCAL_ONLY = {'captcha', 'login', 'register', 'linkcode', 'logibot', 'twofa', 'approve', 'confirm2fa', 'deny2fa'}


def game_command(text):
    return (isinstance(text, str) and text.startswith('/') and len(text) <= 900
            and not any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in text)
            and text[1:].split(' ', 1)[0].lower() in CATALOG.keys() - LOCAL_ONLY)


DDL = (
    "CREATE TABLE IF NOT EXISTS maka_tg_challenge (uuid VARCHAR(36) PRIMARY KEY, nonce VARCHAR(64) UNIQUE, expires BIGINT NOT NULL, status INT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS maka_tg_lock (uuid VARCHAR(36) PRIMARY KEY, locked INT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS maka_tg_reset (uuid VARCHAR(36) PRIMARY KEY, digest VARCHAR(64) NOT NULL, expires BIGINT NOT NULL)",
)


class DB:
    def __init__(self, cfg):
        self.cfg = cfg
        self.mysql = cfg['type'] == 'mysql'

    @contextlib.contextmanager
    def tx(self, write=False):
        if self.mysql:
            import pymysql
            con = pymysql.connect(
                host=self.cfg['host'], port=int(self.cfg.get('port', 3306)),
                user=self.cfg['user'], password=os.environ['MAKA_DB_PASSWORD'],
                database=self.cfg['name'], autocommit=False,
                connect_timeout=3, read_timeout=4, write_timeout=4,
                charset='utf8mb4')
        else:
            con = sqlite3.connect(self.cfg['file'], timeout=3)
            con.execute('BEGIN IMMEDIATE' if write else 'BEGIN')

        def q(sql, *args):
            cur = con.cursor()
            cur.execute(sql.replace('?', '%s') if self.mysql else sql, args)
            return cur

        try:
            yield q
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def init(self):
        with self.tx(True) as q:
            for s in DDL:
                q(s)
            # Проверяем, что таблицы плагина существуют — иначе даём понятную ошибку.
            for table in ('players', 'telegram_links', 'bans'):
                try:
                    q('SELECT 1 FROM ' + table + ' WHERE 1=0')
                except Exception as e:
                    raise RuntimeError(
                        f'Таблица {table} не найдена. Сначала запусти Java-плагин MakaCore.') from e

    def profile(self, uid):
        with self.tx() as q:
            return q(
                'SELECT p.uuid,p.name,p.balance,p.nuggets,p.coins,COALESCE(l.locked,0) '
                'FROM players p JOIN telegram_links t ON t.uuid=p.uuid '
                'LEFT JOIN maka_tg_lock l ON l.uuid=p.uuid WHERE t.chat_id=?',
                str(uid)).fetchall()

    def pending(self):
        with self.tx() as q:
            return q(
                'SELECT c.nonce,t.chat_id,p.name,c.expires FROM maka_tg_challenge c '
                'JOIN telegram_links t ON t.uuid=c.uuid JOIN players p ON p.uuid=c.uuid '
                'WHERE c.status=0 AND c.expires>?', NOW()).fetchall()

    def _lock_row(self, q, sql, *args):
        return q(sql + (' FOR UPDATE' if self.mysql else ''), *args)

    def link(self, uid, nonce):
        if not CODE.fullmatch(nonce):
            return False
        with self.tx(True) as q:
            row = self._lock_row(q,
                'SELECT uuid FROM maka_tg_challenge WHERE nonce=? AND status=0 AND expires>?',
                nonce, NOW()).fetchone()
            if not row:
                return False
            uuid_ = row[0]
            if q('SELECT uuid FROM maka_tg_lock WHERE uuid=? AND locked=1', uuid_).fetchone():
                return False
            # Блокируем существующие привязки, чтобы избежать гонки двух /link.
            if self._lock_row(q, 'SELECT uuid FROM telegram_links WHERE uuid=?', uuid_).fetchone():
                return False
            if self._lock_row(q, 'SELECT uuid FROM telegram_links WHERE chat_id=?', str(uid)).fetchone():
                return False
            if q('UPDATE maka_tg_challenge SET status=1 WHERE nonce=? AND status=0 AND expires>?',
                 nonce, NOW()).rowcount != 1:
                return False
            q('INSERT INTO telegram_links (uuid,chat_id,twofa,linked_at) VALUES (?,?,1,?)',
              uuid_, str(uid), NOW())
            return True

    def decide(self, uid, nonce, yes):
        with self.tx(True) as q:
            return q(
                'UPDATE maka_tg_challenge SET status=? '
                'WHERE nonce=? AND status=0 AND expires>? '
                'AND uuid IN (SELECT uuid FROM telegram_links WHERE chat_id=?) '
                'AND uuid NOT IN (SELECT uuid FROM maka_tg_lock WHERE locked=1)',
                1 if yes else 2, nonce, NOW(), str(uid)).rowcount == 1

    def lock(self, uid, locked):
        with self.tx(True) as q:
            rows = self._lock_row(q,
                'SELECT uuid FROM telegram_links WHERE chat_id=?', str(uid)).fetchall()
            if len(rows) != 1:
                return None
            uuid_ = rows[0][0]
            q('DELETE FROM maka_tg_lock WHERE uuid=?', uuid_)
            q('INSERT INTO maka_tg_lock VALUES (?,?)', uuid_, int(locked))
            if locked:
                q('UPDATE maka_tg_challenge SET status=2 WHERE uuid=? AND status IN (0,1)', uuid_)
                q('DELETE FROM maka_tg_reset WHERE uuid=?', uuid_)
            return uuid_

    def reset(self, uid):
        code = secrets.token_hex(16)
        with self.tx(True) as q:
            rows = self._lock_row(q,
                'SELECT t.uuid FROM telegram_links t '
                'LEFT JOIN maka_tg_lock l ON l.uuid=t.uuid '
                'WHERE t.chat_id=? AND COALESCE(l.locked,0)=0', str(uid)).fetchall()
            if len(rows) != 1:
                return None
            q('DELETE FROM maka_tg_reset WHERE uuid=?', rows[0][0])
            q('INSERT INTO maka_tg_reset VALUES (?,?,?)',
              rows[0][0], hashlib.sha256(code.encode()).hexdigest(), NOW() + 300000)
        return code

    def bans(self):
        with self.tx() as q:
            return q('SELECT player_name,reason FROM bans WHERE active=1 '
                     'ORDER BY created_at DESC LIMIT 20').fetchall()


class BaseBot:
    def __init__(self, cfg, token, bridge):
        self.cfg = cfg
        self.token = token
        self.bridge = bridge
        self.admins = {int(x) for x in cfg['admins']}
        self.db = DB(cfg['database'])
        self.db.init()
        self.s = sqlite3.connect(cfg['bot_state'])
        self.s.executescript(
            'CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, nick TEXT, body TEXT, closed INTEGER DEFAULT 0);'
            'CREATE TABLE IF NOT EXISTS messages(ticket INTEGER, actor INTEGER, body TEXT, ts INTEGER);'
            'CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, server TEXT, nick TEXT, ts INTEGER);')
        self.s.execute("DELETE FROM events WHERE ts<?", (NOW() - 7 * 86400000,))
        self.s.commit()
        self.sent = {}
        self.last = {}
        self.last_alert = {}
        self.clients = {}
        self.confirm = {}
        self.wait_ticket = set()
        self.link_attempts = {}
        self.admin_requests = {}
        self.command_pending = {}
        self.event_seen = {}
        self.control_lock = asyncio.Lock()
        self.started = time.monotonic()
        self.http = None
        self.jobs = set()

    # --- инфраструктура ---
    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.jobs.add(task)

        def done(t):
            self.jobs.discard(t)
            if not t.cancelled() and t.exception():
                print('Background operation:', type(t.exception()).__name__)
        task.add_done_callback(done)
        return task

    async def api(self, method, **payload):
        if self.http is None:
            raise RuntimeError('HTTP-сессия не инициализирована')
        async with self.http.post('https://api.telegram.org/bot' + self.token + '/' + method,
                                  json=payload) as r:
            x = await r.json()
            if not isinstance(x, dict) or x.get('ok') is not True:
                raise RuntimeError('Telegram API ' + str(x.get('error_code') if isinstance(x, dict) else r.status))
            return x['result']

    async def send(self, uid, text, buttons=None):
        data = {'chat_id': uid, 'text': text[:4000]}
        if buttons:
            data['reply_markup'] = {'inline_keyboard': [
                [{'text': t, 'callback_data': v} for t, v in row] for row in buttons]}
        return await self.api('sendMessage', **data)

    async def admins_send(self, text, buttons=None):
        await asyncio.gather(*(self._safe_send(uid, text, buttons) for uid in self.admins))

    async def _safe_send(self, uid, text, buttons=None):
        try:
            return await self.send(uid, text, buttons)
        except Exception as e:
            print('Notification failed:', type(e).__name__)
            return None

    # --- меню ---
    async def menu(self, uid):
        rows = await asyncio.to_thread(self.db.profile, uid)
        if len(rows) > 1:
            return await self.send(uid,
                'Найдено несколько старых привязок. Обратись в поддержку для переноса.',
                [[('💬 Поддержка', 'mytickets')]])
        if rows:
            _, nick, bal, nug, coin, locked = rows[0]
            text = (f'◆ MAKA CRAFT ◆\nНик: {nick}\nБаланс: {bal:g}\n'
                    f'Самородки: {nug}\nМонеты: {coin}\nАккаунт: '
                    + ('🔒 заблокирован' if locked else '🟢 активен'))
            buttons = [[('🔄 Обновить', 'menu')],
                       [('🔐 Заблокировать', 'lock'), ('🔓 Разблокировать', 'unlock')],
                       [('🔑 Сменить пароль', 'reset')],
                       [('💬 Поддержка', 'mytickets')]]
        else:
            text = ('◆ MAKA CRAFT ◆\nДля регистрации пройди капчу и введи игровой пароль '
                    'на сервере. Затем пришли сюда /link КОД с экрана. Пароль не отправляй.')
            buttons = [[('💬 Поддержка', 'mytickets')]]
        if uid in self.admins:
            buttons.append([('🛠 Админ-панель', 'admin')])
        await self.send(uid, text, buttons)

    async def servers(self, uid):
        rows = []
        lines = ['📡 Игровые серверы (WebSocket)']
        for s in SERVERS:
            connected = s in self.clients and time.monotonic() - self.last.get(s, 0) < 60
            lines.append(f'{s}: ' + ('🟢 мост онлайн' if connected else '🔴 мост недоступен'))
            rows.append([(f'▶ {s}', f'power:start:{s}'),
                         ('↻', f'power:restart:{s}'),
                         ('■', f'power:stop:{s}')])
        rows.append([('◀ Назад', 'admin')])
        await self.send(uid, '\n'.join(lines), rows)

    def allowed_units(self):
        units = self.cfg.get('systemd_units', {})
        if (set(units) != set(SERVERS)
                or any(not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', u) or u.startswith('-')
                       for u in units.values())
                or len(set(units.values())) != 3):
            raise ValueError('Укажи три разные systemd-службы в конфиге')
        return units

    async def power(self, uid, action, target):
        if uid not in self.admins or action not in ('start', 'stop', 'restart') \
                or target not in (*SERVERS, 'all'):
            return
        if self.control_lock.locked():
            await self.send(uid, 'Другая операция уже выполняется.')
            return
        async with self.control_lock:
            units = self.allowed_units()
            path = Path(self.cfg['maintenance_dir'])
            path.mkdir(parents=True, exist_ok=True)
            targets = list(SERVERS) if target == 'all' else [target]
            results = []
            if target == 'all' and action != 'start':
                (path / 'all.off').touch()
            if target == 'all' and action == 'start':
                (path / 'all.off').touch()
            for s in targets:
                mark = path / (s + '.off')
                mark.touch()
                try:
                    p = await asyncio.create_subprocess_exec(
                        '/usr/bin/systemctl', action, units[s],
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                    try:
                        rc = await asyncio.wait_for(p.wait(), 90)
                    except asyncio.TimeoutError:
                        p.kill()
                        await p.wait()
                        rc = -1
                    if rc == 0 and action != 'stop':
                        check = await asyncio.create_subprocess_exec(
                            '/usr/bin/systemctl', 'is-active', '--quiet', units[s])
                        rc = await check.wait()
                    if rc == 0 and action != 'stop':
                        mark.unlink(missing_ok=True)
                    results.append(f'{s}: ' + ('успешно' if rc == 0 else f'ошибка ({rc}), вход закрыт'))
                except OSError:
                    results.append(f'{s}: ошибка запуска, вход закрыт')
            if target == 'all':
                (path / 'all.off').unlink(missing_ok=True)
            await self.send(uid, 'Результат ' + action + ':\n' + '\n'.join(results))

    async def safe_power(self, uid, action, target):
        try:
            await self.power(uid, action, target)
        except Exception as e:
            await self.send(uid, 'Операция не завершена: ' + type(e).__name__
                            + '. Проверь состояние служб вручную.')

    # --- callback (базовый) ---
    async def callback(self, uid, data):
        if data.startswith('cancel:'):
            tok = data[7:]
            row = self.confirm.get(tok)
            if row and row[0] == uid:
                self.confirm.pop(tok, None)
            return await self.menu(uid)
        if data.startswith(('cmdyes:', 'cmdno:')):
            if uid not in self.admins:
                return
            decision, tok = data.split(':', 1)
            row = self.admin_requests.pop(tok, None)
            if not row or row[3] <= NOW() or self.clients.get(row[0]) is not row[4]:
                return await self.send(uid, 'Запрос истёк или сервер переподключился.')
            sid, epoch, code, expires, ws = row
            rid = str(uuid.uuid4())
            # 5-элементный формат: (uid, sid, expires, ws, fut)
            self.command_pending[rid] = (uid, sid, time.monotonic() + 120, ws, None)
            await ws.send_json({'type': 'command', 'id': rid,
                                'command': epoch + '|' + ('approve' if decision == 'cmdyes' else 'reject') + ' ' + code})
            return await self.send(uid, 'Решение отправлено серверу.')
        if data == 'menu':
            return await self.menu(uid)
        if data.startswith(('yes:', 'no:')):
            yes, nonce = data.split(':', 1)
            ok = CODE.fullmatch(nonce) and await asyncio.to_thread(self.db.decide, uid, nonce, yes == 'yes')
            return await self.send(uid,
                ('✅ Вход разрешён' if yes == 'yes' else '⛔ Вход отклонён') if ok
                else 'Запрос истёк, уже обработан или принадлежит другому аккаунту.')
        if data == 'ticket':
            self.wait_ticket.add(uid)
            return await self.send(uid,
                'Опиши проблему одним сообщением. Не присылай пароли, токены или другие секреты. /cancel — отмена.')
        if data in ('lock', 'unlock', 'reset'):
            if len(await asyncio.to_thread(self.db.profile, uid)) != 1:
                return await self.send(uid, 'Нужна ровно одна привязка. Обратись в поддержку.')
            tok = secrets.token_hex(8)
            self.confirm[tok] = (uid, time.monotonic() + 60, data, None)
            return await self.send(uid,
                'Подтвердить: ' + {'lock': 'блокировка аккаунта',
                                   'unlock': 'разблокировка аккаунта',
                                   'reset': 'сброс пароля'}[data] + '?',
                [[('Подтвердить', 'ok:' + tok), ('Отмена', 'cancel:' + tok)]])
        if data.startswith('ok:'):
            return await self._confirm_ok(uid, data[3:])
        if uid not in self.admins:
            return
        if data == 'admin':
            return await self.admin(uid)
        if data == 'servers':
            return await self.servers(uid)
        if data == 'bans':
            bans = await asyncio.to_thread(self.db.bans)
            return await self.send(uid, '🚫 Активные баны:\n'
                + ('\n'.join(f'{n}: {r}' for n, r in bans) or 'Нет'))
        if data == 'danger':
            rows = self.s.execute(
                'SELECT nick,COUNT(*) FROM events WHERE ts>? GROUP BY nick '
                'HAVING COUNT(*)>=2 ORDER BY COUNT(*) DESC LIMIT 20',
                (NOW() - 86400000,)).fetchall()
            return await self.send(uid,
                '⚠ Повторные пакетные кики за 24 часа (не доказательство атаки):\n'
                + ('\n'.join(f'{n}: {c}' for n, c in rows) or 'Нет'))
        if data == 'tickets':
            rows = self.s.execute(
                'SELECT id,nick,body FROM tickets WHERE closed=0 ORDER BY id DESC LIMIT 15').fetchall()
            return await self.send(uid, '📨 Открытые тикеты:\n'
                + ('\n'.join(f'#{i} {n}: {b[:160]}' for i, n, b in rows) or 'Нет')
                + '\n/reply ID ответ · /close ID')
        if data.startswith('power:'):
            _, act, target = data.split(':')
            if act not in ('start', 'stop', 'restart') or target not in (*SERVERS, 'all'):
                return
            try:
                self.allowed_units()
            except ValueError as e:
                return await self.send(uid, str(e))
            tok = secrets.token_hex(8)
            self.confirm[tok] = (uid, time.monotonic() + 60, act, target)
            return await self.send(uid, f'Подтвердить {act}: {target}? Velocity останется онлайн.',
                [[('⚠ Подтвердить', 'ok:' + tok), ('Отмена', 'cancel:' + tok)]])

    async def _confirm_ok(self, uid, tok):
        row = self.confirm.get(tok)
        if not row or row[0] != uid or row[1] < time.monotonic():
            return await self.send(uid, 'Подтверждение истекло.')
        # Не удаляем здесь: подкласс может обработать 'mode' до вызова super().
        _, _, act, target = row
        if act in ('lock', 'unlock'):
            self.confirm.pop(tok, None)
            await asyncio.to_thread(self.db.lock, uid, act == 'lock')
            return await self.menu(uid)
        if act == 'reset':
            self.confirm.pop(tok, None)
            code = await asyncio.to_thread(self.db.reset, uid)
            return await self.send(uid,
                ('На сервере после капчи введи /login ' + code + ' НОВЫЙ_ПАРОЛЬ\n'
                 'Код действует 5 минут, один раз. Пароль в Telegram не отправляй.') if code
                else 'Сначала разблокируй аккаунт.')
        if act in ('start', 'stop', 'restart') and uid in self.admins:
            self.confirm.pop(tok, None)
            self.spawn(self.safe_power(uid, act, target))
            return await self.send(uid, 'Операция запрошена. Результат придёт отдельным сообщением.')
        return await self.send(uid, 'Неизвестное подтверждение.')

    # --- сообщения (базовый) ---
    async def message(self, uid, text):
        text = text.strip()
        if text.startswith('/link '):
            now = time.monotonic()
            attempts = [t for t in self.link_attempts.get(uid, []) if now - t < 60]
            self.link_attempts[uid] = attempts[:5] + [now] if len(attempts) < 5 else attempts[:5]
            if len(attempts) >= 5:
                return await self.send(uid, 'Слишком много попыток. Попробуй позже.')
            ok = await asyncio.to_thread(self.db.link, uid, text.split(maxsplit=1)[1])
            await self.send(uid, '✅ Аккаунт привязан, вход подтверждён.' if ok
                            else 'Код истёк, неверен или аккаунт уже привязан.')
            return await self.menu(uid)
        if text == '/cancel':
            self.wait_ticket.discard(uid)
            return await self.send(uid, 'Отменено.')
        if uid in self.admins and text.startswith(('/reply ', '/close ')):
            parts = text.split(maxsplit=2)
            if len(parts) < 2 or not parts[1].isdigit():
                return await self.send(uid, 'Укажи номер тикета.')
            i = int(parts[1])
            row = self.s.execute('SELECT uid FROM tickets WHERE id=? AND closed=0', (i,)).fetchone()
            if not row:
                return await self.send(uid, 'Открытый тикет не найден.')
            if parts[0] == '/close':
                self.s.execute('UPDATE tickets SET closed=1 WHERE id=?', (i,))
                self.s.commit()
                return await self.send(row[0], f'Тикет #{i} закрыт поддержкой.')
            if len(parts) < 3:
                return await self.send(uid, 'Укажи ответ.')
            await self.send(row[0], f'Поддержка · тикет #{i}:\n{parts[2]}')
            self.s.execute('INSERT INTO messages VALUES (?,?,?,?)', (i, uid, parts[2], NOW()))
            self.s.commit()
            return await self.send(uid, 'Ответ доставлен.')
        if text in ('/start', '/menu'):
            self.wait_ticket.discard(uid)
            return await self.menu(uid)
        if uid in self.wait_ticket:
            self.wait_ticket.discard(uid)
            rows = await asyncio.to_thread(self.db.profile, uid)
            nick = rows[0][1] if rows else 'без привязки'
            recent = self.s.execute('SELECT COUNT(*) FROM tickets WHERE uid=? AND closed=0',
                                    (uid,)).fetchone()[0]
            if recent >= 3:
                return await self.send(uid, 'У тебя уже три открытых обращения.')
            c = self.s.execute('INSERT INTO tickets(uid,nick,body) VALUES (?,?,?)',
                               (uid, nick, text[:2500]))
            i = c.lastrowid
            self.s.commit()
            await self.send(uid, f'✅ Тикет #{i} создан.')
            return await self.admins_send(
                f'📨 Тикет #{i} · {nick}\n{text[:2500]}\n/reply {i} ответ')
        await self.menu(uid)

    async def monitor(self):
        while True:
            try:
                now = NOW()
                self.admin_requests = {k: v for k, v in self.admin_requests.items() if v[3] > now}
                self.event_seen = {k: v for k, v in self.event_seen.items() if v > now}
                self.sent = {k: v for k, v in self.sent.items() if v > now}
                self.confirm = {k: v for k, v in self.confirm.items()
                                if v[1] > time.monotonic()}
                for nonce, uid, nick, expires in await asyncio.to_thread(self.db.pending):
                    if nonce in self.sent or expires <= NOW() or len(self.jobs) >= 100:
                        continue
                    self.sent[nonce] = expires
                    self.spawn(self.notify_2fa(nonce, uid, nick, expires))
                t = time.monotonic()
                for s in SERVERS:
                    if s in self.last and t - self.last[s] > 65 \
                            and t - self.last_alert.get('offline:' + s, float('-inf')) > 300:
                        path = Path(self.cfg['maintenance_dir'])
                        if not (path / (s + '.off')).exists() and not (path / 'all.off').exists():
                            self.last_alert['offline:' + s] = t
                            self.spawn(self.admins_send(
                                f'⚠ {s}: потеря связи с мостом. Проверь нагрузку и хостинг. '
                                'Если нужно — останови сервер.',
                                [[('Проверить / выключить', 'power:stop:' + s), ('Серверы', 'servers')]]))
            except Exception as e:
                print('Monitor:', type(e).__name__)
            await asyncio.sleep(.8)


class Bot(BaseBot):
    """Merged bot. Only authenticated Minecraft bridges may create game events."""

    def __init__(self, cfg, token, bridge):
        Path(cfg['bot_state']).parent.mkdir(parents=True, exist_ok=True)
        super().__init__(cfg, token, bridge)
        self.epochs = {}
        self.mode_status = {}
        self.update_lock = asyncio.Lock()
        self.user_locks = [asyncio.Lock() for _ in range(256)]
        self.command_lock = asyncio.Lock()
        self.delivery_wake = asyncio.Event()
        self.polling = cfg.get('telegram_mode', 'polling') == 'polling'
        self.webhook_ready = False
        self.s.executescript(
            'CREATE TABLE IF NOT EXISTS notices(server TEXT,eid TEXT,uid INTEGER,body TEXT,ts INTEGER,state TEXT,error TEXT DEFAULT \'\',PRIMARY KEY(server,eid,uid));'
            'CREATE TABLE IF NOT EXISTS seen_updates(id INTEGER PRIMARY KEY,ts INTEGER);'
            'CREATE TABLE IF NOT EXISTS audit(id TEXT PRIMARY KEY,uid INTEGER,server TEXT,kind TEXT,ts INTEGER,state TEXT);'
            "UPDATE notices SET state='uncertain',error='restart during send' WHERE state='sending';"
            "UPDATE audit SET state='uncertain' WHERE state='sent';")
        self.s.commit()
        self.delivery_wake.set()
        self.ticket_reply = {}

    async def admin(self, uid):
        if uid not in self.admins:
            return
        await self.send(uid, '🛡 MAKA CRAFT • Управление сетью', [
            [('🚫 Забаненные', 'bans'), ('⚠ Пакетные нарушения', 'danger')],
            [('📨 Тикеты', 'tickets'), ('📡 Серверы', 'servers')],
            [('↻ Перезапустить все', 'power:restart:all'), ('■ Выключить все', 'power:stop:all')],
            [('▶ Запустить все', 'power:start:all')],
            [('📚 Команды', 'catalog'), ('🔐 Режимы', 'modes')],
            [('⚠ Журнал ошибок', 'failed'), ('◀ Меню', 'menu')]])

    async def catalog(self, uid):
        if uid not in self.admins:
            return
        msg = ('📚 Справочник Minecraft\n'
               '/mc СЕРВЕР /команда — от привязанного онлайн-администратора. '
               'Команды авторизации только в игре.\n')
        for name, info in CATALOG.items():
            line = info.get('usage', '/' + name) + ' — ' + info.get('description', '') + '\n'
            if len(msg) + len(line) > 3500:
                await self.send(uid, msg)
                msg = ''
            msg += line
        if msg:
            await self.send(uid, msg)

    async def modes(self, uid):
        if uid not in self.admins:
            return
        await self.send(uid,
            '🔐 Режимы игровых серверов\n'
            + '\n'.join(s + ': ' + self.mode_status.get(s, 'не подтверждён') for s in SERVERS[1:])
            + '\nКапча и обязательная Telegram 2FA не отключаются. '
              'Режим «сон» запрещает игровые команды.', [
                [('🔐 Штатный', 'mode:standard')],
                [('✅ Разрешить команды', 'mode:allow')],
                [('🌙 Безопасный сон', 'mode:sleep')],
                [('◀ Назад', 'admin')]])

    async def failed(self, uid):
        if uid not in self.admins:
            return
        rows = self.s.execute(
            "SELECT server,state,error FROM notices WHERE state IN ('failed','uncertain') "
            "ORDER BY ts DESC LIMIT 10").fetchall()
        commands = self.s.execute(
            "SELECT server,kind,state FROM audit WHERE state IN ('rejected','uncertain') "
            "ORDER BY ts DESC LIMIT 10").fetchall()
        await self.send(uid, '⚠ Журнал ошибок\n'
            + ('\n'.join(f'{a}: {b} ({c})' for a, b, c in rows + commands) or 'Ошибок нет.'))

    async def remote(self, uid, sid, cmd, kind):
        if uid not in self.admins or sid not in SERVERS[1:]:
            return False
        if kind == 'mode':
            if not re.fullmatch(r'makasecurity-mode (standard|allow|sleep)', cmd):
                return False
        elif kind == 'game':
            pre = 'makasecurity-player ' + str(uid) + ' '
            if not cmd.startswith(pre) or not game_command(cmd[len(pre):]):
                return False
        else:
            return False
        ws = self.clients.get(sid)
        ep = self.epochs.get(sid)
        if not ws or ep is None:
            await self.send(uid,
                f'{sid}: нет актуального номера сессии. '
                'Подключи совместимый JAR или дождись нового запроса подтверждения.')
            return False
        async with self.command_lock:
            if self.clients.get(sid) is not ws or self.epochs.get(sid) != ep \
                    or len(self.command_pending) >= 32:
                return False
            rid = uuid.uuid4().hex
            fut = asyncio.get_running_loop().create_future()
            self.command_pending[rid] = (uid, sid, time.monotonic() + 15, ws, fut)
            self.s.execute('INSERT INTO audit VALUES(?,?,?,?,?,?)',
                           (rid, uid, sid, kind, NOW(), 'sent'))
            self.s.commit()
            try:
                await asyncio.wait_for(
                    ws.send_json({'type': 'command', 'id': rid, 'command': ep + '|' + cmd}), 5)
            except Exception:
                self.command_pending.pop(rid, None)
                self.s.execute("UPDATE audit SET state='uncertain' WHERE id=?", (rid,))
                self.s.commit()
                return False
        state = 'uncertain'
        try:
            ok = await asyncio.wait_for(fut, 12)
            state = 'handled' if ok else 'rejected'
            return ok
        except asyncio.TimeoutError:
            return False
        finally:
            self.command_pending.pop(rid, None)
            self.s.execute('UPDATE audit SET state=? WHERE id=?', (state, rid))
            self.s.commit()

    async def set_mode(self, uid, mode):
        if uid not in self.admins or mode not in MODES:
            return
        self.admin_requests = {k: v for k, v in self.admin_requests.items()
                               if v[0] not in SERVERS[1:]}
        results = await asyncio.gather(
            *(self.remote(uid, s, 'makasecurity-mode ' + mode, 'mode') for s in SERVERS[1:]),
            return_exceptions=True)
        for s, result in zip(SERVERS[1:], results):
            self.mode_status[s] = MODES[mode] if result is True else 'не подтверждён'
        await self.modes(uid)

    async def decide_admin(self, uid, tok, yes):
        if uid not in self.admins:
            return
        row = self.admin_requests.pop(tok, None)
        if not row or row[3] <= NOW() or self.clients.get(row[0]) is not row[4]:
            return await self.send(uid, 'Запрос истёк или сервер переподключился.')
        sid, epoch, code, expires, ws = row
        rid = uuid.uuid4().hex
        self.command_pending[rid] = (uid, sid, time.monotonic() + 15, ws, None)
        self.s.execute('INSERT INTO audit VALUES(?,?,?,?,?,?)',
                       (rid, uid, sid, 'approval', NOW(), 'sent'))
        self.s.commit()
        try:
            await asyncio.wait_for(
                ws.send_json({'type': 'command', 'id': rid,
                              'command': epoch + '|' + ('approve' if yes else 'reject') + ' ' + code}), 5)
        except Exception:
            self.command_pending.pop(rid, None)
            self.s.execute("UPDATE audit SET state='uncertain' WHERE id=?", (rid,))
            self.s.commit()
            return await self.send(uid, 'Результат неизвестен. Проверь Minecraft.')
        await self.send(uid, 'Решение отправлено серверу.')

    async def my_tickets(self, uid):
        rows = self.s.execute(
            'SELECT id,nick,closed FROM tickets WHERE uid=? ORDER BY id DESC LIMIT 10',
            (uid,)).fetchall()
        buttons = [[(f'#{i} · ' + ('закрыт' if closed else 'открыт'), f'ticketview:{i}')]
                   for i, nick, closed in rows]
        buttons += [[('➕ Новое обращение', 'ticket')], [('◀ Меню', 'menu')]]
        await self.send(uid, '💬 Поддержка · Мои обращения', buttons)

    async def show_ticket(self, uid, i):
        row = self.s.execute('SELECT uid,nick,body,closed FROM tickets WHERE id=?', (i,)).fetchone()
        if not row or (uid != row[0] and uid not in self.admins):
            return await self.send(uid, 'Обращение не найдено.')
        msgs = self.s.execute(
            'SELECT actor,body FROM messages WHERE ticket=? ORDER BY rowid DESC LIMIT 8',
            (i,)).fetchall()
        text = (f'Тикет #{i} · {row[1]} · ' + ('закрыт' if row[3] else 'открыт') + '\n'
                + row[2][:1000] + '\n'
                + '\n'.join(('Игрок: ' if a == row[0] else 'Поддержка: ') + b[:300]
                            for a, b in reversed(msgs)))
        buttons = [] if row[3] else [[('💬 Ответить', f'ticketreply:{i}')]]
        if uid in self.admins and not row[3]:
            buttons.append([('✅ Закрыть', f'ticketclose:{i}')])
        buttons.append([('◀ Назад', 'tickets' if uid in self.admins else 'mytickets')])
        await self.send(uid, text, buttons)

    async def callback(self, uid, data):
        if not isinstance(data, str) or len(data) > 64:
            return
        if data == 'catalog':
            return await self.catalog(uid)
        if data == 'modes':
            return await self.modes(uid)
        if data == 'failed':
            return await self.failed(uid)
        if data == 'mytickets':
            return await self.my_tickets(uid)
        if data.startswith('mode:'):
            if uid not in self.admins:
                return
            mode = data[5:]
            if mode not in MODES:
                return
            tok = secrets.token_hex(8)
            self.confirm[tok] = (uid, time.monotonic() + 30, 'mode', mode)
            return await self.send(uid, 'Подтвердить: ' + MODES[mode]
                + '? Применяется только к лобби и выживанию.',
                [[('Подтвердить', 'ok:' + tok), ('Отмена', 'cancel:' + tok)]])
        if data.startswith('ok:'):
            tok = data[3:]
            row = self.confirm.get(tok)
            if row and row[2] == 'mode':
                if row[0] != uid or uid not in self.admins or row[1] < time.monotonic():
                    return await self.send(uid, 'Подтверждение истекло.')
                self.confirm.pop(tok, None)
                return await self.set_mode(uid, row[3])
            # Остальные ok: обрабатывает базовый класс.
            return await super().callback(uid, data)
        if data.startswith(('cmdyes:', 'cmdno:')):
            return await self.decide_admin(uid, data.split(':', 1)[1], data.startswith('cmdyes:'))
        if data == 'tickets' and uid in self.admins:
            rows = self.s.execute(
                'SELECT id,nick FROM tickets WHERE closed=0 ORDER BY id DESC LIMIT 20').fetchall()
            return await self.send(uid, '📨 Открытые тикеты: ' + str(len(rows)),
                [[(f'#{i} · {n}', f'ticketview:{i}')] for i, n in rows] + [[('◀ Назад', 'admin')]])
        if data.startswith(('ticketview:', 'ticketreply:', 'ticketclose:')):
            act, raw = data.split(':', 1)
            if not raw.isdigit() or len(raw) > 18:
                return
            i = int(raw)
            row = self.s.execute('SELECT uid,closed FROM tickets WHERE id=?', (i,)).fetchone()
            if not row or (row[0] != uid and uid not in self.admins):
                return await self.send(uid, 'Обращение не найдено.')
            if act == 'ticketview':
                return await self.show_ticket(uid, i)
            if row[1]:
                return await self.send(uid, 'Тикет закрыт.')
            if act == 'ticketclose':
                if uid not in self.admins:
                    return
                self.s.execute('UPDATE tickets SET closed=1 WHERE id=?', (i,))
                self.s.commit()
                await self._safe_send(row[0], f'Тикет #{i} закрыт поддержкой.')
                return await self.send(uid, 'Тикет закрыт.')
            self.wait_ticket.discard(uid)
            self.ticket_reply[uid] = i
            return await self.send(uid,
                f'Напиши ответ в тикет #{i}. Не присылай секреты. /cancel — отмена.')
        if data == 'ticket':
            self.ticket_reply.pop(uid, None)
        return await super().callback(uid, data)

    async def message(self, uid, text):
        text = text.strip()
        if not text:
            return
        parts = text.split(maxsplit=2)
        cmd = parts[0].split('@')[0].lower()
        if cmd in ('/start', '/menu', '/help', '/cancel'):
            self.ticket_reply.pop(uid, None)
        if cmd in ('/start', '/menu', '/help'):
            self.wait_ticket.discard(uid)
            return await self.menu(uid)
        if cmd == '/2fa':
            return await self.send(uid,
                'Капча → пароль → подтверждение в Telegram за 30 секунд. '
                'Для первой привязки /link КОД (32 символа с экрана Minecraft). '
                'Пароль сюда не отправляй.')
        if cmd == '/tickets':
            return await (self.callback(uid, 'tickets') if uid in self.admins else self.my_tickets(uid))
        if cmd == '/admin':
            return await self.admin(uid)
        if cmd == '/commands':
            return await self.catalog(uid)
        if cmd == '/status' and uid in self.admins:
            return await self.servers(uid)
        if cmd == '/failed':
            return await self.failed(uid)
        if cmd == '/mode':
            return await self.modes(uid)
        if cmd == '/mc':
            if uid not in self.admins:
                return
            if len(parts) != 3 or not game_command(parts[2]):
                return await self.send(uid,
                    'Использование: /mc survival /day · /commands. '
                    'Команды входа только в игре.')
            sid = ALIASES.get(parts[1], parts[1])
            ok = await self.remote(uid, sid,
                                   'makasecurity-player ' + str(uid) + ' ' + parts[2], 'game')
            return await self.send(uid,
                'Запрос обработан плагином. Если нужен допуск — дождись подтверждения; '
                'проверь результат в Minecraft.' if ok
                else 'Не подтверждено сервером. Не повторяй вслепую.')
        if cmd in ('/approve', '/reject'):
            if uid not in self.admins:
                return
            words = text.split()
            code = words[-1]
            target = ALIASES.get(words[1], words[1]) if len(words) == 3 else None
            matches = [k for k, v in self.admin_requests.items()
                       if v[2] == code and v[3] > NOW()
                       and (target is None or v[0] == target)] \
                if len(words) in (2, 3) and re.fullmatch(r'\d{6}', code) else []
            if len(matches) != 1:
                return await self.send(uid, 'Нет однозначного актуального запроса.')
            return await self.decide_admin(uid, matches[0], cmd == '/approve')
        if cmd in ('/confirm', '/deny'):
            return await self.send(uid,
                'Для входа используй кнопки актуального запроса Telegram 2FA.')
        if uid in self.ticket_reply and not text.startswith('/'):
            i = self.ticket_reply.pop(uid)
            row = self.s.execute('SELECT uid,closed FROM tickets WHERE id=?', (i,)).fetchone()
            if not row or row[1] or (row[0] != uid and uid not in self.admins):
                return await self.send(uid, 'Тикет недоступен.')
            self.s.execute('INSERT INTO messages VALUES (?,?,?,?)', (i, uid, text[:2500], NOW()))
            self.s.commit()
            if uid == row[0]:
                await self.admins_send(f'📨 Ответ игрока · #{i}\n{text[:2500]}',
                    [[('Открыть', f'ticketview:{i}')]])
            else:
                await self._safe_send(row[0], f'Поддержка · #{i}\n{text[:2500]}',
                    [[('Открыть', f'ticketview:{i}')]])
            return await self.send(uid, 'Ответ сохранён.')
        if text.startswith('/') and cmd not in ('/link', '/cancel', '/reply', '/close'):
            return await self.send(uid, 'Команда недоступна. /menu')
        if cmd in ('/reply', '/close') and uid not in self.admins:
            return
        if cmd == '/link' and len(text.split()) != 2:
            return await self.send(uid,
                'Используй /link КОД с экрана Minecraft. Старый 6-значный код не подходит.')
        if '@' in parts[0]:
            text = cmd + text[len(parts[0]):]
        return await super().message(uid, text)

    # --- доставка событий ---
    def queue_notice(self, sid, eid, uid, text):
        if self.s.execute("SELECT COUNT(*) FROM notices WHERE state='queued'").fetchone()[0] >= 2000:
            return False
        self.s.execute('INSERT OR IGNORE INTO notices(server,eid,uid,body,ts,state) '
                       'VALUES(?,?,?,?,?,?)', (sid, eid, uid, text[:3500], NOW(), 'queued'))
        self.s.commit()
        self.delivery_wake.set()
        return True

    async def notify_2fa(self, nonce, uid, nick, expires):
        if expires <= NOW():
            return
        try:
            await asyncio.wait_for(self.send(int(uid),
                f'🔐 Вход в {nick}\nПодтверди, только если входишь сам. '
                f'Осталось {max(1, (expires - NOW()) // 1000)} сек.',
                [[('✅ Это я', 'yes:' + nonce), ('⛔ Не я', 'no:' + nonce)]]),
                max(0.1, min(8, (expires - NOW()) / 1000)))
        except Exception as e:
            print('2FA delivery:', type(e).__name__)

    async def deliveries(self):
        while True:
            await self.delivery_wake.wait()
            self.delivery_wake.clear()
            while True:
                row = self.s.execute(
                    "SELECT server,eid,uid,body FROM notices WHERE state='queued' "
                    "ORDER BY ts LIMIT 1").fetchone()
                if not row:
                    break
                sid, eid, uid, body = row
                self.s.execute("UPDATE notices SET state='sending' "
                               "WHERE server=? AND eid=? AND uid=?", row[:3])
                self.s.commit()
                state = 'delivered'
                err = ''
                try:
                    await self.send(uid, body)
                except Exception as e:
                    state = 'uncertain'
                    err = type(e).__name__
                self.s.execute('UPDATE notices SET state=?,error=? '
                               'WHERE server=? AND eid=? AND uid=?',
                               (state, err, sid, eid, uid))
                self.s.commit()
                await asyncio.sleep(.2)

    async def update(self, u):
        if not isinstance(u, dict) or type(u.get('update_id')) is not int:
            return
        cb = u.get('callback_query')
        m = cb.get('message') if isinstance(cb, dict) else u.get('message')
        sender = (cb.get('from') if isinstance(cb, dict)
                  else m.get('from') if isinstance(m, dict) else None)
        if not isinstance(m, dict) or not isinstance(sender, dict) \
                or not isinstance(m.get('chat'), dict):
            return
        uid = sender.get('id')
        chat = m['chat']
        if type(uid) is not int or uid <= 0 or uid != chat.get('id') \
                or chat.get('type') != 'private':
            return
        if not isinstance(cb, dict) and (type(m.get('date')) is not int
                                          or abs(time.time() - m['date']) > 180):
            return
        if isinstance(cb, dict) and isinstance(cb.get('id'), str):
            self.spawn(self.ack_callback(cb['id']))
        if not self.s.execute('INSERT OR IGNORE INTO seen_updates VALUES(?,?)',
                              (u['update_id'], NOW())).rowcount:
            return
        self.s.commit()
        lock = self.user_locks[uid % len(self.user_locks)]
        async with lock:
            if isinstance(cb, dict):
                await self.callback(uid, cb.get('data'))
            elif isinstance(m.get('text'), str):
                await self.message(uid, m['text'])

    async def ack_callback(self, cbid):
        try:
            await self.api('answerCallbackQuery', callback_query_id=cbid)
        except Exception:
            pass

    async def updates(self):
        offset = 0
        while True:
            try:
                batch = await self.api('getUpdates', offset=offset, timeout=10, limit=30,
                                       allowed_updates=['message', 'callback_query'])
                if batch:
                    for u in batch:
                        self.spawn(self.update(u))
                    offset = batch[-1]['update_id'] + 1
                    while len(self.jobs) > 100:
                        await asyncio.sleep(.2)
            except Exception as e:
                print('Telegram polling:', type(e).__name__)
                await asyncio.sleep(2)

    async def housekeeping(self):
        while True:
            await asyncio.sleep(2)
            now = NOW()
            t = time.monotonic()
            for rid, row in list(self.command_pending.items()):
                # row[4] может быть None (approval без future).
                if row[2] <= t and row[4] is None:
                    self.command_pending.pop(rid, None)
                    self.s.execute("UPDATE audit SET state='uncertain' WHERE id=?", (rid,))
                    self.s.commit()
                    self.spawn(self._safe_send(row[0], 'Ответ сервера не получен. Проверь Minecraft.'))
            self.link_attempts = {k: [a for a in v if t - a < 60]
                                  for k, v in self.link_attempts.items()
                                  if any(t - a < 60 for a in v)}
            self.s.execute('DELETE FROM seen_updates WHERE ts<?', (now - 2 * 86400000,))
            self.s.execute("DELETE FROM notices WHERE ts<? AND state!='queued'",
                           (now - 7 * 86400000,))
            self.s.execute('DELETE FROM events WHERE ts<?', (now - 7 * 86400000,))
            self.s.execute('DELETE FROM audit WHERE ts<?', (now - 7 * 86400000,))
            self.s.commit()

    async def ws(self, request):
        sid = ALIASES.get(request.query.get('server', ''), request.query.get('server', ''))
        header = request.headers.get('Authorization', '')
        if sid not in SERVERS or not hmac.compare_digest(header, 'Bearer ' + self.bridge):
            raise web.HTTPUnauthorized()
        ws = web.WebSocketResponse(max_msg_size=65536, heartbeat=25)
        await ws.prepare(request)
        try:
            hello = await asyncio.wait_for(ws.receive_json(), 5)
            if not isinstance(hello, dict) or hello.get('type') != 'hello' \
                    or hello.get('protocol') != 2 \
                    or not isinstance(hello.get('token'), str) \
                    or not hmac.compare_digest(hello['token'], self.bridge):
                await ws.close(code=1008)
                return ws
            role = ALIASES.get(hello.get('role'), hello.get('role'))
            if role != sid:
                await ws.close(code=1008)
                return ws
            old = self.clients.get(sid)
            if old and old is not ws:
                await old.close()
            self.clients[sid] = ws
            self.last[sid] = time.monotonic()
            self.epochs.pop(sid, None)
            self.mode_status.pop(sid, None)
            epoch = str(hello.get('epoch', ''))
            if re.fullmatch(r'[0-9]{1,19}', epoch):
                self.epochs[sid] = epoch
            mode = hello.get('mode')
            if mode in MODES:
                self.mode_status[sid] = MODES[mode] + ' (сообщён сервером)'
            await ws.send_json({'type': 'ready'})
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    continue
                if self.clients.get(sid) is not ws:
                    break
                try:
                    x = json.loads(msg.data)
                except (ValueError, TypeError):
                    continue
                if not isinstance(x, dict):
                    continue
                self.last[sid] = time.monotonic()
                typ = x.get('type')
                if typ == 'heartbeat':
                    await ws.send_json({'type': 'heartbeat'})
                    continue
                if typ == 'result':
                    rid = x.get('id')
                    row = self.command_pending.get(rid) if isinstance(rid, str) else None
                    if row and row[1] == sid and row[3] is ws:
                        ok = x.get('ok') is True
                        if row[4] is not None:
                            if not row[4].done():
                                row[4].set_result(ok)
                        else:
                            self.command_pending.pop(rid, None)
                            self.s.execute('UPDATE audit SET state=? WHERE id=?',
                                           ('handled' if ok else 'rejected', rid))
                            self.s.commit()
                            self.spawn(self._safe_send(
                                row[0],
                                'Команда: ' + ('✅ выполнена' if ok else '⛔ отклонена сервером')))
                    continue
                if typ != 'event':
                    continue
                eid = x.get('id')
                name = x.get('name')
                payload = x.get('payload') or {}
                if not isinstance(eid, str) \
                        or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', eid) \
                        or not isinstance(name, str) or not isinstance(payload, dict):
                    continue
                key = sid + ':' + eid
                ack = True
                if name == 'packet_kick' and isinstance(payload.get('nick'), str) \
                        and NICK.fullmatch(payload['nick']):
                    nick = payload['nick']
                    cur = self.s.execute('INSERT OR IGNORE INTO events VALUES (?,?,?,?)',
                                         (key, sid, nick, NOW()))
                    self.s.commit()
                    count = self.s.execute(
                        'SELECT COUNT(*) FROM events WHERE server=? AND ts>?',
                        (sid, NOW() - 60000)).fetchone()[0]
                    if cur.rowcount and count >= 5 \
                            and time.monotonic() - self.last_alert.get('packet:' + sid, float('-inf')) > 60:
                        self.last_alert['packet:' + sid] = time.monotonic()
                        self.spawn(self.admins_send(
                            f'⚠ {sid}: {count} пакетных киков за минуту. '
                            'Возможная перегрузка; не доказательство DDoS.',
                            [[('Предложить остановку', 'power:stop:' + sid),
                              ('Серверы', 'servers')]]))
                elif name == 'confirm_request' and key not in self.event_seen:
                    code = str(payload.get('code', ''))
                    ep = str(payload.get('epoch', ''))
                    expires = str(payload.get('expires', ''))
                    if re.fullmatch(r'[0-9]{6}', code) \
                            and re.fullmatch(r'[0-9]{1,19}', ep) \
                            and expires.isdigit() and NOW() < int(expires) <= NOW() + 120000:
                        self.epochs[sid] = ep
                        tok = secrets.token_hex(8)
                        self.admin_requests[tok] = (sid, ep, code, int(expires), ws)
                        self.event_seen[key] = NOW() + 120000
                        command = str(payload.get('command', ''))[:500]
                        if re.match(r'^/?(?:login|register|captcha|linkcode|logibot|'
                                    r'confirm2fa|deny2fa)(?:\s|$)', command, re.I):
                            command = '[команда авторизации скрыта]'
                        await self.admins_send(
                            f'🛡 {sid} · запрос админ-команды\n'
                            f'{str(payload.get("player", ""))[:32]}: {command}',
                            [[('✅ Разрешить', 'cmdyes:' + tok),
                              ('⛔ Отклонить', 'cmdno:' + tok)]])
                elif name == 'alert' and key not in self.event_seen:
                    self.event_seen[key] = NOW() + 120000
                    k = 'alert:' + sid
                    if time.monotonic() - self.last_alert.get(k, float('-inf')) > 60:
                        self.last_alert[k] = time.monotonic()
                        self.spawn(self.admins_send(
                            f'⚠ {sid}: {str(x.get("text", ""))[:1000]}',
                            [[('Состояние серверов', 'servers'),
                              ('Выключить?', 'power:stop:' + sid)]]))
                elif name in ('ban', 'unban', 'telegram_message'):
                    if name == 'ban':
                        body = ('🚫 Блокировка: ' + str(payload.get('player_name', '?'))[:32]
                                + '\nПричина: ' + str(payload.get('reason', 'не указана'))[:500])
                        targets = self.admins
                    elif name == 'unban':
                        body = '🔓 Снятие блокировки. Подробности в Minecraft.'
                        targets = self.admins
                    else:
                        try:
                            target = int(payload['chat_id'])
                        except (KeyError, ValueError, TypeError):
                            target = 0
                        body = str(x.get('text', ''))[:3500]
                        targets = ([target]
                                   if 0 < target < 2 ** 63
                                   and not re.search(r'/(?:confirm|link|login|register)\s+',
                                                     body, re.I)
                                   else [])
                    for uid in targets:
                        ack = self.queue_notice(sid, eid, uid, '[' + sid + '] ' + body) and ack
                elif name not in ('login_request', 'packet_kick', 'confirm_request', 'alert'):
                    for uid in self.admins:
                        ack = self.queue_notice(
                            sid, eid, uid,
                            '[' + sid + '] Событие MakaCore: '
                            + re.sub(r'[^A-Za-z0-9_-]', '?', name)[:80]) and ack
                if ack:
                    await ws.send_json({'type': 'event_ack', 'id': eid})
        except Exception as e:
            print('Bridge:', type(e).__name__)
        finally:
            if self.clients.get(sid) is ws:
                self.clients.pop(sid, None)
                self.epochs.pop(sid, None)
                self.mode_status.pop(sid, None)
        return ws

    async def webhook(self, request):
        if self.polling or not self.webhook_ready:
            raise web.HTTPServiceUnavailable()
        if not hmac.compare_digest(
                request.headers.get('X-Telegram-Bot-Api-Secret-Token', ''),
                os.environ['WEBHOOK_SECRET']):
            raise web.HTTPForbidden()
        try:
            u = await request.json()
        except (ValueError, TypeError):
            raise web.HTTPBadRequest()
        # Не блокируем HTTP-ответ: Telegram ждёт 200 быстро.
        self.spawn(self.update(u))
        return web.json_response({'ok': True})

    async def health(self, request):
        return web.json_response({'ok': True, 'webhook_registered': self.webhook_ready})

    async def run(self):
        async with ClientSession(timeout=ClientTimeout(total=20)) as http:
            self.http = http
            app = web.Application(client_max_size=65536)
            app.router.add_get('/api/v2/ws', self.ws)
            app.router.add_get('/', self.health)
            app.router.add_get('/health', self.health)
            app.router.add_post('/telegram/webhook', self.webhook)
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, self.cfg.get('bind', '127.0.0.1'),
                               int(self.cfg.get('port', 8080)))
            await site.start()
            try:
                if self.polling:
                    await self.api('deleteWebhook', drop_pending_updates=False)
                else:
                    public = os.environ['PUBLIC_URL'].rstrip('/')
                    secret = os.environ['WEBHOOK_SECRET']
                    u = urlsplit(public)
                    if (u.scheme != 'https' or not u.hostname or u.path or u.query
                            or u.fragment or u.username
                            or not re.fullmatch(r'[A-Za-z0-9_-]{32,256}', secret)
                            or hmac.compare_digest(secret, self.bridge)):
                        raise ValueError('Webhook requires HTTPS origin and separate secret')
                    self.webhook_ready = True
                    await self.api('setWebhook', url=public + '/telegram/webhook',
                                   secret_token=secret,
                                   allowed_updates=['message', 'callback_query'],
                                   drop_pending_updates=False, max_connections=4)
                jobs = [self.monitor(), self.deliveries(), self.housekeeping()]
                if self.polling:
                    jobs.append(self.updates())
                await asyncio.gather(*jobs)
            finally:
                for t in list(self.jobs):
                    t.cancel()
                await runner.cleanup()
                self.s.close()


def main():
    cfg = json.loads(Path(os.environ.get('MAKA_BOT_CONFIG', 'config.json')).read_text())
    token = os.environ.get('MAKA_BOT_TOKEN') or os.environ.get('BOT_TOKEN', '')
    bridge = os.environ.get('MAKA_BRIDGE_TOKEN') or os.environ.get('API_SECRET', '')
    if not cfg.get('admins') and os.environ.get('ADMIN_ID'):
        cfg['admins'] = [int(os.environ['ADMIN_ID'])]
    if (not token or len(bridge) < 32
            or bridge.startswith(('CHANGE_ME', 'REPLACE_WITH'))
            or not cfg.get('admins')
            or any(type(i) is not int or i <= 0 or i == 123456789 for i in cfg['admins'])):
        raise SystemExit('Укажи реальный Telegram ID, токен бота и отдельный секрет моста ≥32 символов.')
    if cfg.get('telegram_mode', 'polling') not in ('polling', 'webhook'):
        raise SystemExit('telegram_mode: polling или webhook')
    if cfg['database']['type'] not in ('mysql', 'sqlite'):
        raise SystemExit('database.type: mysql или sqlite')
    if os.environ.get('PORT'):
        cfg['port'] = int(os.environ['PORT'])
    if os.environ.get('HOST'):
        cfg['bind'] = os.environ['HOST']
    asyncio.run(Bot(cfg, token, bridge).run())


if __name__ == '__main__':
    main()
