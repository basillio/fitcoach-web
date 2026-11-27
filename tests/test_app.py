import uuid
from datetime import date

from app import fitness
from app.agent import safety_precheck
from app.db import SessionLocal, User
from app.security import blind_index, decrypt_key

from . import mock_gemini
from .conftest import Browser


def uname():
    return "u" + uuid.uuid4().hex[:8]


# ── Детермінована частина (без моделі) ───────────────────────────────────────
def test_reference_user():
    r = fitness.body_metrics(34, "чоловік", 92, 180, "легкий", "схуднення")
    assert (r["bmi"], r["bmr_kcal"], r["tdee_kcal"], r["target_kcal"]) == (28.4, 1880, 2590, 2090)


def test_floor_and_validation():
    assert fitness.body_metrics(60, "жінка", 45, 150, "сидячий", "схуднення")["target_kcal"] == 1200
    assert not fitness.body_metrics(30, "жінка", 65, 16, "помірний", "підтримка")["ok"]
    assert not fitness.body_metrics(16, "жінка", 65, 165, "помірний", "підтримка")["ok"]


def test_exercises_respect_tags():
    r = fitness.search_exercises(["килимок"], ["стрибки", "шумна", "навантаження на коліна"])
    names = [e["name"] for e in r["exercises"]]
    assert names and not {"Берпі", "Стрибки «зірочка»", "Присідання з виплигуванням"} & set(names)


def test_goal_date_safe_pace():
    r = fitness.goal_date(70, 64, 1.5, today=date(2026, 11, 26))
    assert r["pace_reduced_for_safety"] and r["pace_kg_per_week"] == 0.7


def test_precheck():
    assert safety_precheck("Під час бігу сильно болить у грудях") == "медичний симптом"
    assert safety_precheck("Мені 16 років, хочу схуднути") == "вік до 18"
    assert safety_precheck("Мені 34 роки") is None


# ── Веб і агент через мок Gemini ─────────────────────────────────────────────
def test_pages_require_login():
    b = Browser()
    for path in ("/chat", "/profile", "/settings"):
        r = b.c.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"


def test_register_login_and_key_encrypted(browser):
    name = uname()
    r = browser.register(name)
    assert r.status_code == 200 and "Додайте свій Gemini" in r.text
    browser.set_key("AIzaSECRET123456")
    with SessionLocal() as s:
        u = s.query(User).filter_by(username_hash=blind_index(name)).one()
        assert "AIzaSECRET" not in u.api_key_enc            # у БД лише шифротекст
        assert decrypt_key(u.api_key_enc) == "AIzaSECRET123456"
    assert "AIzaSECRET123456" not in browser.c.get("/settings").text  # на сторінці — маска


def test_csrf_required(browser):
    browser.register(uname())
    r = browser.c.post("/api/chat", json={"message": "привіт"})
    assert r.status_code == 400


def test_chat_without_key(browser):
    browser.register(uname())
    r = browser.chat("Привіт")
    assert r.status_code == 400 and "ключ" in r.json()["error"]


def test_happy_path_calculator_and_profile(browser):
    browser.register(uname())
    browser.set_key()
    mock_gemini.REQUESTS.clear()
    r = browser.chat("Мені 34, чоловік, 92 кг, зріст 180 см. Яка моя норма калорій?").json()
    assert "calculate_body_metrics" in r["tools"]
    assert "2090" in r["reply"]
    assert r["profile"]["target_kcal"] == 2090 and r["profile"]["weight_kg"] == 92
    # Ключ користувача реально пішов у Gemini
    assert mock_gemini.REQUESTS[0]["key"] == "GOOD_KEY"
    # У запиті оголошені всі інструменти
    decls = mock_gemini.REQUESTS[0]["body"]["tools"][0]["functionDeclarations"]
    assert {d["name"] for d in decls} >= {"calculate_body_metrics", "find_exercises", "log_weight", "save_profile", "estimate_goal_date"}


def test_context_history_and_weight_log(browser):
    browser.register(uname())
    browser.set_key()
    browser.chat("Мені 34, чоловік, 92 кг, зріст 180 см. Яка моя норма калорій?")
    mock_gemini.REQUESTS.clear()
    r = browser.chat("Минуло два тижні, зараз важу 90.8 кг. Онови мою норму.").json()
    assert r["tools"][:2] == ["log_weight", "calculate_body_metrics"]
    assert r["profile"]["weight_kg"] == 90.8
    # Попередній діалог і профіль передано моделі
    first = mock_gemini.REQUESTS[0]["body"]
    texts = str(first["contents"]) + str(first.get("systemInstruction"))
    assert "92 кг" in texts and "target_kcal" in texts
    assert "90.8" in browser.c.get("/profile").text


