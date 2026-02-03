import os

SQLITE_PATH = os.getenv("SQLITE_PATH", "./data/debts.sqlite3")

APP_PORT = int(os.getenv("APP_PORT", "8080"))

# ВАЖНО: поменяй на свою длинную строку в .env
COOKIE_SECRET = os.getenv("COOKIE_SECRET", "change-me-please-to-long-random-string")
