import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "local-only-change-before-deployment")
DEBUG = os.getenv("DJANGO_DEBUG", "1") == "1"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
ALLOWED_HOSTS = os.getenv(
    "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,backend"
).split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "core.apps.CoreConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.ApiAuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

CSRF_TRUSTED_ORIGINS = os.getenv(
    "CSRF_TRUSTED_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
).split(",")

ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("POSTGRES_DB", "helpdesk"),
        "USER": os.getenv("POSTGRES_USER", "helpdesk"),
        "PASSWORD": os.getenv("POSTGRES_PASSWORD", "local-development-only"),
        "HOST": os.getenv("POSTGRES_HOST", "localhost"),
        "PORT": os.getenv("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": 60,
    }
}

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
INCOMING_MESSAGES_PER_MINUTE = max(1, int(os.getenv("INCOMING_MESSAGES_PER_MINUTE", "30")))

# Integração com o atendente de IA (webhook -> broker -> Kafka -> agente -> broker -> API)
AGENT_WEBHOOK_URL = os.getenv("AGENT_WEBHOOK_URL", "http://broker:8090/webhooks/helpdesk")
WEBHOOK_SIGNING_SECRET = os.getenv("WEBHOOK_SIGNING_SECRET", "local-webhook-secret-change-me")
WEBHOOK_TIMEOUT_SECONDS = float(os.getenv("WEBHOOK_TIMEOUT_SECONDS", "5"))
WEBHOOK_MAX_ATTEMPTS = max(1, int(os.getenv("WEBHOOK_MAX_ATTEMPTS", "12")))
AGENT_API_TOKEN = os.getenv("AGENT_API_TOKEN", "local-agent-token-change-me")
AGENT_SERVICE_USERNAME = os.getenv("AGENT_SERVICE_USERNAME", "agente-ia")
# Token usado pelos simuladores de canal (chat no app, WhatsApp, e-mail)
CHANNEL_INBOUND_TOKEN = os.getenv("CHANNEL_INBOUND_TOKEN", "local-channel-token-change-me")
CUSTOMER_REF_SALT = os.getenv("CUSTOMER_REF_SALT", "local-customer-salt-change-me")
INBOUND_MESSAGES_PER_CUSTOMER_PER_MINUTE = max(1, int(os.getenv("INBOUND_MESSAGES_PER_CUSTOMER_PER_MINUTE", "30")))
AGENT_CONTEXT_MESSAGES = 10
CUSTOMER_MEMORY_CONVERSATIONS = 3

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
}
