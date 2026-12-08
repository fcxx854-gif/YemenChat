from backend.database import db_lock
from backend.events import hub
from backend.security import now_ts
from backend.services import chat_service

def _get_contact_ids(conn, uid: int):
    rows = conn.execute(
        """SELECT DISTINCT cm2.user_id
           FROM chat_members cm1
           JOIN chat_members cm2 ON cm1.chat_id = cm2.chat_id
           WHERE cm1.user_id = ?""",
        (uid,)
    ).fetchall()
    ids = {r["user_id"] for r in rows}
    ids.add(uid)
    return ids

def list_statuses(conn, uid: int):
    allowed = _get_contact_ids(conn, uid)
    placeholders = ",".join("?" for _ in allowed)
    rows = conn.execute(
        f"""SELECT s.*, u.username, u.display_name, u.avatar_url, u.avatar_color
            FROM statuses s JOIN users u ON u.id = s.user_id
            WHERE s.expires_at > ? AND s.user_id IN ({placeholders})
            ORDER BY s.created_at ASC""",
        (now_ts(), *allowed)
    ).fetchall()
    grouped = {}
    for r in rows:
        suid = r["user_id"]
        sid = r["id"]
        likes_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM status_likes WHERE status_id = ?",
            (sid,)
        ).fetchone()["cnt"]
        liked_by_me = conn.execute(
            "SELECT 1 FROM status_likes WHERE status_id = ? AND user_id = ?",
            (sid, uid)
        ).fetchone() is not None

        if suid not in grouped:
            grouped[suid] = {
                "user_id": suid, "username": r["username"],
                "display_name": r["display_name"], "avatar_url": r["avatar_url"],
                "avatar_color": r["avatar_color"], "is_me": suid == uid, "items": []
            }
        grouped[suid]["items"].append({
            "id": sid, "status_type": r["status_type"],
            "content": r["content"], "media_url": r["media_url"],
            "bg_color": r["bg_color"], "created_at": r["created_at"],
            "likes_count": likes_count, "liked_by_me": liked_by_me
        })
    result = sorted(grouped.values(), key=lambda x: (not x["is_me"], -x["items"][-1]["created_at"]))
    return {"statuses": result}, 200

def create_status(conn, uid: int, body):
    s_type = body.get("status_type") or "text"
    if s_type not in ("text", "image", "video", "audio"):
        s_type = "text"
    content = (body.get("content") or "").strip()[:300]
    media_url = (body.get("media_url") or "").strip()
    bg_color = body.get("bg_color") or "#c2410c"
    if not content and not media_url:
        return {"error": "اكتب نصاً أو اختر صورة أو فيديو أو صوتاً للحالة."}, 400
    t = now_ts()
    with db_lock:
        conn.execute(
            "INSERT INTO statuses (user_id, status_type, content, media_url, bg_color, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (uid, s_type, content, media_url, bg_color, t, t + 86400)
        )
        conn.commit()
    contacts = list(_get_contact_ids(conn, uid))
    hub.push(contacts, "new_status", {"user_id": uid})
    return {"ok": True}, 201

def toggle_like(conn, uid: int, body):
    sid = int(body.get("status_id") or 0)
    st_row = conn.execute("SELECT * FROM statuses WHERE id = ? AND expires_at > ?", (sid, now_ts())).fetchone()
    if not st_row:
        return {"error": "الحالة غير موجودة أو منتهية."}, 404
    with db_lock:
        ex = conn.execute(
            "SELECT 1 FROM status_likes WHERE status_id = ? AND user_id = ?",
            (sid, uid)
        ).fetchone()
        if ex:
            conn.execute("DELETE FROM status_likes WHERE status_id = ? AND user_id = ?", (sid, uid))
            liked = False
        else:
            conn.execute(
                "INSERT INTO status_likes (status_id, user_id, created_at) VALUES (?, ?, ?)",
                (sid, uid, now_ts())
            )
            liked = True
        conn.commit()
    likes_count = conn.execute("SELECT COUNT(*) AS cnt FROM status_likes WHERE status_id = ?", (sid,)).fetchone()["cnt"]
    hub.push([st_row["user_id"], uid], "new_status", {"status_id": sid, "likes_count": likes_count})
    return {"liked": liked, "likes_count": likes_count}, 200

def reply_status(conn, user, body):
    uid = user["id"]
    sid = int(body.get("status_id") or 0)
    reply_text = (body.get("content") or "").strip()
    if not reply_text:
        return {"error": "اكتب ردك على الحالة أولاً."}, 400
    st_row = conn.execute(
        "SELECT s.*, u.username, u.display_name FROM statuses s JOIN users u ON u.id = s.user_id WHERE s.id = ?",
        (sid,)
    ).fetchone()
    if not st_row:
        return {"error": "الحالة غير موجودة."}, 404
    if st_row["user_id"] == uid:
        return {"error": "لا يمكنك الرد على حالتك الخاصة."}, 400

    dc_data, dc_code = chat_service.create_direct_chat(conn, uid, {"username": st_row["username"]})
    if dc_code >= 400:
        return dc_data, dc_code
    cid = dc_data["chat_id"]

    snippet = st_row["content"] or (
        "📷 صورة حالة" if st_row["status_type"] == "image"
        else "🎥 فيديو حالة" if st_row["status_type"] == "video"
        else "🎤 صوت حالة"
    )
    if len(snippet) > 60:
        snippet = snippet[:57] + "..."
    full_msg = f"↩️ رد على حالتك «{snippet}»:\n{reply_text}"
    msg_data, msg_code = chat_service.send_message(conn, uid, {
        "chat_id": cid,
        "msg_type": "text",
        "content": full_msg
    })
    if msg_code >= 400:
        return msg_data, msg_code
    return {"ok": True, "chat_id": cid, "message": msg_data["message"]}, 201

def reshare_status(conn, uid: int, body):
    sid = int(body.get("status_id") or 0)
    target_cid = int(body.get("target_chat_id") or 0)
    st_row = conn.execute(
        "SELECT s.*, u.display_name FROM statuses s JOIN users u ON u.id = s.user_id WHERE s.id = ?",
        (sid,)
    ).fetchone()
    if not st_row:
        return {"error": "الحالة غير موجودة."}, 404

    if target_cid > 0:
        prefix = f"🔁 حالة مشارَكة من {st_row['display_name']}"
        content = f"{prefix}\n{st_row['content']}" if st_row["content"] else prefix
        msg_type = st_row["status_type"] if st_row["status_type"] in ("image", "video", "audio") and st_row["media_url"] else "text"
        return chat_service.send_message(conn, uid, {
            "chat_id": target_cid,
            "msg_type": msg_type,
            "content": content,
            "media_url": st_row["media_url"] or ""
        })

    # Reshare directly to own status
    t = now_ts()
    with db_lock:
        conn.execute(
            "INSERT INTO statuses (user_id, status_type, content, media_url, bg_color, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (uid, st_row["status_type"], st_row["content"], st_row["media_url"], st_row["bg_color"], t, t + 86400)
        )
        conn.commit()
    contacts = list(_get_contact_ids(conn, uid))
    hub.push(contacts, "new_status", {"user_id": uid})
    return {"ok": True, "shared_to": "status"}, 201
