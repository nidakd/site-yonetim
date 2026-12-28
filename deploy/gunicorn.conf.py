"""Canlı sunucu: gunicorn -c deploy/gunicorn.conf.py config.wsgi

Yalnızca bu makineden erişilir; dışarıya https'i önündeki vekil (Caddy) açar.
"""

import os

bind = os.environ.get("GUNICORN_BIND", "127.0.0.1:8000")
workers = int(os.environ.get("GUNICORN_WORKERS", "3"))
timeout = 60  # büyük Excel aktarımı
max_requests = 1000  # işlemler arada yenilenir, bellek şişmez
max_requests_jitter = 100
errorlog = "-"
accesslog = None  # istek adreslerinde kişi araması olabilir; erişim günlüğü tutulmaz (KVKK)
