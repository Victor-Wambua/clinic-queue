"""Settings shared by every environment. Environment-specific files import from here."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent


def env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "clinic",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "clinic.middleware.SecurityHeadersMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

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
                "clinic.context_processors.clinic",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("DATABASE_PATH", str(BASE_DIR / "db.sqlite3")),
        "OPTIONS": {
            # Take the write lock up front so two receptionists/clinicians acting at the
            # same instant queue behind each other instead of failing with "database is locked".
            "transaction_mode": "IMMEDIATE",
            "timeout": 10,
        },
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Africa/Nairobi"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Clinic behaviour (all overridable from the environment) -------------------------------
CLINIC_NAME = os.environ.get("CLINIC_NAME", "Demo Dispensary")

# Routine patients who have waited longer than this are treated as urgent for ordering.
QUEUE_STARVATION_MINUTES = env_int("QUEUE_STARVATION_MINUTES", 45)
# A skipped patient can rejoin the queue for this long before being recorded as a no-show.
QUEUE_SKIP_GRACE_MINUTES = env_int("QUEUE_SKIP_GRACE_MINUTES", 10)
# Patients with a phone number get an SMS when they reach this position in line.
QUEUE_NOTIFY_POSITION = env_int("QUEUE_NOTIFY_POSITION", 3)
# A booked patient arriving later than slot start + this is treated as a walk-in.
APPOINTMENT_LATE_GRACE_MINUTES = env_int("APPOINTMENT_LATE_GRACE_MINUTES", 15)
# A booked patient who has not arrived this long after slot start is marked a no-show.
APPOINTMENT_NO_SHOW_MINUTES = env_int("APPOINTMENT_NO_SHOW_MINUTES", 60)

# Wait-time estimator: rolling window of recent completed consultations.
ESTIMATOR_WINDOW_SIZE = env_int("ESTIMATOR_WINDOW_SIZE", 20)
ESTIMATOR_WINDOW_DAYS = env_int("ESTIMATOR_WINDOW_DAYS", 7)
ESTIMATOR_MIN_SAMPLES = env_int("ESTIMATOR_MIN_SAMPLES", 5)

# Notifications: console | file | memory | africastalking
NOTIFIER = os.environ.get("NOTIFIER", "console")
NOTIFIER_FILE = os.environ.get("NOTIFIER_FILE", str(BASE_DIR / "outbox" / "sms.jsonl"))
AT_USERNAME = os.environ.get("AT_USERNAME", "")
AT_API_KEY = os.environ.get("AT_API_KEY", "")
AT_SENDER_ID = os.environ.get("AT_SENDER_ID", "")

# The simulated clock lets `manage.py simulate` run a day in minutes. Never enable in production.
SIMULATION_CLOCK_ENABLED = False

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
