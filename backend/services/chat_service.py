import random
from backend.config import AVATAR_COLORS
from backend.database import db_lock
from backend.events import hub
from backend.security import clean_username, now_ts, encrypt_text, decrypt_text
from backend.services.auth_service import user_public

def get_chat_member_ids(conn, chat_id: int):
    rows = conn.execute("SELECT user_id FROM chat_members WHERE chat_id = ?", (chat_id,)).fetchall()
    return [r["user_id"] for r in rows]

def _get_member_role(conn, chat_id: int, uid: int):
    row = conn.execute(
        "SELECT role FROM chat_members WHERE chat_id = ? AND user_id = ?",
        (chat_id, uid)
    ).fetchone()
    return row["role"] if row else None

def format_message(conn, row, current_user_id: int):
    msg_id = row["id"]
    sender = conn.execute(
        "SELECT id, username, display_name, avatar_url, avatar_color FROM users WHERE id = ?",
        (row["sender_id"],)
    ).fetchone()

    r_rows = conn.execute("SELECT user_id, emoji FROM message_reactions WHERE message_id = ?", (msg_id,)).fetchall()
    reactions = {}
    my_reaction = None
    for rr in r_rows:
        reactions[rr["emoji"]] = reactions.get(rr["emoji"], 0) + 1
        if rr["user_id"] == current_user_id:
            my_reaction = rr["emoji"]

    starred = conn.execute(
        "SELECT 1 FROM starred_messages WHERE user_id = ? AND message_id = ?",
        (current_user_id, msg_id)
    ).fetchone() is not None

    reply_data = None
    if row["reply_to_id"]:
        r_msg = conn.execute(
            """SELECT m.id, m.msg_type, m.content, m.deleted, u.display_name
               FROM messages m JOIN users u ON u.id = m.sender_id WHERE m.id = ?""",
            (row["reply_to_id"],)
        ).fetchone()
        if r_msg:
            reply_data = {
                "id": r_msg["id"],
                "sender_name": r_msg["display_name"],
                "msg_type": r_msg["msg_type"],
                "content": "تم حذف هذه الرسالة" if r_msg["deleted"] else decrypt_text(r_msg["content"])
            }

    read_row = conn.execute(
        "SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id != ? AND last_read_msg_id >= ?",
        (row["chat_id"], row["sender_id"], msg_id)
    ).fetchone()

    plain_content = "" if row["deleted"] else decrypt_text(row["content"])

    return {
        "id": msg_id,
        "chat_id": row["chat_id"],
        "sender_id": row["sender_id"],
        "sender_name": sender["display_name"] if sender else "مستخدم",
        "sender_username": sender["username"] if sender else "",
        "sender_color": sender["avatar_color"] if sender else "#2563eb",
        "msg_type": row["msg_type"],
        "content": plain_content,
        "media_url": "" if row["deleted"] else row["media_url"],
        "media_name": "" if row["deleted"] else row["media_name"],
        "reply_to": reply_data,
        "deleted": bool(row["deleted"]),
        "edited": bool(row["edited"]) if "edited" in row.keys() else False,
        "forwarded": bool(row["forwarded"]) if "forwarded" in row.keys() else False,
        "reactions": reactions,
        "my_reaction": my_reaction,
        "starred": starred,
        "is_read": read_row is not None,
        "created_at": row["created_at"]
    }

