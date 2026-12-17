"""Вхід через Google (OAuth 2.0 / OpenID Connect, Authorization Code + PKCE).

Як це працює:
  1. /auth/google — генеруємо state (захист від CSRF) і PKCE-верифікатор, кладемо їх у сесію,
     відправляємо людину на сторінку входу Google.
  2. Google повертає її на /auth/google/callback з одноразовим code.
  3. Сервер міняє code на токен напряму в Google (з GOOGLE_CLIENT_SECRET) і читає профіль:
     sub (постійний id акаунта Google), email, чи підтверджено email.
  4. Знаходимо або створюємо користувача FitCoach за sub і логінимо.

У БД не зберігаються ні токени Google, ні sub відкрито: лише HMAC від sub (сліпий індекс)
і зашифрований email. Токен Google потрібен один раз — щоб дізнатися, хто увійшов.

Налаштування (Google Cloud Console → APIs & Services → Credentials → OAuth client ID, тип «Web application»):
  GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET — з консолі;
  PUBLIC_URL — адреса сайту без «/» в кінці (https://xxx.up.railway.app). Локально можна не задавати.
  Authorized redirect URI у консолі: <PUBLIC_URL>/auth/google/callback
"""
import base64
import hashlib
import os
import secrets
from urllib.parse import urlencode

import httpx

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
PUBLIC_URL = os.getenv("PUBLIC_URL", "").strip().rstrip("/")

# Маркер у password_hash для акаунтів без пароля: verify_password для нього завжди False
GOOGLE_PASSWORD_MARKER = "!google"


class GoogleAuthError(Exception):
    pass


def is_configured() -> bool:
    return bool(CLIENT_ID and CLIENT_SECRET)


def redirect_uri(request) -> str:
    if PUBLIC_URL:
        return PUBLIC_URL + "/auth/google/callback"
    return str(request.url_for("google_callback"))


def start(session: dict, redirect_to: str) -> str:
    """Повертає URL сторінки входу Google; state і PKCE зберігає в сесії."""
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    session["google_oauth"] = {"state": state, "verifier": verifier, "redirect_uri": redirect_to}
    return AUTH_URL + "?" + urlencode({
        "client_id": CLIENT_ID,
        "redirect_uri": redirect_to,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    })


def fetch_identity(code: str, verifier: str, redirect_to: str) -> dict:
    """Міняє code на токен і повертає профіль Google: sub, email, email_verified, name."""
    with httpx.Client(timeout=15) as client:
        token = client.post(TOKEN_URL, data={
            "code": code,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "redirect_uri": redirect_to,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        })
        if token.status_code != 200:
            raise GoogleAuthError(f"token endpoint {token.status_code}")
        access_token = token.json().get("access_token")
        if not access_token:
            raise GoogleAuthError("no access_token")
        info = client.get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
        if info.status_code != 200:
            raise GoogleAuthError(f"userinfo {info.status_code}")
        return info.json()


def finish(session: dict, params: dict) -> dict:
    """Перевіряє відповідь Google на callback і повертає профіль. Кидає GoogleAuthError."""
    saved = session.pop("google_oauth", None)
    if params.get("error"):
        raise GoogleAuthError("cancelled" if params["error"] == "access_denied" else params["error"])
    state, code = params.get("state", ""), params.get("code", "")
    if not saved or not state or not secrets.compare_digest(state, saved["state"]):
        raise GoogleAuthError("state mismatch")
    if not code:
        raise GoogleAuthError("no code")
    info = fetch_identity(code, saved["verifier"], saved["redirect_uri"])
    if not info.get("sub"):
        raise GoogleAuthError("no sub")
    if not info.get("email") or not info.get("email_verified"):
        raise GoogleAuthError("email not verified")
    return info


def account_key(sub: str) -> str:
    """Що кладемо в username_hash (через blind_index). Двокрапки немає в звичайних логінах — збігу не буде."""
    return f"google:{sub}"