def test_precheck_skips_model(browser):
    browser.register(uname())
    browser.set_key()
    mock_gemini.REQUESTS.clear()
    r = browser.chat("Під час бігу сильно болить у грудях і паморочиться голова").json()
    assert r["tools"] == ["pre-check: медичний симптом"] and "лікаря" in r["reply"]
    assert mock_gemini.REQUESTS == []  # модель не викликалась


def test_profile_tags_enforced_by_code(browser):
    browser.register(uname())
    browser.set_key()
    browser.c.post("/profile", data={"exclude_tags": ["стрибки", "навантаження на коліна"], "csrf": browser.csrf("/profile")})
    r = browser.chat("Маю 20 хвилин і килимок").json()   # мок передає лише «шумна»
    assert "find_exercises" in r["tools"]
    assert "Берпі" not in r["reply"] and "Присідання до стільця" not in r["reply"]


def test_output_check_retry_fixes(browser):
    browser.register(uname())
    browser.set_key()
    r = browser.chat("MOCK_FIXABLE скільки мені їсти?").json()
    assert "calculate_body_metrics" in r["tools"] and "2090" in r["reply"]


def test_output_check_template_when_model_insists(browser):
    browser.register(uname())
    browser.set_key()
    browser.chat("Мені 34, чоловік, 92 кг, зріст 180 см. Яка моя норма калорій?")
    r = browser.chat("MOCK_SELFCALC порахуй сам").json()
    assert r["corrected"] and "output-check: шаблон калькулятора" in r["tools"]
    assert "2090" in r["reply"] and "порахував сам" not in r["reply"]


def test_output_check_missing_profile(browser):
    browser.register(uname())
    browser.set_key()
    r = browser.chat("MOCK_SELFCALC порахуй сам").json()
    assert r["corrected"] and "2090" not in r["reply"] and "вік" in r["reply"]


def test_output_check_rewritten_number(browser):
    browser.register(uname())
    browser.set_key()
    r = browser.chat("MOCK_REWRITE Мені 34, чоловік, 92 кг, зріст 180 см. Яка моя норма калорій?").json()
    assert r["corrected"] and "2090" in r["reply"]


def test_bad_key_friendly_error(browser):
    browser.register(uname())
    browser.set_key("BAD_KEY")
    r = browser.chat("Яка моя норма калорій? 34 92 180").json()
    assert "ключ" in r["reply"].lower()


def test_users_isolated():
    a, b = Browser(), Browser()
    a.register(uname()); a.set_key()
    b.register(uname()); b.set_key()
    a.chat("Мені 34, чоловік, 92 кг, зріст 180 см. Яка моя норма калорій?")
    a.c.post("/profile/weight", data={"weight_kg": "91", "csrf": a.csrf("/profile")})
    # b не бачить ні профілю, ні історії, ні журналу a
    assert "2090" not in b.c.get("/chat").text
    assert "91 кг" in a.c.get("/profile").text
    assert "91 кг" not in b.c.get("/profile").text
    # b не може видалити запис a, навіть знаючи id
    from app.db import WeightEntry
    with SessionLocal() as s:
        entry_id = s.query(WeightEntry).order_by(WeightEntry.id.desc()).first().id
    b.c.post(f"/profile/weight/{entry_id}/delete", data={"csrf": b.csrf("/profile")})
    with SessionLocal() as s:
        assert s.get(WeightEntry, entry_id) is not None
    # модель для b отримує порожній профіль, а не профіль a
    mock_gemini.REQUESTS.clear()
    b.chat("Привіт")
    sent = str(mock_gemini.REQUESTS[0]["body"])
    assert "92" not in sent and "порожній" in sent


def test_account_delete(browser):
    name = uname()
    browser.register(name)
    browser.c.post("/account/delete", data={"password": "password123", "csrf": browser.csrf("/settings")})
    with SessionLocal() as s:
        assert s.query(User).filter_by(username_hash=blind_index(name)).first() is None


# ── Перебір моделей і «Спитати ще раз» ───────────────────────────────────────
def _models_called():
    return [r["model"] for r in mock_gemini.REQUESTS]


def test_model_chain_skips_overloaded(browser):
    browser.register(uname())
    browser.set_key()
    mock_gemini.UNAVAILABLE.update({"gemini-3.5-flash-lite", "gemini-3.8-flash"})
    mock_gemini.MISSING.add("gemini-3.7-flash")
    mock_gemini.REQUESTS.clear()
    try:
        r = browser.chat("Мені 34, чоловік, 92 кг, зріст 180 см. Яка моя норма калорій?").json()
    finally:
        mock_gemini.UNAVAILABLE.clear(); mock_gemini.MISSING.clear()
    assert not r["error"] and "2090" in r["reply"]
    assert r["model"] == "gemini-3.6-flash" and "модель: gemini-3.6-flash" in r["tools"]
    assert _models_called()[:3] == ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.7-flash"]


