import random
from backend.config import AVATAR_COLORS
from backend.database import db_lock
from backend.events import hub
from backend.security import (
    hash_password, verify_password, clean_username,
    valid_username, now_ts, new_token
)

def user_public(row):
    uid = row["id"]
    return {
        "id": uid,
        "username": row["username"],
        "display_name": row["display_name"],
        "bio": row["bio"],
        "avatar_url": row["avatar_url"],
        "avatar_color": row["avatar_color"],
        "last_seen": row["last_seen"],
        "online": hub.is_online(uid)
    }

def register_user(conn, body):
    username = clean_username(body.get("username"))
    password = (body.get("password") or "").strip()
    display_name = (body.get("display_name") or "").strip() or username

    if not valid_username(username):
        return {"error": "المعرف يجب أن يكون من 3 إلى 24 حرفاً إنجليزياً أو أرقاماً بدون مسافات."}, 400
    if len(password) < 4:
        return {"error": "كلمة المرور يجب أن تكون 4 أحرف على الأقل."}, 400

    pw_hash, salt = hash_password(password)
    color = random.choice(AVATAR_COLORS)
    t = now_ts()
    token = new_token()

    with db_lock:
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            return {"error": "هذا المعرف مستخدم بالفعل، اختر معرفاً آخر."}, 409
        cur = conn.execute(
            """INSERT INTO users (username, display_name, password_hash, password_salt, avatar_color, last_seen, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (username, display_name, pw_hash, salt, color, t, t)
        )
        uid = cur.lastrowid
        conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, uid, t))
        conn.commit()
        u_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return {"token": token, "user": user_public(u_row)}, 201

def login_user(conn, body):
    username = clean_username(body.get("username"))
    password = (body.get("password") or "").strip()
    u_row = conn.execute("SELECT * FROM users WHERE LOWER(username) = ?", (username,)).fetchone()
    if not u_row:
        return {"error": f"المعرّف @{username} غير مسجّل. تأكد من كتابته أو أنشئ حساباً جديداً."}, 401
    if not verify_password(password, u_row["password_hash"], u_row["password_salt"]):
        return {"error": "كلمة المرور غير صحيحة. تأكد من لغة لوحة المفاتيح وحالة الأحرف."}, 401
    token = new_token()
    t = now_ts()
    with db_lock:
        conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, u_row["id"], t))
        conn.execute("UPDATE users SET last_seen = ? WHERE id = ?", (t, u_row["id"]))
        conn.commit()
    return {"token": token, "user": user_public(u_row)}, 200

def logout_user(conn, token: str):
    with db_lock:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
    return {"ok": True}, 200

def update_profile(conn, user, body):
    uid = user["id"]
    display_name = (body.get("display_name") or user["display_name"]).strip()[:40]
    bio = (body.get("bio") if body.get("bio") is not None else user["bio"]).strip()[:140]
    avatar_url = body.get("avatar_url") if body.get("avatar_url") is not None else user["avatar_url"]
    with db_lock:
        conn.execute(
            "UPDATE users SET display_name = ?, bio = ?, avatar_url = ? WHERE id = ?",
            (display_name or user["username"], bio, avatar_url, uid)
        )
        conn.commit()
        u_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return {"user": user_public(u_row)}, 200

def search_users(conn, uid: int, q_str: str):
    q = clean_username(q_str)
    # Privacy: never list all users! Only return exact @username match.
    if not q or len(q) < 3:
        return {"users": []}, 200
    rows = conn.execute(
        "SELECT * FROM users WHERE id != ? AND LOWER(username) = ? LIMIT 1",
        (uid, q)
    ).fetchall()
    return {"users": [user_public(r) for r in rows]}, 200
