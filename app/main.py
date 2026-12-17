"""Веб-застосунок FitCoach (FastAPI).

Кожен користувач реєструється, вводить власний Gemini-ключ і має свій профіль,
журнал ваги та історію чату. Усі запити до БД фільтруються за user_id із сесії.
"""
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

os.environ.setdefault("AGNO_TELEMETRY", "false")

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy import delete, select
from starlette.middleware.sessions import SessionMiddleware

from . import agent as fc_agent
from . import google_auth
from . import fitness
from .db import (ChatMessage, Profile, SessionLocal, User, WeightEntry, get_or_create_profile,
                 init_db, split_list)
from .security import (APP_SECRET, HAS_ENCRYPTION_KEY, IS_DEV_SECRET, blind_index, decrypt_key, encrypt_key, hash_password, mask_key,
                       verify_password)

BASE_DIR = Path(__file__).parent
MODEL_CHOICES = fc_agent.MODEL_CHAIN
MAX_MESSAGE_CHARS = 2000
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "").strip()                   # для політики конфіденційності
SITE_VERIFICATION = os.getenv("GOOGLE_SITE_VERIFICATION", "").strip()   # код з Google Search Console

@asynccontextmanager
async def lifespan(_app):
    if os.getenv("RAILWAY_ENVIRONMENT"):
        if IS_DEV_SECRET:
            raise RuntimeError("Задайте змінну APP_SECRET у Railway: без неї сесії не захищені.")
        if not HAS_ENCRYPTION_KEY:
            raise RuntimeError("Задайте змінну ENCRYPTION_KEY у Railway: нею шифруються всі дані користувачів.")
    init_db()
    yield


app = FastAPI(title="FitCoach", docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=APP_SECRET,
    session_cookie="fitcoach_session",
    max_age=60 * 60 * 24 * 14,
    same_site="lax",
    https_only=os.getenv("COOKIE_SECURE", "false").lower() == "true",
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def _fmt_num(value):
    # 180.0 -> 180, 90.8 -> 90.8
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() else str(value)


templates.env.filters["num"] = _fmt_num


# ── Допоміжне ────────────────────────────────────────────────────────────────
def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def check_csrf(request: Request, token: str | None):
    if not token or not secrets.compare_digest(token, request.session.get("csrf", "")):
        raise HTTPException(status_code=400, detail="Сесія застаріла. Оновіть сторінку і спробуйте ще раз.")


def current_user(request: Request) -> User | None:
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    with SessionLocal() as s:
        return s.get(User, user_id)


def require_user(request: Request) -> User:
    user = current_user(request)
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return user


def render(request: Request, name: str, **ctx):
    ctx.setdefault("user", current_user(request))
    ctx["csrf"] = csrf_token(request)
    ctx.setdefault("google_enabled", google_auth.is_configured())
    ctx["contact_email"] = CONTACT_EMAIL
    ctx["site_verification"] = SITE_VERIFICATION
    return templates.TemplateResponse(request, name, ctx)


def redirect(url: str):
    return RedirectResponse(url, status_code=303)


# ── Сторінки входу ───────────────────────────────────────────────────────────
@app.get("/", include_in_schema=False)
def index(request: Request):
    # Публічна головна сторінка (потрібна Google для перевірки бренду); залогінених — одразу в чат
    if current_user(request):
        return redirect("/chat")
    return render(request, "home.html")


@app.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request):
    return render(request, "privacy.html", updated="17.12.2026")


@app.get("/terms", response_class=HTMLResponse)
def terms(request: Request):
    return render(request, "terms.html", updated="17.12.2026")


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request):
    return render(request, "auth.html", mode="register", error=None)


