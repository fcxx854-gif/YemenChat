from backend.events import hub
from backend.services.auth_service import user_public
from backend.services.chat_service import get_chat_member_ids

def relay_call_signal(conn, user, body):
    cid = int(body.get("chat_id") or 0)
    if not conn.execute("SELECT 1 FROM chat_members WHERE chat_id = ? AND user_id = ?", (cid, user["id"])).fetchone():
        return {"error": "غير مسموح."}, 403
    others = [m for m in get_chat_member_ids(conn, cid) if m != user["id"]]
    hub.push(others, "call_signal", {
        "chat_id": cid,
        "signal_type": body.get("signal_type") or "",
        "is_video": bool(body.get("is_video")),
        "from_user": user_public(user),
        "data": body.get("data")
    })
    return {"ok": True}, 200
