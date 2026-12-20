#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Сервер синхронизации «Склад» для локальной сети (Wi-Fi).

Что делает:
  - раздаёт само приложение (index.html, sw.js, иконки) по адресу http://IP:8090
  - принимает/отдаёт файлы базы из папки SkladSync (рядом со скриптом):
      GET  /api/list                    — список *.json файлов
      GET  /api/file?name=xxx.json      — содержимое файла
      PUT  /api/file?name=xxx.json      — сохранить файл (только валидный JSON)

Запуск (Windows): дважды кликнуть start_sync.bat
Запуск (другое): python3 sklad_sync.py
Остановка: Ctrl+C

Требуется только Python 3 (без дополнительных библиотек).
"""
import os
import json
import socket
import hmac
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

PORT = 8090
ROOT = os.path.dirname(os.path.abspath(__file__))
FOLDER = os.path.join(ROOT, 'SkladSync')
MAX_PUT = 64 * 1024 * 1024
# Раздаём только файлы самого приложения (а не всё содержимое папки: там лежат пароль и база).
STATIC = {'index.html', 'sw.js', 'manifest.webmanifest', 'icon-192.png', 'icon-512.png'}


def load_key():
    """Пароль берётся из файла sync_key.txt (создаётся случайный при первом запуске). Свой пароль: впишите его в этот файл."""
    p = os.path.join(ROOT, 'sync_key.txt')
    if os.path.isfile(p):
        k = open(p, encoding='utf-8').read().strip()
        if k:
            return k
    k = secrets.token_urlsafe(6)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(k + '\n')
    return k


KEY = load_key()

os.makedirs(FOLDER, exist_ok=True)

MIME = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.png': 'image/png',
    '.webmanifest': 'application/manifest+json; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.ico': 'image/x-icon',
    '.svg': 'image/svg+xml',
}


def safe_join(base, rel):
    """Защита от выхода за пределы папки."""
    p = os.path.normpath(os.path.join(base, rel))
    if p == base or p.startswith(base + os.sep):
        return p
    return None


class H(BaseHTTPRequestHandler):
    server_version = 'SkladSync/1.0'

    def _cors(self):
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, PUT, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, X-Key')

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self._cors()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, code, data, ctype):
        self.send_response(code)
        self._cors()
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authed(self):
        return hmac.compare_digest((self.headers.get('X-Key') or '').encode('utf-8'), KEY.encode('utf-8'))

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/api/list':
            if not self._authed():
                self._json(401, {'error': 'wrong key'})
                return
            items = []
            for fn in os.listdir(FOLDER):
                p = os.path.join(FOLDER, fn)
                if os.path.isfile(p) and fn.lower().endswith('.json'):
                    items.append({'name': fn, 'size': os.path.getsize(p),
                                  'mtime': os.path.getmtime(p)})
            items.sort(key=lambda x: x['name'])
            self._json(200, items)
            return
        if u.path == '/api/file':
            if not self._authed():
                self._json(401, {'error': 'wrong key'})
                return
            name = unquote(parse_qs(u.query).get('name', [''])[0])
            if not name or name != os.path.basename(name) or not name.lower().endswith('.json'):
                self._json(400, {'error': 'bad name'})
                return
            p = os.path.join(FOLDER, name)
            if not os.path.isfile(p):
                self._json(404, {'error': 'not found'})
                return
            self._file(200, open(p, 'rb').read(), 'application/json; charset=utf-8')
            return
        # статические файлы приложения
        rel = unquote(u.path).lstrip('/')
        if rel == '':
            rel = 'index.html'
        p = safe_join(ROOT, rel) if rel in STATIC else None
        if p and os.path.isfile(p):
            ext = os.path.splitext(p)[1].lower()
            self._file(200, open(p, 'rb').read(), MIME.get(ext, 'application/octet-stream'))
            return
        self._json(404, {'error': 'not found'})

    def do_PUT(self):
        u = urlparse(self.path)
        if u.path != '/api/file':
            self._json(405, {'error': 'method not allowed'})
            return
        if not self._authed():
            self._json(401, {'error': 'wrong key'})
            return
        name = unquote(parse_qs(u.query).get('name', [''])[0])
        if not name or name != os.path.basename(name) or not name.lower().endswith('.json'):
            self._json(400, {'error': 'bad name'})
            return
        try:
            length = int(self.headers.get('Content-Length') or 0)
            if length <= 0 or length > MAX_PUT:
                self._json(413, {'error': 'too large'})
                return
            data = self.rfile.read(length)
            json.loads(data.decode('utf-8'))  # проверка, что это JSON
        except Exception:
            self._json(400, {'error': 'invalid json'})
            return
        dst = os.path.join(FOLDER, name)
        with open(dst + '.tmp', 'wb') as f:      # сначала во временный файл, чтобы программа не прочитала недописанный
            f.write(data)
        os.replace(dst + '.tmp', dst)
        self._json(200, {'ok': True})

    def log_message(self, *a):
        pass  # без лишнего лога в консоль


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('8.8.8.8', 80))
        return s.getsockname()[0]
    except Exception:
        return '127.0.0.1'
    finally:
        s.close()


if __name__ == '__main__':
    ip = lan_ip()
    print('=' * 62)
    print('  Сервер синхронизации «Склад»')
    print('=' * 62)
    print('  Папка базы :', FOLDER)
    print('  Пароль     :', KEY, '  (файл sync_key.txt)')
    print('  Приложение : http://%s:%d' % (ip, PORT))
    print('-' * 62)
    print('  На телефоне (в той же Wi-Fi сети):')
    print('   1) откройте в Chrome адрес  http://%s:%d' % (ip, PORT))
    print('   2) меню ⋮ → «Добавить на главный экран»')
    print('  Либо в уже установленном приложении впишите этот адрес')
    print('  во вкладке «Синхр.» → поле «Адрес компьютера».')
    print('-' * 62)
    print('  Остановка: Ctrl+C')
    print('=' * 62)
    try:
        ThreadingHTTPServer(('0.0.0.0', PORT), H).serve_forever()
    except KeyboardInterrupt:
        print('\nОстановлено.')