def list_chats(conn, uid: int):
    rows = conn.execute(
        """SELECT c.*, cm.archived, cm.pinned, cm.muted, cm.last_read_msg_id
           FROM chats c JOIN chat_members cm ON cm.chat_id = c.id
           WHERE cm.user_id = ?""",
        (uid,)
    ).fetchall()

    chats = []
    for r in rows:
        cid = r["id"]
        last_m = conn.execute(
            "SELECT m.*, u.display_name AS sender_name FROM messages m JOIN users u ON u.id = m.sender_id WHERE m.chat_id = ? ORDER BY m.id DESC LIMIT 1",
            (cid,)
        ).fetchone()
        unread = conn.execute(
            "SELECT COUNT(*) AS cnt FROM messages WHERE chat_id = ? AND id > ? AND sender_id != ? AND deleted = 0",
            (cid, r["last_read_msg_id"], uid)
        ).fetchone()["cnt"]

        title, avatar_url, avatar_color, peer = r["name"], r["avatar_url"], r["avatar_color"], None
        if not r["is_group"]:
            other = conn.execute(
                """SELECT u.* FROM chat_members cm JOIN users u ON u.id = cm.user_id
                   WHERE cm.chat_id = ? AND cm.user_id != ? LIMIT 1""",
                (cid, uid)
            ).fetchone()
            if other:
                peer = user_public(other)
                title = other["display_name"]
                avatar_url = other["avatar_url"]
                avatar_color = other["avatar_color"]

        last_preview, last_time, last_sender = "", r["created_at"], ""
        if last_m:
            last_time = last_m["created_at"]
            last_sender = last_m["sender_name"]
            last_txt = decrypt_text(last_m["content"])
            if last_m["deleted"]:
                last_preview = "🚫 تم حذف هذه الرسالة"
            elif last_m["msg_type"] == "image":
                last_preview = "📷 صورة" + (f" — {last_txt}" if last_txt else "")
            elif last_m["msg_type"] == "video":
                last_preview = "🎥 فيديو"
            elif last_m["msg_type"] == "audio":
                last_preview = "🎤 رسالة صوتية"
            elif last_m["msg_type"] == "file":
                last_preview = f"📎 {last_m['media_name'] or 'ملف'}"
            elif last_m["msg_type"] == "call":
                last_preview = f"📞 {last_txt}"
            else:
                last_preview = last_txt

        chats.append({
            "id": cid,
            "is_group": bool(r["is_group"]),
            "title": title or "دردشة",
            "description": r["description"],
            "avatar_url": avatar_url,
            "avatar_color": avatar_color,
            "peer": peer,
            "archived": bool(r["archived"]),
            "pinned": bool(r["pinned"]),
            "muted": bool(r["muted"]),
            "unread": unread,
            "last_preview": last_preview,
            "last_sender": last_sender,
            "last_time": last_time
        })

    chats.sort(key=lambda x: (x["pinned"], x["last_time"]), reverse=True)
    return {"chats": chats}, 200

def get_messages(conn, uid: int, cid: int):
    if not conn.execute("SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id = ?", (cid, uid)).fetchone():
        return {"error": "غير مسموح"}, 403
    rows = conn.execute("SELECT * FROM messages WHERE chat_id = ? ORDER BY id ASC LIMIT 250", (cid,)).fetchall()
    if rows:
        max_id = rows[-1]["id"]
        with db_lock:
            conn.execute(
                "UPDATE chat_members SET last_read_msg_id = MAX(last_read_msg_id, ?) WHERE chat_id = ? AND user_id = ?",
                (max_id, cid, uid)
            )
            conn.commit()
        others = [m for m in get_chat_member_ids(conn, cid) if m != uid]
        hub.push(others, "read_receipt", {"chat_id": cid, "reader_id": uid, "last_read_msg_id": max_id})
    return {"messages": [format_message(conn, r, uid) for r in rows]}, 200

def get_chat_info(conn, uid: int, cid: int):
    my_role = _get_member_role(conn, cid, uid)
    if not my_role:
        return {"error": "غير مسموح"}, 403
    chat = conn.execute("SELECT * FROM chats WHERE id = ?", (cid,)).fetchone()
    m_rows = conn.execute(
        "SELECT u.*, cm.role, cm.joined_at FROM chat_members cm JOIN users u ON u.id = cm.user_id WHERE cm.chat_id = ? ORDER BY (cm.role = 'admin') DESC, cm.joined_at ASC",
        (cid,)
    ).fetchall()
    members = []
    for mr in m_rows:
        d = user_public(mr)
        d["role"] = mr["role"]
        members.append(d)
    return {"chat": {
        "id": chat["id"],
        "is_group": bool(chat["is_group"]),
        "name": chat["name"],
        "description": chat["description"],
        "avatar_url": chat["avatar_url"] or "",
        "avatar_color": chat["avatar_color"],
        "created_by": chat["created_by"],
        "created_at": chat["created_at"],
        "my_role": my_role,
        "members": members
    }}, 200

