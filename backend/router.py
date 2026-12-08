import os
import json
import queue
import mimetypes
import urllib.parse
import http.server

from backend.config import TEMPLATES_DIR, STATIC_DIR, UPLOADS_DIR
from backend.database import get_db
from backend.events import hub
from backend.security import now_ts
from backend.services import auth_service, chat_service, media_service, status_service, call_service

mimetypes.add_type("audio/webm", ".webm")
mimetypes.add_type("audio/ogg", ".ogg")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("application/manifest+json", ".webmanifest")

class WaslRouter(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        if length > 26 * 1024 * 1024:
            raise ValueError("Payload too large")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def get_auth_user(self, conn, query_token=None):
        token = query_token
        if not token:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                token = auth[7:].strip()
        if not token:
            return None
        return conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?",
            (token,)
        ).fetchone()

    def serve_file(self, full_path):
        if not os.path.isfile(full_path):
            self.send_response(404)
            self.send_header("Content-Length", "9")
            self.end_headers()
            self.wfile.write(b"Not Found")
            return
        mime, _ = mimetypes.guess_type(full_path)
        mime = mime or "application/octet-stream"
        if mime.startswith("text/") or mime == "application/javascript":
            mime += "; charset=utf-8"
        size = os.path.getsize(full_path)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        with open(full_path, "rb") as f:
            while chunk := f.read(65536):
                self.wfile.write(chunk)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/sw.js":
            return self.serve_file(os.path.join(STATIC_DIR, "sw.js"))
        if path in ("/", "/index.html"):
            return self.serve_file(os.path.join(TEMPLATES_DIR, "index.html"))
        if path.startswith("/static/"):
            rel = os.path.normpath(path[len("/static/"):]).lstrip(os.sep)
            target = os.path.abspath(os.path.join(STATIC_DIR, rel))
            if target.startswith(os.path.abspath(STATIC_DIR)):
                return self.serve_file(target)
        if path.startswith("/uploads/"):
            rel = os.path.normpath(path[len("/uploads/"):]).lstrip(os.sep)
            target = os.path.abspath(os.path.join(UPLOADS_DIR, rel))
            if target.startswith(os.path.abspath(UPLOADS_DIR)):
                return self.serve_file(target)

        if path == "/api/events":
            return self._handle_sse(qs.get("token", [""])[0])

        conn = get_db()
        try:
            user = self.get_auth_user(conn)
            if not user:
                return self.send_json({"error": "غير مصرح"}, 401)
            uid = user["id"]

            if path == "/api/me":
                return self.send_json({"user": auth_service.user_public(user)})
            if path == "/api/users/search":
                data, st = auth_service.search_users(conn, uid, qs.get("q", [""])[0])
                return self.send_json(data, st)
            if path == "/api/chats":
                data, st = chat_service.list_chats(conn, uid)
                return self.send_json(data, st)
            if path == "/api/messages":
                data, st = chat_service.get_messages(conn, uid, int(qs.get("chat_id", ["0"])[0]))
                return self.send_json(data, st)
            if path.startswith("/api/chats/") and path.endswith("/info"):
                data, st = chat_service.get_chat_info(conn, uid, int(path.split("/")[3]))
                return self.send_json(data, st)
            if path == "/api/starred":
                data, st = chat_service.list_starred(conn, uid)
                return self.send_json(data, st)
            if path == "/api/statuses":
                data, st = status_service.list_statuses(conn, uid)
                return self.send_json(data, st)
            return self.send_json({"error": "Not found"}, 404)
        except Exception as e:
            return self.send_json({"error": str(e)}, 500)
        finally:
            conn.close()

    def _handle_sse(self, token):
        conn = get_db()
        user = self.get_auth_user(conn, query_token=token)
        if not user:
            conn.close()
            return self.send_json({"error": "Unauthorized"}, 401)
        uid = user["id"]
        conn.execute("UPDATE users SET last_seen = ? WHERE id = ?", (now_ts(), uid))
        conn.commit()
        conn.close()

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = hub.subscribe(uid)
        try:
            self.wfile.write(b'event: connected\ndata: {"ok":true}\n\n')
            self.wfile.flush()
            while True:
                try:
                    self.wfile.write(q.get(timeout=20))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            hub.unsubscribe(uid, q)
            c2 = get_db()
            c2.execute("UPDATE users SET last_seen = ? WHERE id = ?", (now_ts(), uid))
            c2.commit()
            c2.close()

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self.read_json()
        except Exception as e:
            return self.send_json({"error": f"بيانات غير صالحة: {e}"}, 400)

        conn = get_db()
        try:
            if path == "/api/register":
                data, st = auth_service.register_user(conn, body)
                return self.send_json(data, st)
            if path == "/api/login":
                data, st = auth_service.login_user(conn, body)
                return self.send_json(data, st)

            user = self.get_auth_user(conn)
            if not user:
                return self.send_json({"error": "يرجى تسجيل الدخول أولاً."}, 401)
            uid = user["id"]

            if path == "/api/logout":
                auth = self.headers.get("Authorization", "")
                token = auth[7:].strip() if auth.startswith("Bearer ") else ""
                data, st = auth_service.logout_user(conn, token)
                return self.send_json(data, st)
            if path == "/api/profile":
                data, st = auth_service.update_profile(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/upload":
                data, st = media_service.save_upload(body)
                return self.send_json(data, st)
            if path == "/api/chats/direct":
                data, st = chat_service.create_direct_chat(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/chats/group":
                data, st = chat_service.create_group_chat(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/chats/update_group":
                data, st = chat_service.update_group_info(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/chats/add_member":
                data, st = chat_service.add_group_member(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/chats/member_role":
                data, st = chat_service.set_member_role(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/chats/remove_member":
                data, st = chat_service.remove_group_member(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/chats/leave":
                data, st = chat_service.leave_group(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/chats/action":
                data, st = chat_service.chat_action(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/messages":
                data, st = chat_service.send_message(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/messages/react":
                data, st = chat_service.react_message(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/messages/delete":
                data, st = chat_service.delete_message(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/messages/edit":
                data, st = chat_service.edit_message(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/messages/forward":
                data, st = chat_service.forward_message(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/messages/star":
                data, st = chat_service.toggle_star(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/typing":
                data, st = chat_service.broadcast_typing(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/call/signal":
                data, st = call_service.relay_call_signal(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/statuses":
                data, st = status_service.create_status(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/statuses/like":
                data, st = status_service.toggle_like(conn, uid, body)
                return self.send_json(data, st)
            if path == "/api/statuses/reply":
                data, st = status_service.reply_status(conn, user, body)
                return self.send_json(data, st)
            if path == "/api/statuses/reshare":
                data, st = status_service.reshare_status(conn, uid, body)
                return self.send_json(data, st)

            return self.send_json({"error": "Not found"}, 404)
        except Exception as e:
            return self.send_json({"error": str(e)}, 500)
        finally:
            conn.close()