@app.post("/register")
def register(request: Request, username: str = Form(...), password: str = Form(...), csrf: str = Form(None)):
    check_csrf(request, csrf)
    username = username.strip().lower()
    error = None
    if not (3 <= len(username) <= 40) or not username.replace("_", "").replace("-", "").replace(".", "").isalnum():
        error = "Логін: 3–40 символів, літери, цифри, «_», «-», «.»."
    elif len(password) < 8:
        error = "Пароль має бути не коротшим за 8 символів."
    with SessionLocal.begin() as s:
        if not error and s.scalar(select(User).where(User.username_hash == blind_index(username))):
            error = "Такий логін уже зайнятий."
        if error:
            return render(request, "auth.html", mode="register", error=error)
        user = User(username=username, username_hash=blind_index(username), password_hash=hash_password(password))
        s.add(user)
        s.flush()
        get_or_create_profile(s, user.id)
        user_id = user.id
    request.session.clear()
    request.session["user_id"] = user_id
    return redirect("/settings?welcome=1")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, error: str = ""):
    return render(request, "auth.html", mode="login", error=error or None)


@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), csrf: str = Form(None)):
    check_csrf(request, csrf)
    with SessionLocal() as s:
        user = s.scalar(select(User).where(User.username_hash == blind_index(username)))
    if not user or not verify_password(password, user.password_hash):
        return render(request, "auth.html", mode="login", error="Невірний логін або пароль.")
    request.session.clear()
    request.session["user_id"] = user.id
    return redirect("/chat" if user.api_key_enc else "/settings")


# ── Вхід через Google ────────────────────────────────────────────────────────
GOOGLE_ERRORS = {
    "cancelled": "Вхід через Google скасовано.",
    "email not verified": "У вашому акаунті Google email не підтверджено.",
}


@app.get("/auth/google")
def google_login(request: Request):
    if not google_auth.is_configured():
        return redirect("/login?error=Вхід через Google не налаштовано на сервері")
    return RedirectResponse(google_auth.start(request.session, google_auth.redirect_uri(request)), status_code=302)


@app.get("/auth/google/callback", name="google_callback")
def google_callback(request: Request):
    if not google_auth.is_configured():
        return redirect("/login")
    try:
        info = google_auth.finish(request.session, dict(request.query_params))
    except google_auth.GoogleAuthError as e:
        msg = GOOGLE_ERRORS.get(str(e), "Не вдалося увійти через Google. Спробуйте ще раз.")
        return redirect("/login?error=" + msg)
    except Exception:
        return redirect("/login?error=Google зараз недоступний. Спробуйте ще раз.")

    key = blind_index(google_auth.account_key(info["sub"]))
    with SessionLocal.begin() as s:
        user = s.scalar(select(User).where(User.username_hash == key))
        if user is None:
            user = User(username=info["email"], username_hash=key,
                        password_hash=google_auth.GOOGLE_PASSWORD_MARKER)
            s.add(user)
            s.flush()
            get_or_create_profile(s, user.id)
        elif user.username != info["email"]:
            user.username = info["email"]   # email у Google змінився — оновлюємо підпис
        user_id, has_key = user.id, bool(user.api_key_enc)
    request.session.clear()   # нова сесія після входу: захист від session fixation
    request.session["user_id"] = user_id
    return redirect("/chat" if has_key else "/settings?welcome=1")


@app.post("/logout")
def logout(request: Request, csrf: str = Form(None)):
    check_csrf(request, csrf)
    request.session.clear()
    return redirect("/login")


# ── Чат ──────────────────────────────────────────────────────────────────────
@app.get("/chat", response_class=HTMLResponse)
def chat_page(request: Request, user: User = Depends(require_user)):
    with SessionLocal() as s:
        rows = s.scalars(select(ChatMessage).where(ChatMessage.user_id == user.id).order_by(ChatMessage.id)).all()
        profile = s.get(Profile, user.id)
    history = [{"role": m.role, "content": m.content, "tools": split_list(m.tools)} for m in rows]
    return render(request, "chat.html", history=history, has_key=bool(user.api_key_enc),
                  profile=profile.as_dict() if profile else {})


class ChatIn(BaseModel):
    message: str