def create_direct_chat(conn, uid: int, body):
    target_u = clean_username(body.get("username"))
    if not target_u:
        return {"error": "أدخل معرف المستخدم."}, 400
    other = conn.execute("SELECT * FROM users WHERE username = ?", (target_u,)).fetchone()
    if not other:
        return {"error": f"لم يتم العثور على مستخدم بالمعرف @{target_u}"}, 404
    if other["id"] == uid:
        return {"error": "لا يمكنك إنشاء محادثة مع نفسك."}, 400

    existing = conn.execute(
        """SELECT c.id FROM chats c
           JOIN chat_members m1 ON m1.chat_id = c.id AND m1.user_id = ?
           JOIN chat_members m2 ON m2.chat_id = c.id AND m2.user_id = ?
           WHERE c.is_group = 0 LIMIT 1""",
        (uid, other["id"])
    ).fetchone()
    if existing:
        return {"chat_id": existing["id"]}, 200

    t = now_ts()
    with db_lock:
        cur = conn.execute("INSERT INTO chats (is_group, created_by, created_at) VALUES (0, ?, ?)", (uid, t))
        cid = cur.lastrowid
        conn.execute("INSERT INTO chat_members (chat_id, user_id, role, joined_at) VALUES (?, ?, 'member', ?)", (cid, uid, t))
        conn.execute("INSERT INTO chat_members (chat_id, user_id, role, joined_at) VALUES (?, ?, 'member', ?)", (cid, other["id"], t))
        conn.commit()
    hub.push([other["id"]], "new_chat", {"chat_id": cid})
    return {"chat_id": cid}, 201

def create_group_chat(conn, user, body):
    uid = user["id"]
    name = (body.get("name") or "").strip()[:50]
    desc = (body.get("description") or "").strip()[:160]
    if not name:
        return {"error": "أدخل اسم المجموعة."}, 400

    member_ids = {uid}
    for raw_u in (body.get("members") or []):
        u = clean_username(raw_u)
        if not u:
            continue
        row = conn.execute("SELECT id FROM users WHERE username = ?", (u,)).fetchone()
        if row:
            member_ids.add(row["id"])

    t = now_ts()
    color = random.choice(AVATAR_COLORS)
    sys_msg = encrypt_text(f"أنشأ {user['display_name']} المجموعة «{name}»")
    with db_lock:
        cur = conn.execute(
            "INSERT INTO chats (is_group, name, description, avatar_color, created_by, created_at) VALUES (1, ?, ?, ?, ?, ?)",
            (name, desc, color, uid, t)
        )
        cid = cur.lastrowid
        for mid in member_ids:
            role = "admin" if mid == uid else "member"
            conn.execute("INSERT INTO chat_members (chat_id, user_id, role, joined_at) VALUES (?, ?, ?, ?)", (cid, mid, role, t))
        conn.execute(
            "INSERT INTO messages (chat_id, sender_id, msg_type, content, created_at) VALUES (?, ?, 'system', ?, ?)",
            (cid, uid, sys_msg, t)
        )
        conn.commit()
    hub.push(list(member_ids), "new_chat", {"chat_id": cid})
    return {"chat_id": cid}, 201

