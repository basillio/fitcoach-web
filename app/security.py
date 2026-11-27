"""Безпека даних FitCoach.

- Паролі: scrypt із сіллю (не розшифровуються в принципі).
- УСІ дані користувачів у БД (логін, профіль, вага, чат, Gemini-ключ) шифруються
  Fernet (AES-128-CBC + HMAC-SHA256) на рівні застосунку. У дампі бази — лише шифротекст.
- Логін для пошуку зберігається ще й як HMAC-хеш (сліпий індекс): за ним знаходимо
  користувача, не зберігаючи логін відкрито.

Ключі:
  ENCRYPTION_KEY — головний ключ (згенеруйте: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())").
                   Можна кілька через кому для ротації: новий першим, старі — далі (старі лише розшифровують).
  APP_SECRET     — підпис cookie сесії. Якщо ENCRYPTION_KEY не задано (локально), ключ шифрування
                   виводиться з APP_SECRET.
Втрата ENCRYPTION_KEY = втрата всіх даних користувачів. Збережіть його в менеджері паролів.
"""
import base64
import hashlib
import hmac
import os
import secrets

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

APP_SECRET = os.getenv("APP_SECRET") or "dev-secret-change-me"
IS_DEV_SECRET = APP_SECRET == "dev-secret-change-me"

_raw_keys = [k.strip() for k in (os.getenv("ENCRYPTION_KEY") or "").split(",") if k.strip()]
HAS_ENCRYPTION_KEY = bool(_raw_keys)
if not _raw_keys:
    _raw_keys = [base64.urlsafe_b64encode(hashlib.sha256(("fernet:" + APP_SECRET).encode()).digest()).decode()]

_fernet = MultiFernet([Fernet(k.encode()) for k in _raw_keys])
# Окремий ключ для сліпого індексу, похідний від головного (щоб не використовувати один ключ для двох цілей)
_index_key = hashlib.sha256(("blind-index:" + _raw_keys[-1]).encode()).digest()

_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}


# ── Паролі ───────────────────────────────────────────────────────────────────
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **_SCRYPT)
    return hmac.compare_digest(digest.hex(), digest_hex)


# ── Шифрування даних ─────────────────────────────────────────────────────────
def encrypt(value: str) -> str:
    return _fernet.encrypt(value.encode()).decode()


def decrypt(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _fernet.decrypt(token.encode()).decode()
    except InvalidToken:
        return None  # інший ключ або пошкоджені дані


def blind_index(value: str) -> str:
    """Детермінований HMAC для пошуку за значенням без його зберігання (логін)."""
    return hmac.new(_index_key, value.strip().lower().encode(), hashlib.sha256).hexdigest()


# Gemini-ключ користувача: та сама схема, окремі імена для читабельності коду
def encrypt_key(api_key: str) -> str:
    return encrypt(api_key)


def decrypt_key(token: str | None) -> str | None:
    return decrypt(token)


def mask_key(api_key: str | None) -> str:
    if not api_key:
        return ""
    return api_key[:4] + "…" + api_key[-4:] if len(api_key) > 10 else "…"