@app.post("/api/chat")
def api_chat(request: Request, body: ChatIn, user: User = Depends(require_user)):
    check_csrf(request, request.headers.get("X-CSRF-Token"))
    text = body.message.strip()
    if not text:
        return JSONResponse({"error": "Порожнє повідомлення."}, status_code=400)
    if len(text) > MAX_MESSAGE_CHARS:
        return JSONResponse({"error": f"Повідомлення задовге (максимум {MAX_MESSAGE_CHARS} символів)."}, status_code=400)
    api_key = decrypt_key(user.api_key_enc)
    if not api_key:
        return JSONResponse({"error": "Спершу додайте свій Gemini API-ключ у «Налаштуваннях»."}, status_code=400)

    reply = fc_agent.answer(user.id, api_key, user.model_id, text)

    api_failed = reply.fixed and "помилка API" in reply.tools
    with SessionLocal.begin() as s:
        # Помилку API в історію не пишемо взагалі: «Спитати ще раз» надішле те саме повідомлення,
        # і в історії не буде ні дубля, ні «осиротілого» запитання без відповіді
        if not api_failed:
            s.add(ChatMessage(user_id=user.id, role="user", content=text))
            s.add(ChatMessage(user_id=user.id, role="assistant", content=reply.text,
                              tools=",".join(reply.tools), is_fixed=reply.fixed))
        profile = s.get(Profile, user.id)
        profile_data = profile.as_dict() if profile else {}
    return {"reply": reply.text, "tools": reply.tools, "corrected": reply.corrected, "profile": profile_data,
            "error": api_failed, "retryable": reply.retryable, "model": reply.model, "debug": reply.debug}


@app.post("/chat/clear")
def chat_clear(request: Request, csrf: str = Form(None), user: User = Depends(require_user)):
    check_csrf(request, csrf)
    with SessionLocal.begin() as s:
        s.execute(delete(ChatMessage).where(ChatMessage.user_id == user.id))
    return redirect("/chat")


# ── Профіль і журнал ваги ────────────────────────────────────────────────────
@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request, user: User = Depends(require_user), saved: int = 0, error: str = ""):
    with SessionLocal() as s:
        profile = get_or_create_profile(s, user.id)
        s.commit()
        log = s.scalars(select(WeightEntry).where(WeightEntry.user_id == user.id)
                        .order_by(WeightEntry.created_at.desc())).all()
        data = profile.as_dict()
    metrics = None
    if all(data.get(k) is not None for k in ("age", "sex", "height_cm", "weight_kg", "activity_level", "goal")):
        metrics = fitness.body_metrics(data["age"], data["sex"], data["weight_kg"], data["height_cm"],
                                       data["activity_level"], data["goal"])
    return render(request, "profile.html", p=data, log=log, metrics=metrics, saved=saved, error=error,
                  sexes=fitness.SEXES, activities=fitness.ACTIVITY_LEVELS, goals=fitness.GOALS,
                  equipment=fitness.EQUIPMENT, tags=fitness.TAGS)


def _num(value: str, cast):
    value = (value or "").strip().replace(",", ".")
    return cast(float(value)) if value else None


@app.post("/profile")
async def profile_save(request: Request, user: User = Depends(require_user)):
    form = await request.form()
    check_csrf(request, form.get("csrf"))
    try:
        age = _num(form.get("age"), int)
        height = _num(form.get("height_cm"), float)
        weight = _num(form.get("weight_kg"), float)
    except ValueError:
        return redirect("/profile?error=Вік, зріст і вага мають бути числами")
    errors = []
    if age is not None and not 18 <= age <= 80:
        errors.append("вік 18–80")
    if height is not None and not 100 <= height <= 250:
        errors.append("зріст 100–250 см")
    if weight is not None and not 30 <= weight <= 300:
        errors.append("вага 30–300 кг")
    if errors:
        return redirect("/profile?error=Перевірте: " + ", ".join(errors))

    def pick(name, allowed):
        v = form.get(name) or None
        return v if v in allowed else None

    with SessionLocal.begin() as s:
        p = get_or_create_profile(s, user.id)
        weight_changed = weight is not None and weight != p.weight_kg
        p.age, p.height_cm, p.weight_kg = age, height, weight
        p.sex = pick("sex", fitness.SEXES)
        p.activity_level = pick("activity_level", fitness.ACTIVITY_LEVELS)
        p.goal = pick("goal", fitness.GOALS)
        p.equipment = ",".join(e for e in form.getlist("equipment") if e in fitness.EQUIPMENT)
        p.exclude_tags = ",".join(t for t in form.getlist("exclude_tags") if t in fitness.TAGS)
        if weight_changed:
            s.add(WeightEntry(user_id=user.id, weight_kg=weight))
        if p.is_complete():
            r = fitness.body_metrics(p.age, p.sex, p.weight_kg, p.height_cm, p.activity_level, p.goal)
            if r["ok"]:
                p.target_kcal, p.bmi = r["target_kcal"], r["bmi"]
    return redirect("/profile?saved=1")