def update_group_info(conn, user, body):
    cid = int(body.get("chat_id") or 0)
    uid = user["id"]
    chat = conn.execute("SELECT * FROM chats WHERE id = ? AND is_group = 1", (cid,)).fetchone()
    if not chat:
        return {"error": "المجموعة غير موجودة."}, 404
    if _get_member_role(conn, cid, uid) != "admin":
        return {"error": "فقط مشرفو المجموعة يمكنهم تعديل إعداداتها."}, 403

    name = (body.get("name") if body.get("name") is not None else chat["name"]).strip()[:50]
    desc = (body.get("description") if body.get("description") is not None else chat["description"]).strip()[:160]
    avatar_url = body.get("avatar_url") if body.get("avatar_url") is not None else (chat["avatar_url"] or "")
    if not name:
        return {"error": "اسم المجموعة لا يمكن أن يكون فارغاً."}, 400

    t = now_ts()
    sys_msg = encrypt_text(f"حدّث {user['display_name']} إعدادات المجموعة")
    with db_lock:
        conn.execute(
            "UPDATE chats SET name = ?, description = ?, avatar_url = ? WHERE id = ?",
            (name, desc, avatar_url, cid)
        )
        conn.execute(
            "INSERT INTO messages (chat_id, sender_id, msg_type, content, created_at) VALUES (?, ?, 'system', ?, ?)",
            (cid, uid, sys_msg, t)
        )
        conn.commit()
    hub.push(get_chat_member_ids(conn, cid), "new_chat", {"chat_id": cid})
    return {"ok": True}, 200

def add_group_member(conn, user, body):
    cid = int(body.get("chat_id") or 0)
    target_u = clean_username(body.get("username"))
    if not conn.execute("SELECT 1 FROM chats WHERE id = ? AND is_group = 1", (cid,)).fetchone():
        return {"error": "المجموعة غير موجودة."}, 404
    if _get_member_role(conn, cid, user["id"]) != "admin":
        return {"error": "فقط مشرفو المجموعة يمكنهم إضافة أعضاء جدد."}, 403
    other = conn.execute("SELECT * FROM users WHERE username = ?", (target_u,)).fetchone()
    if not other:
        return {"error": f"المستخدم @{target_u} غير موجود."}, 404
    if conn.execute("SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id = ?", (cid, other["id"])).fetchone():
        return {"error": "هذا المستخدم عضو في المجموعة بالفعل."}, 400
    t = now_ts()
    sys_msg = encrypt_text(f"أضاف {user['display_name']} العضو {other['display_name']}")
    with db_lock:
        conn.execute(
            "INSERT OR IGNORE INTO chat_members (chat_id, user_id, role, joined_at) VALUES (?, ?, 'member', ?)",
            (cid, other["id"], t)
        )
        conn.execute(
            "INSERT INTO messages (chat_id, sender_id, msg_type, content, created_at) VALUES (?, ?, 'system', ?, ?)",
            (cid, user["id"], sys_msg, t)
        )
        conn.commit()
    hub.push(get_chat_member_ids(conn, cid), "new_chat", {"chat_id": cid})
    return {"ok": True}, 200

def set_member_role(conn, user, body):
    cid = int(body.get("chat_id") or 0)
    target_uid = int(body.get("user_id") or 0)
    new_role = body.get("role")
    if new_role not in ("admin", "member"):
        return {"error": "دور غير صالح."}, 400
    if not conn.execute("SELECT 1 FROM chats WHERE id = ? AND is_group = 1", (cid,)).fetchone():
        return {"error": "المجموعة غير موجودة."}, 404
    if _get_member_role(conn, cid, user["id"]) != "admin":
        return {"error": "فقط مشرفو المجموعة يمكنهم تعيين أو إزالة المشرفين."}, 403
    if target_uid == user["id"]:
        return {"error": "لا يمكنك تغيير صلاحيتك بنفسك."}, 400
    target = conn.execute("SELECT * FROM users WHERE id = ?", (target_uid,)).fetchone()
    if not target or not _get_member_role(conn, cid, target_uid):
        return {"error": "العضو غير موجود في المجموعة."}, 404

    t = now_ts()
    action_txt = (
        f"عيّن {user['display_name']} العضو {target['display_name']} مشرفاً"
        if new_role == "admin"
        else f"أزال {user['display_name']} إشراف {target['display_name']}"
    )
    with db_lock:
        conn.execute(
            "UPDATE chat_members SET role = ? WHERE chat_id = ? AND user_id = ?",
            (new_role, cid, target_uid)
        )
        conn.execute(
            "INSERT INTO messages (chat_id, sender_id, msg_type, content, created_at) VALUES (?, ?, 'system', ?, ?)",
            (cid, user["id"], encrypt_text(action_txt), t)
        )
        conn.commit()
    hub.push(get_chat_member_ids(conn, cid), "new_chat", {"chat_id": cid})
    return {"ok": True}, 200