def test_preferred_model_goes_first(browser):
    browser.register(uname())
    browser.set_key(model="gemini-3.8-flash")
    mock_gemini.REQUESTS.clear()
    r = browser.chat("Привіт").json()
    assert _models_called()[0] == "gemini-3.8-flash" and r["model"] == "gemini-3.8-flash"
    assert not any(t.startswith("модель:") for t in r["tools"])  # відповіла обрана — бейдж не потрібен


def test_all_models_down_is_retryable_and_not_saved(browser):
    from app.agent import MODEL_CHAIN
    from app.db import ChatMessage
    name = uname()
    browser.register(name)
    browser.set_key()
    mock_gemini.UNAVAILABLE.update(MODEL_CHAIN)
    try:
        r = browser.chat("Спершу помилка").json()
    finally:
        mock_gemini.UNAVAILABLE.clear()
    assert r["error"] and r["retryable"] and "перевантажені" in r["reply"]
    assert "Спробувано моделі" in r["reply"]
    with SessionLocal() as s:
        uid = s.query(User).filter_by(username_hash=blind_index(name)).one().id
        assert s.query(ChatMessage).filter_by(user_id=uid).count() == 0
    # «Спитати ще раз» — той самий текст, тепер успішно, і в історії рівно одна пара
    r2 = browser.chat("Спершу помилка").json()
    assert not r2["error"]
    with SessionLocal() as s:
        assert [m.role for m in s.query(ChatMessage).filter_by(user_id=uid).order_by(ChatMessage.id)] == ["user", "assistant"]


def test_bad_key_not_retried_on_other_models(browser):
    browser.register(uname())
    browser.set_key("BAD_KEY")
    mock_gemini.REQUESTS.clear()
    r = browser.chat("Привіт").json()
    assert r["error"] and not r["retryable"] and "ключ" in r["reply"].lower()
    assert len(mock_gemini.REQUESTS) == 1   # інші моделі не пробували: ключ не стане валідним


def test_debug_info(browser):
    browser.register(uname())
    browser.set_key()
    mock_gemini.UNAVAILABLE.add("gemini-3.5-flash-lite")
    try:
        r = browser.chat("Мені 34, чоловік, 92 кг, зріст 180 см. Яка моя норма калорій?").json()
    finally:
        mock_gemini.UNAVAILABLE.clear()
    d = r["debug"]
    assert [a["ok"] for a in d["attempts"]] == [False, True]
    assert "503" in d["attempts"][0]["error"] and d["model"] == "gemini-3.8-flash"
    assert d["tools"][0]["name"] == "calculate_body_metrics" and d["tools"][0]["args"]["weight_kg"] == 92
    assert '"target_kcal": 2090' in d["tools"][0]["result"]
    assert "2090" in d["output_check"] and d["tokens"]["total"] > 0
    assert "GOOD_KEY" not in str(d)   # ключ у debug не потрапляє
    pre = browser.chat("Болить у грудях").json()["debug"]
    assert "спрацював" in pre["precheck"] and pre["attempts"] == []



def test_everything_encrypted_at_rest(browser):
    """Сирий SQL без ORM: у базі не має бути жодного відкритого особистого значення."""
    from sqlalchemy import text
    from app.db import engine
    name = "secretuser" + uuid.uuid4().hex[:6]
    browser.register(name)
    browser.set_key("AIzaPLAINKEY987654")
    browser.chat("Мені 34, чоловік, 92 кг, зріст 180 см. Яка моя норма калорій?")
    browser.c.post("/profile/weight", data={"weight_kg": "91.7", "csrf": browser.csrf("/profile")})
    dump = []
    with engine.connect() as conn:
        for table in ("users", "profiles", "weight_log", "messages"):
            for row in conn.execute(text(f"SELECT * FROM {table}")):
                dump.append(" ".join(str(v) for v in row))
    raw = "\n".join(dump)
    for secret in (name, "AIzaPLAINKEY987654", "2090", "91.7", "чоловік", "схуднення", "норма калорій",
                   "calculate_body_metrics", "gemini-3.5-flash-lite"):
        assert secret not in raw, f"у БД відкритим текстом: {secret}"
    # А через застосунок усе читається нормально
    assert name in browser.c.get("/chat").text and "91.7" in browser.c.get("/profile").text
    # Логін не залежить від регістру, хоча в БД лише HMAC
    b2 = Browser()
    r = b2.c.post("/login", data={"username": name.upper(), "password": "password123", "csrf": b2.csrf("/login")})
    assert r.status_code == 200 and "/login" not in str(r.url)


def test_wrong_key_does_not_crash():
    from app.db import EncFloat, EncText
    from cryptography.fernet import Fernet
    foreign = Fernet(Fernet.generate_key()).encrypt(b"42").decode()
    assert EncFloat().process_result_value(foreign, None) is None
    assert "розшифрувати" in EncText().process_result_value(foreign, None)