@app.post("/profile/weight")
def weight_add(request: Request, weight_kg: str = Form(...), csrf: str = Form(None), user: User = Depends(require_user)):
    check_csrf(request, csrf)
    try:
        w = _num(weight_kg, float)
    except ValueError:
        w = None
    if w is None or not 30 <= w <= 300:
        return redirect("/profile?error=Вага має бути в межах 30–300 кг")
    with SessionLocal.begin() as s:
        s.add(WeightEntry(user_id=user.id, weight_kg=w))
        p = get_or_create_profile(s, user.id)
        p.weight_kg = w
        if p.is_complete():
            r = fitness.body_metrics(p.age, p.sex, p.weight_kg, p.height_cm, p.activity_level, p.goal)
            if r["ok"]:
                p.target_kcal, p.bmi = r["target_kcal"], r["bmi"]
    return redirect("/profile?saved=1")


@app.post("/profile/weight/{entry_id}/delete")
def weight_delete(request: Request, entry_id: int, csrf: str = Form(None), user: User = Depends(require_user)):
    check_csrf(request, csrf)
    with SessionLocal.begin() as s:
        # user_id у фільтрі: чужий запис видалити неможливо, навіть знаючи його id
        s.execute(delete(WeightEntry).where(WeightEntry.id == entry_id, WeightEntry.user_id == user.id))
    return redirect("/profile")


# ── Налаштування: ключ і модель ──────────────────────────────────────────────
@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, user: User = Depends(require_user), welcome: int = 0, saved: int = 0,
                  error: str = ""):
    return render(request, "settings.html", masked=mask_key(decrypt_key(user.api_key_enc)),
                  is_google=user.password_hash == google_auth.GOOGLE_PASSWORD_MARKER,
                  has_key=bool(user.api_key_enc), model_id=user.model_id, models=MODEL_CHOICES,
                  welcome=welcome, saved=saved, error=error)


@app.post("/settings")
def settings_save(request: Request, api_key: str = Form(""), model_id: str = Form(""), custom_model: str = Form(""),
                  csrf: str = Form(None), user: User = Depends(require_user)):
    check_csrf(request, csrf)
    chosen = (custom_model or model_id or "").strip()
    with SessionLocal.begin() as s:
        u = s.get(User, user.id)
        if api_key.strip():
            u.api_key_enc = encrypt_key(api_key.strip())
        if chosen and len(chosen) <= 80 and all(c.isalnum() or c in "-._" for c in chosen):
            u.model_id = chosen
    return redirect("/settings?saved=1")


@app.post("/settings/delete-key")
def settings_delete_key(request: Request, csrf: str = Form(None), user: User = Depends(require_user)):
    check_csrf(request, csrf)
    with SessionLocal.begin() as s:
        s.get(User, user.id).api_key_enc = None
    return redirect("/settings?saved=1")


@app.post("/account/delete")
def account_delete(request: Request, password: str = Form(""), confirm: str = Form(""), csrf: str = Form(None),
                   user: User = Depends(require_user)):
    check_csrf(request, csrf)
    if user.password_hash == google_auth.GOOGLE_PASSWORD_MARKER:
        # У Google-акаунта немає пароля: підтвердження — ввести свій email
        if confirm.strip().lower() != (user.username or "").lower():
            return redirect("/settings?error=Email не збігається: акаунт не видалено")
    elif not verify_password(password, user.password_hash):
        return redirect("/settings?error=Невірний пароль: акаунт не видалено")
    with SessionLocal.begin() as s:
        for model in (ChatMessage, WeightEntry, Profile):
            s.execute(delete(model).where(model.user_id == user.id))
        s.execute(delete(User).where(User.id == user.id))
    request.session.clear()
    return redirect("/register")