def remove_group_member(conn, user, body):
    cid = int(body.get("chat_id") or 0)
    target_uid = int(body.get("user_id") or 0)
    if not conn.execute("SELECT 1 FROM chats WHERE id = ? AND is_group = 1", (cid,)).fetchone():
        return {"error": "المجموعة غير موجودة."}, 404
    if _get_member_role(conn, cid, user["id"]) != "admin":
        return {"error": "فقط مشرفو المجموعة يمكنهم إزالة الأعضاء."}, 403
    if target_uid == user["id"]:
        return {"error": "استخدم خيار مغادرة المجموعة للخروج منها."}, 400
    target = conn.execute("SELECT * FROM users WHERE id = ?", (target_uid,)).fetchone()
    if not target or not _get_member_role(conn, cid, target_uid):
        return {"error": "العضو غير موجود في المجموعة."}, 404

    member_ids_before = get_chat_member_ids(conn, cid)
    t = now_ts()
    sys_msg = encrypt_text(f"أزال {user['display_name']} العضو {target['display_name']} من المجموعة")
    with db_lock:
        conn.execute("DELETE FROM chat_members WHERE chat_id = ? AND user_id = ?", (cid, target_uid))
        conn.execute(
            "INSERT INTO messages (chat_id, sender_id, msg_type, content, created_at) VALUES (?, ?, 'system', ?, ?)",
            (cid, user["id"], sys_msg, t)
        )
        conn.commit()
    hub.push(member_ids_before, "new_chat", {"chat_id": cid})
    return {"ok": True}, 200

def leave_group(conn, user, body):
    cid = int(body.get("chat_id") or 0)
    uid = user["id"]
    if not conn.execute("SELECT 1 FROM chats WHERE id = ? AND is_group = 1", (cid,)).fetchone():
        return {"error": "المجموعة غير موجودة."}, 404
    my_role = _get_member_role(conn, cid, uid)
    if not my_role:
        return {"error": "أنت لست عضواً في هذه المجموعة."}, 403

    member_ids_before = get_chat_member_ids(conn, cid)
    t = now_ts()
    sys_msg = encrypt_text(f"غادر {user['display_name']} المجموعة")
    with db_lock:
        conn.execute("DELETE FROM chat_members WHERE chat_id = ? AND user_id = ?", (cid, uid))
        remaining = conn.execute(
            "SELECT user_id, role FROM chat_members WHERE chat_id = ? ORDER BY joined_at ASC",
            (cid,)
        ).fetchall()
        if remaining:
            if not any(r["role"] == "admin" for r in remaining):
                conn.execute(
                    "UPDATE chat_members SET role = 'admin' WHERE chat_id = ? AND user_id = ?",
                    (cid, remaining[0]["user_id"])
                )
            conn.execute(
                "INSERT INTO messages (chat_id, sender_id, msg_type, content, created_at) VALUES (?, ?, 'system', ?, ?)",
                (cid, uid, sys_msg, t)
            )
        conn.commit()
    hub.push(member_ids_before, "new_chat", {"chat_id": cid})
    return {"ok": True}, 200

