import base64
from datetime import datetime, timezone
from email.utils import format_datetime
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import ssl
from urllib.parse import urlsplit
from xml.etree import ElementTree as XML

from merge import edit_song, encode, export
from storage import Paused, current, initialize, publish, transaction, upload
from title_cleanup import apply_review, candidates

COLLECTION = "/MusicFree"
BACKUP = COLLECTION + "/MusicFreeBackup.json"
MAX_BODY = int(os.getenv("MAX_BODY", str(32 * 1024 * 1024)))
STATIC = Path(__file__).with_name("web")
ADMIN_FILES = {
    "/": ("index.html", "text/html"),
    "/cleanup": ("cleanup.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/cleanup.js": ("cleanup.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
DAV = ("DAV_USER", "DAV_PASSWORD")
ADMIN = ("ADMIN_USER", "ADMIN_PASSWORD")


class Failure(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


def dav_property(path, row):
    is_file = path == BACKUP
    item = XML.Element("{DAV:}response")
    XML.SubElement(item, "{DAV:}href").text = path if is_file else path.rstrip("/") + "/"
    propstat = XML.SubElement(item, "{DAV:}propstat")
    prop = XML.SubElement(propstat, "{DAV:}prop")
    resource_type = XML.SubElement(prop, "{DAV:}resourcetype")
    if is_file:
        XML.SubElement(prop, "{DAV:}getcontentlength").text = str(len(row[3]))
        XML.SubElement(prop, "{DAV:}getcontenttype").text = "application/json"
        XML.SubElement(prop, "{DAV:}getetag").text = f'"{row[2]}"'
        XML.SubElement(prop, "{DAV:}getlastmodified").text = http_date(row[4])
    else:
        XML.SubElement(resource_type, "{DAV:}collection")
    XML.SubElement(propstat, "{DAV:}status").text = "HTTP/1.1 200 OK"
    return item


def http_date(timestamp):
    return format_datetime(datetime.fromisoformat(timestamp).replace(tzinfo=timezone.utc), usegmt=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "MusicFreeWebDAV"

    def setup(self):
        super().setup()
        self.connection.settimeout(25)

    def log_request(self, code="-", size="-"):
        method = self.command if self.command in {
            "OPTIONS", "PROPFIND", "MKCOL", "PUT", "GET", "HEAD", "POST"
        } else "other"
        self.log_message("HTTP %s %s", method, code)

    def log_error(self, format, *args):
        self.log_message("HTTP request error")

    def log_message(self, format, *args):
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        print(f"{timestamp} {format % args}", flush=True)

    def reply(self, status, body=b"", content_type="application/json; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        if status not in (204, 304):
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD" and status not in (204, 304):
            self.wfile.write(body)

    def authenticated(self, keys, realm):
        username, password = (os.environ[k] for k in keys)
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        expected = base64.b64encode(f"{username}:{password}".encode())
        if scheme.lower() == "basic" and hmac.compare_digest(token.encode(), expected):
            return True
        self.reply(401, encode({"error": "请登录"}), headers={"WWW-Authenticate": f'Basic realm="{realm}"'})
        return False

    def body(self):
        if self.headers.get("Transfer-Encoding"):
            raise Failure(400, "请通过反向代理缓冲请求或提供 Content-Length")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise Failure(400, "请求长度无效") from exc
        if length < 0 or length > MAX_BODY:
            raise Failure(413, "请求内容超出限制")
        body = self.rfile.read(length)
        if len(body) != length:
            raise Failure(400, "请求内容不完整")
        return body

    def dispatch(self):
        try:
            method = self.command
            path = urlsplit(self.path).path.rstrip("/") or "/"
            if path == "/health" and method in ("GET", "HEAD"):
                self.reply(200, b'{"status":"ok"}')
            elif path == "/" and method in ("PROPFIND", "OPTIONS"):
                self.dav(path, method)
            elif path in ADMIN_FILES or path in ("/api/library", "/api/song", "/api/sheet", "/api/backup", "/api/title-cleanup"):
                self.admin(path, method)
            elif path in (COLLECTION, BACKUP) or (path == "/dav" or path.startswith("/dav/")):
                self.dav(path, method)
            else:
                raise Failure(404, "资源不存在")
        except Failure as exc:
            self.reply(exc.status, encode({"error": exc.message}))
        except Paused:
            self.reply(503, encode({"error": "已暂停写入，请在管理端恢复"}))
        except (ValueError, RecursionError) as exc:
            self.reply(422, encode({"error": str(exc)}))
        except sqlite3.OperationalError as exc:
            self.log_error("storage: %s", exc)
            self.reply(503, encode({"error": "存储暂不可用"}))
        except (TimeoutError, ConnectionError):
            self.close_connection = True

    def dav(self, path, method):
        if not self.authenticated(DAV, "MusicFree WebDAV"):
            return
        prefix = "/dav" if path == "/dav" or path.startswith("/dav/") else ""
        logical = path[len(prefix):] or "/"
        if logical not in ("/", COLLECTION, BACKUP):
            raise Failure(404, "资源不存在")
        allow = "OPTIONS, PROPFIND, GET, HEAD"
        if logical == BACKUP:
            allow += ", PUT"
        if logical == COLLECTION:
            allow += ", MKCOL"
        if method == "OPTIONS":
            self.reply(200, headers={"Allow": allow})
            return
        if method == "MKCOL" and logical == COLLECTION:
            self.reply(405, headers={"Allow": allow})
            return
        if method == "PUT" and logical == BACKUP:
            raw = self.body()
            first = upload(raw, os.environ[DAV[0]])
            self.reply(201 if first else 204)
            return
        with transaction(False) as db:
            row = current(db)
        if logical == BACKUP and row[0] is None:
            raise Failure(404, "尚无备份")
        if method == "PROPFIND":
            depth = self.headers.get("Depth", "0")
            if depth not in ("0", "1"):
                raise Failure(403, "仅支持 Depth 0 和 1")
            root = XML.Element("{DAV:}multistatus")
            targets = [logical]
            if depth == "1" and logical == "/":
                targets.append(COLLECTION)
            if depth == "1" and logical == COLLECTION and row[0] is not None:
                targets.append(BACKUP)
            for target in targets:
                mark = dav_property(target, row)
                href = mark.find("{DAV:}href")
                href.text = prefix + href.text
                root.append(mark)
            self.reply(207, XML.tostring(root, encoding="utf-8", xml_declaration=True), "application/xml; charset=utf-8")
            return
        if method in ("GET", "HEAD") and logical == BACKUP:
            etag = f'"{row[2]}"'
            headers = {"ETag": etag, "Last-Modified": http_date(row[4])}
            tags = self.headers.get("If-None-Match", "").split(",")
            if any(tag.strip().removeprefix("W/") in (etag, "*") for tag in tags):
                self.reply(304, headers=headers)
            else:
                self.reply(200, row[3], headers=headers)
            return
        self.reply(405, headers={"Allow": allow})

    def admin(self, path, method):
        if not self.authenticated(ADMIN, "MusicFree Admin"):
            return
        if method in ("GET", "HEAD") and path in ADMIN_FILES:
            name, content_type = ADMIN_FILES[path]
            self.reply(200, (STATIC / name).read_bytes(), content_type + "; charset=utf-8")
            return
        if path == "/api/library" and method in ("GET", "HEAD"):
            with transaction(False) as db:
                version, raw, *_ = current(db)
                paused = bool(db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()[0])
            self.reply(200, encode({"version": version, "paused": paused, **export(json.loads(raw))}))
            return
        if path == "/api/backup":
            self.admin_backup(method)
            return
        if path == "/api/title-cleanup" and method in ("GET", "HEAD"):
            with transaction(False) as db:
                version, raw, *_ = current(db)
                paused = bool(db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()[0])
            self.reply(200, encode({"version": version, "paused": paused, "items": candidates(json.loads(raw))}))
            return
        if method != "POST" or path not in ("/api/song", "/api/sheet", "/api/title-cleanup"):
            raise Failure(405, "请求方法不受支持")
        if self.headers.get("X-MusicFree-Admin") != "1" or self.headers.get_content_type() != "application/json":
            raise Failure(403, "管理请求须由页面提交")
        data = json.loads(self.body())
        if not isinstance(data, dict):
            raise Failure(422, "请求内容无效")
        result = {}
        with transaction() as db:
            if db.execute("SELECT value FROM settings WHERE key='paused'").fetchone()[0]:
                raise Paused()
            version, raw, *_ = current(db)
            if data.get("version") != version:
                raise Failure(409, "备份已更新，请刷新页面后重试")
            state = json.loads(raw)
            if path == "/api/sheet":
                operation = edit_sheet(state, data)
            elif path == "/api/title-cleanup":
                result["updated"] = apply_review(state, data.get("items"))
                operation = "title-cleanup"
            else:
                operation = data.get("operation")
                if not isinstance(data.get("sheet"), str) or (operation != "add" and not isinstance(data.get("key"), str)):
                    raise Failure(422, "缺少有效的歌单或歌曲标识")
                edit_song(state, operation, data)
            if encode(state) != raw:
                version = publish(db, state, f"admin:{operation}")
                db.execute("INSERT INTO events(version,actor,conflicts) VALUES (?,?,?)",
                           (version, os.environ[ADMIN[0]], b"[]"))
        self.reply(200, encode({"version": version, **result}))

    def admin_backup(self, method):
        if method in ("GET", "HEAD"):
            with transaction(False) as db:
                row = current(db)
            if row[0] is None:
                raise Failure(404, "尚无可下载的备份")
            self.reply(200, row[3], headers={
                "Content-Disposition": 'attachment; filename="MusicFreeBackup.json"',
                "ETag": f'"{row[2]}"',
            })
            return
        if method == "POST":
            if self.headers.get("X-MusicFree-Admin") != "1" or self.headers.get_content_type() != "application/json":
                raise Failure(403, "请通过管理页上传 JSON 备份")
            raw = self.body()
            upload(raw, os.environ[ADMIN[0]])
            self.reply(200, encode({"status": "merged"}))
            return
        self.reply(405, headers={"Allow": "GET, HEAD, POST"})

    do_GET = do_HEAD = do_POST = do_PUT = do_OPTIONS = do_PROPFIND = do_MKCOL = dispatch


def edit_sheet(state, data):
    from uuid import uuid4

    title = data.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 256:
        raise Failure(422, "请填写歌单名称")
    title = title.strip()
    sheets = state["sheets"]
    if any(title in entry["names"] for entry in sheets.values()):
        raise Failure(422, "歌单名称已存在或是历史别名")
    if data.get("operation") == "rename":
        key = data.get("sheet")
        if not isinstance(key, str) or key not in sheets or key == "favorite":
            raise Failure(422, "找不到可改名的普通歌单")
        entry = sheets[key]
        entry["meta"]["title"] = title
        entry["names"].append(title)
        return "rename-sheet"
    if data.get("operation") != "add":
        raise Failure(422, "未知歌单操作")
    key = uuid4().hex
    sheets[key] = {"meta": {"id": key, "title": title}, "names": [title], "songs": {}, "removed": [], "edited": {}}
    state["aliases"][key] = key
    return "add-sheet"


class MusicFreeServer(ThreadingHTTPServer):
    def configure_tls(self, cert, key):
        self.cert, self.key = Path(cert), Path(key)
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(self.cert, self.key)
        self.cert_mtime = self.cert.stat().st_mtime_ns

    def service_actions(self):
        if not getattr(self, "tls", None):
            return
        try:
            mtime = self.cert.stat().st_mtime_ns
            if self.cert_mtime != mtime:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(self.cert, self.key)
                self.tls = context
                self.cert_mtime = mtime
        except OSError:
            pass  # Keep serving the last valid certificate during rotation.

    def finish_request(self, request, client_address):
        context = getattr(self, "tls", None)
        if not context:
            return super().finish_request(request, client_address)
        request.settimeout(10)
        try:
            connection = context.wrap_socket(request, server_side=True)
        except OSError:
            return
        with connection:
            super().finish_request(connection, client_address)


if __name__ == "__main__":
    for key in (*ADMIN, *DAV):
        if not os.environ.get(key) or ":" in os.environ[key] and key.endswith("_USER"):
            raise SystemExit(f"请设置 {key}")
    if os.environ[ADMIN[1]] == os.environ[DAV[1]]:
        raise SystemExit("管理密码和 WebDAV 密码应分别设置")
    initialize()
    server = MusicFreeServer((os.getenv("LISTEN", "0.0.0.0"), int(os.getenv("PORT", "8080"))), Handler)
    if os.environ.get("TLS_CERT"):
        server.configure_tls(os.environ["TLS_CERT"], os.environ["TLS_KEY"])
    server.serve_forever()
