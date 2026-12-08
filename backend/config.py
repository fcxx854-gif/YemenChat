import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "wasl_pro.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")
UPLOADS_DIR = os.path.join(BASE_DIR, "uploads")
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")
STATIC_DIR = os.path.join(BASE_DIR, "static")

PORT = int(os.environ.get("PORT", 8080))
MAX_UPLOAD_BYTES = 18 * 1024 * 1024

AVATAR_COLORS = [
    "#2563eb", "#ea580c", "#0284c7", "#7c3aed",
    "#0d9488", "#d97706", "#e11d48", "#4f46e5"
]

os.makedirs(UPLOADS_DIR, exist_ok=True)
