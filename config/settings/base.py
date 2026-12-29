"""Ortak ayarlar. Ortama özel değerler ortam değişkenlerinden okunur (bkz. .env.example)."""

import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


def env_bool(name: str, default: bool = False) -> bool:
    return env(name, str(default)).lower() in ("1", "true", "yes", "on")


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in (env(name, default) or "").split(",") if item.strip()]


# Yerel geliştirmede .env dosyası (varsa) okunur; ortamdaki değer önceliklidir.
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    for line in _env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())

SECRET_KEY = env("SECRET_KEY")
DEBUG = False
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")
# Önümüzdeki ters vekilin (Caddy, nginx) adresleri; bkz. apps/core/middleware.py client_ip
TRUSTED_PROXIES = env_list("TRUSTED_PROXIES")
OPS_ALERT_EMAIL = env_list("OPS_ALERT_EMAIL")  # yedek alınamazsa kime haber verilsin

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    "django_htmx",
    "apps.core",
    "apps.accounts",
    "apps.tenancy",
    "apps.audit",
    "apps.property",
    "apps.people",
    "apps.ledger",
    "apps.billing",
    "apps.payments",
    "apps.expenses",
    "apps.heating",
    "apps.reports",
    "apps.imports",
    "apps.bank",
    "apps.comms",
    "apps.residents",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.RequestContextMiddleware",
    "apps.tenancy.middleware.TenantMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.tenancy.context_processors.tenant",
            ],
        },
    },
]

DATABASES = {
    "default": dj_database_url.parse(
        env("DATABASE_URL", "postgres://site_yonetim_app@localhost:5432/site_yonetim"),
        conn_max_age=60,
        conn_health_checks=True,
    )
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "tenancy:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"

# Panel kullanıcıları için iki adımlı doğrulama zorunlu
REQUIRE_2FA = True
OTP_TOTP_ISSUER = "Zilhane"
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 15 * 60
LOGIN_MAX_FAILURES_PER_IP = 30

# "Yeni yönetim oluştur": kendi kaydını açma. E-posta koduyla doğrulanır.
SIGNUP_OPEN = env_bool("SIGNUP_OPEN", True)
SIGNUP_CODE_SECONDS = 10 * 60
SIGNUP_CODE_MAX_TRIES = 5
SIGNUP_CODES_PER_EMAIL = 3  # 15 dakikada
SIGNUP_CODES_PER_EMAIL_DAILY = 10
SIGNUP_CODES_PER_IP = 10  # saatte
SIGNUP_ORGS_PER_IP = 5  # günde
SIGNUP_ORGS_PER_USER = 3  # günde

# Tanıtım sitesindeki iletişim bilgisi. Boşsa sayfada belirgin bir yer tutucu görünür.
CONTACT_EMAIL = env("CONTACT_EMAIL", "")
CONTACT_PHONE = env("CONTACT_PHONE", "")

# İndirme sayfasındaki kurulum dosyalarının adresleri. Boşsa düğme yerine "Yakında" yazar.
DESKTOP_MAC_ARM_URL = env("DESKTOP_MAC_ARM_URL", "")
DESKTOP_MAC_INTEL_URL = env("DESKTOP_MAC_INTEL_URL", "")
DESKTOP_WINDOWS_URL = env("DESKTOP_WINDOWS_URL", "")

SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

LANGUAGE_CODE = "tr"
TIME_ZONE = "Europe/Istanbul"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "Zilhane <bildirim@localhost>")

# SMS: geliştirmede konsola yazılır; canlıda sağlayıcı ayarlanana kadar gönderim kapalı.
SMS_BACKEND = env("SMS_BACKEND", "apps.comms.sms.ConsoleBackend")
RESIDENT_OTP_SECONDS = 5 * 60
RESIDENT_OTP_MAX_TRIES = 5
RESIDENT_OTP_PER_PHONE = 3  # 15 dakikada
RESIDENT_OTP_PER_IP = 10  # saatte
RESIDENT_REMEMBER_DAYS = 30
PRIVACY_NOTICE_VERSION = "2026-11"

ADMIN_URL = env("ADMIN_URL", "platform-yonetim/")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
