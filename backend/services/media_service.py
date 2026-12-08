import os
import time
import base64
import secrets
from backend.config import UPLOADS_DIR, MAX_UPLOAD_BYTES

def save_upload(body):
    filename = os.path.basename(body.get("filename") or "file.bin")
    data_b64 = body.get("data_base64") or ""
    if "," in data_b64:
        data_b64 = data_b64.split(",", 1)[1]
    raw = base64.b64decode(data_b64)
    if len(raw) > MAX_UPLOAD_BYTES:
        return {"error": "حجم الملف يتجاوز الحد المسموح (18 ميجابايت)."}, 400
    ext = os.path.splitext(filename)[1].lower()[:10] or ".bin"
    safe_name = f"{int(time.time())}_{secrets.token_hex(6)}{ext}"
    with open(os.path.join(UPLOADS_DIR, safe_name), "wb") as f:
        f.write(raw)
    return {"url": f"/uploads/{safe_name}", "name": filename}, 200