def chat_action(conn, uid: int, body):
    cid = int(body.get("chat_id") or 0)
    col_map = {
        "archive": ("archived", 1), "unarchive": ("archived", 0),
        "pin": ("pinned", 1), "unpin": ("pinned", 0),
        "mute": ("muted", 1), "unmute": ("muted", 0)
    }
    act = body.get("action")
    if act not in col_map:
        return {"error": "إجراء غير معروف."}, 400
    col, val = col_map[act]
    with db_lock:
        conn.execute(f"UPDATE chat_members SET {col} = ? WHERE chat_id = ? AND user_id = ?", (val, cid, uid))
        conn.commit()
    return {"ok": True}, 200

def send_message(conn, uid: int, body):
    cid = int(body.get("chat_id") or 0)
    msg_type = body.get("msg_type") or "text"
    content = (body.get("content") or "").strip()
    media_url = body.get("media_url") or ""
    media_name = body.get("media_name") or ""
    reply_to_id = body.get("reply_to_id")

    if not conn.execute("SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id = ?", (cid, uid)).fetchone():
        return {"error": "غير مسموح."}, 403
    if msg_type == "text" and not content:
        return {"error": "الرسالة فارغة."}, 400

    t = now_ts()
    enc_content = encrypt_text(content) if content else ""
    with db_lock:
        cur = conn.execute(
            """INSERT INTO messages (chat_id, sender_id, msg_type, content, media_url, media_name, reply_to_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (cid, uid, msg_type, enc_content, media_url, media_name, reply_to_id, t)
        )
        mid = cur.lastrowid
        conn.execute("UPDATE chat_members SET last_read_msg_id = ?, archived = 0 WHERE chat_id = ? AND user_id = ?", (mid, cid, uid))
        conn.execute("UPDATE users SET last_seen = ? WHERE id = ?", (t, uid))
        conn.commit()
        m_row = conn.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()

    formatted = format_message(conn, m_row, uid)
    hub.push(get_chat_member_ids(conn, cid), "new_message", {"message": formatted})
    return {"message": formatted}, 201

def react_message(conn, uid: int, body):
    mid = int(body.get("message_id") or 0)
    emoji = (body.get("emoji") or "").strip()[:8]
    m_row = conn.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
    if not m_row:
        return {"error": "الرسالة غير موجودة."}, 404
    with db_lock:
        cur_r = conn.execute("SELECT emoji FROM message_reactions WHERE message_id = ? AND user_id = ?", (mid, uid)).fetchone()
        if cur_r and cur_r["emoji"] == emoji:
            conn.execute("DELETE FROM message_reactions WHERE message_id = ? AND user_id = ?", (mid, uid))
        else:
            conn.execute("INSERT OR REPLACE INTO message_reactions (message_id, user_id, emoji) VALUES (?, ?, ?)", (mid, uid, emoji))
        conn.commit()
    formatted = format_message(conn, m_row, uid)
    hub.push(get_chat_member_ids(conn, m_row["chat_id"]), "reaction", {
        "chat_id": m_row["chat_id"], "message_id": mid, "reactions": formatted["reactions"]
    })
    return {"reactions": formatted["reactions"]}, 200

def delete_message(conn, uid: int, body):
    mid = int(body.get("message_id") or 0)
    m_row = conn.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
    if not m_row or m_row["sender_id"] != uid:
        return {"error": "لا يمكنك حذف هذه الرسالة."}, 403
    with db_lock:
        conn.execute("UPDATE messages SET deleted = 1, content = '', media_url = '' WHERE id = ?", (mid,))
        conn.commit()
    hub.push(get_chat_member_ids(conn, m_row["chat_id"]), "delete_message", {"chat_id": m_row["chat_id"], "message_id": mid})
    return {"ok": True}, 200

def toggle_star(conn, uid: int, body):
    mid = int(body.get("message_id") or 0)
    with db_lock:
        ex = conn.execute("SELECT 1 FROM starred_messages WHERE user_id = ? AND message_id = ?", (uid, mid)).fetchone()
        if ex:
            conn.execute("DELETE FROM starred_messages WHERE user_id = ? AND message_id = ?", (uid, mid))
            starred = False
        else:
            conn.execute("INSERT INTO starred_messages (user_id, message_id, created_at) VALUES (?, ?, ?)", (uid, mid, now_ts()))
            starred = True
        conn.commit()
    return {"starred": starred}, 200

def list_starred(conn, uid: int):
    rows = conn.execute(
        """SELECT m.* FROM starred_messages sm JOIN messages m ON m.id = sm.message_id
           WHERE sm.user_id = ? AND m.deleted = 0 ORDER BY sm.created_at DESC LIMIT 80""",
        (uid,)
    ).fetchall()
    return {"messages": [format_message(conn, r, uid) for r in rows]}, 200

def broadcast_typing(conn, user, body):
    cid = int(body.get("chat_id") or 0)
    others = [m for m in get_chat_member_ids(conn, cid) if m != user["id"]]
    hub.push(others, "typing", {
        "chat_id": cid, "user_id": user["id"],
        "display_name": user["display_name"], "is_typing": bool(body.get("is_typing"))
    })
    return {"ok": True}, 200

def edit_message(conn, uid: int, body):
    mid = int(body.get("message_id") or 0)
    new_content = (body.get("content") or "").strip()
    if not new_content:
        return {"error": "لا يمكن حفظ رسالة فارغة."}, 400
    m_row = conn.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
    if not m_row or m_row["sender_id"] != uid or m_row["deleted"]:
        return {"error": "لا يمكنك تعديل هذه الرسالة."}, 403
    if m_row["msg_type"] != "text":
        return {"error": "يمكن تعديل الرسائل النصية فقط."}, 400
    with db_lock:
        conn.execute("UPDATE messages SET content = ?, edited = 1 WHERE id = ?", (encrypt_text(new_content), mid))
        conn.commit()
    hub.push(get_chat_member_ids(conn, m_row["chat_id"]), "edit_message", {
        "chat_id": m_row["chat_id"],
        "message_id": mid,
        "content": new_content
    })
    return {"ok": True, "content": new_content}, 200

def forward_message(conn, uid: int, body):
    mid = int(body.get("message_id") or 0)
    target_cid = int(body.get("target_chat_id") or 0)
    m_row = conn.execute("SELECT * FROM messages WHERE id = ?", (mid,)).fetchone()
    if not m_row or m_row["deleted"]:
        return {"error": "الرسالة غير موجودة."}, 404
    if not conn.execute("SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id = ?", (m_row["chat_id"], uid)).fetchone():
        return {"error": "غير مسموح."}, 403
    if not conn.execute("SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id = ?", (target_cid, uid)).fetchone():
        return {"error": "غير مسموح بالتحويل لهذه المحادثة."}, 403

    t = now_ts()
    plain = decrypt_text(m_row["content"])
    enc_content = encrypt_text(plain) if plain else ""
    with db_lock:
        cur = conn.execute(
            """INSERT INTO messages (chat_id, sender_id, msg_type, content, media_url, media_name, forwarded, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 1, ?)""",
            (target_cid, uid, m_row["msg_type"], enc_content, m_row["media_url"], m_row["media_name"], t)
        )
        new_mid = cur.lastrowid
        conn.execute("UPDATE chat_members SET last_read_msg_id = ?, archived = 0 WHERE chat_id = ? AND user_id = ?", (new_mid, target_cid, uid))
        conn.commit()
        new_row = conn.execute("SELECT * FROM messages WHERE id = ?", (new_mid,)).fetchone()

    formatted = format_message(conn, new_row, uid)
    hub.push(get_chat_member_ids(conn, target_cid), "new_message", {"message": formatted})
    return {"message": formatted}, 201
