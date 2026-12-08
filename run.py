#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
وَصْل برو (Wasl Pro) — نقطة التشغيل الرئيسية
هيكلة معمارية معيارية متكاملة (Modular Architecture)
"""
import socketserver
from backend.config import PORT
from backend.database import init_db
from backend.router import WaslRouter

class ThreadingHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

if __name__ == "__main__":
    init_db()
    print("============================================================")
    print("  وَصْل برو (Wasl Pro) — Modular Architecture")
    print(f"  افتح المتصفح على: http://127.0.0.1:{PORT}")
    print("============================================================")
    with ThreadingHTTPServer(("0.0.0.0", PORT), WaslRouter) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nتم إيقاف خادم وَصْل برو.")
