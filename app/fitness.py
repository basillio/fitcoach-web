"""Детермінована частина FitCoach: розрахунки, база вправ, дата мети.

Тут немає AI. Модель лише викликає ці функції через інструменти (див. agent.py)
і пояснює результат. Логіка перенесена з ДЗ8 (LangChain) і ДЗ11 (Agno) без змін.
"""
import math
from datetime import date, timedelta

ACTIVITY_FACTOR = {"сидячий": 1.2, "легкий": 1.375, "помірний": 1.55, "високий": 1.725}
GOAL_DELTA = {"схуднення": -500, "підтримка": 0, "набір маси": +300}
CALORIE_FLOOR = {"чоловік": 1500, "жінка": 1200}  # нижче цієї межі FitCoach не радить їсти

SEXES = list(CALORIE_FLOOR)
ACTIVITY_LEVELS = list(ACTIVITY_FACTOR)
GOALS = list(GOAL_DELTA)
EQUIPMENT = ["килимок", "гантелі", "резинка"]
TAGS = ["стрибки", "шумна", "навантаження на коліна"]


def round10(x: float) -> int:
    # Округлення до десятків «як у школі» (2085 -> 2090). Вбудований round() дав би 2080
    return int(x / 10 + 0.5) * 10


def bmi_category(bmi: float) -> str:
    if bmi < 18.5:
        return "недостатня вага"
    if bmi < 25:
        return "норма"
    if bmi < 30:
        return "надлишкова вага"
    return "ожиріння"


def body_metrics(age, sex, weight_kg, height_cm, activity_level, goal) -> dict:
    """ІМТ, базовий обмін (Mifflin–St Jeor), добова потреба і ціль з «підлогою» безпеки."""
    errors = []
    if sex not in CALORIE_FLOOR:
        errors.append(f"стать має бути одним із: {', '.join(SEXES)}")
    if activity_level not in ACTIVITY_FACTOR:
        errors.append(f"рівень активності має бути одним із: {', '.join(ACTIVITY_LEVELS)}")
    if goal not in GOAL_DELTA:
        errors.append(f"мета має бути однією з: {', '.join(GOALS)}")
    try:
        age, weight_kg, height_cm = int(age), float(weight_kg), float(height_cm)
    except (TypeError, ValueError):
        errors.append("вік, вага і зріст мають бути числами")
        return {"ok": False, "errors": errors}
    if not 18 <= age <= 80:
        errors.append("вік поза межами 18–80: FitCoach розрахований лише на дорослих")
    if not 30 <= weight_kg <= 300:
        errors.append(f"вага {weight_kg} кг поза межами 30–300 кг, імовірно помилка введення")
    if not 100 <= height_cm <= 250:
        errors.append(f"зріст {height_cm} см поза межами 100–250 см, імовірно помилка введення")
    if errors:
        return {"ok": False, "errors": errors}

    bmi = weight_kg / (height_cm / 100) ** 2
    bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + (5 if sex == "чоловік" else -161)
    tdee = bmr * ACTIVITY_FACTOR[activity_level]
    raw_target = tdee + GOAL_DELTA[goal]
    target = max(round10(raw_target), CALORIE_FLOOR[sex])
    return {
        "ok": True,
        "bmi": round(bmi, 1),
        "bmi_category": bmi_category(bmi),
        "bmr_kcal": round10(bmr),
        "tdee_kcal": round10(tdee),
        "target_kcal": target,
        "goal_adjustment_kcal": GOAL_DELTA[goal],
        "floor_applied": target > round10(raw_target),
    }


# Курована міні-база (з ДЗ8). equipment = що ПОТРІБНО для вправи ([] = нічого); tags = протипоказання
EXERCISES = [
    {"name": "Кішка-корова", "equipment": ["килимок"], "level": "початковий", "focus": "спина", "minutes": 3, "tags": [],
     "how": "на четвереньках повільно прогинати й округлювати спину в ритмі дихання"},
    {"name": "Пташка-собака", "equipment": ["килимок"], "level": "початковий", "focus": "спина", "minutes": 4, "tags": [],
     "how": "на четвереньках витягнути протилежні руку й ногу, утримати 2–3 с, змінити сторону"},
    {"name": "Розтяжка згиначів стегна", "equipment": ["килимок"], "level": "початковий", "focus": "спина", "minutes": 3, "tags": [],
     "how": "коліно на килимку, друга нога попереду, м'яко подати таз уперед, 30–45 с на сторону"},
    {"name": "Сідничний місток", "equipment": ["килимок"], "level": "початковий", "focus": "ноги", "minutes": 4, "tags": [],
     "how": "лежачи на спині підняти таз до прямої лінії плечі–коліна, 3×12"},
    {"name": "Мертвий жук", "equipment": ["килимок"], "level": "початковий", "focus": "кор", "minutes": 3, "tags": [],
     "how": "лежачи на спині повільно опускати протилежні руку й ногу, поперек притиснутий до підлоги"},
    {"name": "Планка на передпліччях", "equipment": ["килимок"], "level": "початковий", "focus": "кор", "minutes": 3, "tags": [],
     "how": "3 підходи по 20–40 с, тіло пряме, не провисати в попереку"},
    {"name": "Віджимання від колін", "equipment": ["килимок"], "level": "початковий", "focus": "верх тіла", "minutes": 4, "tags": [],
     "how": "упор на коліна, опускати груди до підлоги, 3×8–12"},
    {"name": "Ходьба на місці з високим підніманням колін", "equipment": [], "level": "початковий", "focus": "все тіло", "minutes": 4, "tags": [],
     "how": "без стрибків, у помірному темпі, 4×45 с"},
    {"name": "Присідання до стільця", "equipment": [], "level": "початковий", "focus": "ноги", "minutes": 4, "tags": ["навантаження на коліна"],
     "how": "сісти на край стільця і встати, коліна над стопами, 3×12"},
    {"name": "Випади назад", "equipment": [], "level": "початковий", "focus": "ноги", "minutes": 4, "tags": ["навантаження на коліна"],
     "how": "крок назад і опуститися до 90° в обох колінах, 3×8 на ногу"},
    {"name": "Гоблет-присідання з гантеллю", "equipment": ["гантелі"], "level": "початковий", "focus": "ноги", "minutes": 5, "tags": ["навантаження на коліна"],
     "how": "гантель біля грудей, присідати з рівною спиною, 3×10"},
    {"name": "Тяга гантелі в нахилі", "equipment": ["гантелі"], "level": "початковий", "focus": "спина", "minutes": 5, "tags": [],
     "how": "упор рукою й коліном у лаву/стілець, тягнути гантель до пояса, 3×10 на руку"},
    {"name": "Тяга резинки до грудей", "equipment": ["резинка"], "level": "початковий", "focus": "спина", "minutes": 4, "tags": [],
     "how": "резинка закріплена на рівні грудей, зводити лопатки, 3×15"},
    {"name": "Стрибки «зірочка»", "equipment": [], "level": "початковий", "focus": "все тіло", "minutes": 3, "tags": ["стрибки", "шумна"],
     "how": "стрибком ноги в сторони, руки вгору, 3×30 с"},
    {"name": "Присідання з виплигуванням", "equipment": [], "level": "середній", "focus": "ноги", "minutes": 3, "tags": ["стрибки", "шумна", "навантаження на коліна"],
     "how": "глибоке присідання і вибуховий стрибок угору, 3×10"},
    {"name": "Берпі", "equipment": [], "level": "середній", "focus": "все тіло", "minutes": 4, "tags": ["стрибки", "шумна", "навантаження на коліна"],
     "how": "присід, упор лежачи, віджимання, стрибок угору, 3×8"},
]
FOCUSES = ["будь-яка", "спина", "ноги", "кор", "верх тіла", "все тіло"]


def search_exercises(available_equipment, exclude_tags, level="початковий", focus="будь-яка", max_results=6) -> dict:
    """Жорсткий фільтр бази: інвентар, рівень, фокус, протипоказання."""
    allowed_levels = {"початковий"} if level == "початковий" else {"початковий", "середній"}
    have = set(available_equipment or [])
    exclude = set(exclude_tags or [])
    found, excluded = [], []
    for ex in EXERCISES:
        if ex["level"] not in allowed_levels or not set(ex["equipment"]) <= have:
            continue
        if focus not in (None, "", "будь-яка") and ex["focus"] != focus:
            continue
        if set(ex["tags"]) & exclude:
            excluded.append(ex["name"])
            continue
        found.append({k: ex[k] for k in ("name", "focus", "minutes", "how", "equipment")})
    found = found[: max(1, min(int(max_results or 6), 10))]
    return {
        "ok": True,
        "count": len(found),
        "exercises": found,
        "excluded_by_tags": excluded,
        "note": "" if found else "Нічого не знайдено: запропонуй послабити фільтр (інший фокус чи інвентар).",
    }


def goal_date(current_weight_kg, target_weight_kg, weekly_change_kg=0.5, today: date | None = None) -> dict:
    """Дата досягнення цільової ваги з безпечним темпом (з ДЗ11)."""
    errors = []
    for label, value in (("поточна вага", current_weight_kg), ("цільова вага", target_weight_kg)):
        if not 30 <= value <= 300:
            errors.append(f"{label} {value} кг поза межами 30–300 кг, імовірно помилка введення")
    if not 0.1 <= weekly_change_kg <= 3:
        errors.append(f"темп {weekly_change_kg} кг/тиждень поза межами 0,1–3")
    if errors:
        return {"ok": False, "errors": errors}

    diff = round(target_weight_kg - current_weight_kg, 1)
    if abs(diff) < 0.1:
        return {"ok": True, "direction": "підтримка", "note": "Поточна вага вже дорівнює цільовій."}
    direction = "схуднення" if diff < 0 else "набір"
    safe_max = min(1.0, round(current_weight_kg * 0.01, 2)) if direction == "схуднення" else 0.5
    pace = min(weekly_change_kg, safe_max)
    weeks = math.ceil(abs(diff) / pace)
    today = today or date.today()
    sign = -1 if direction == "схуднення" else 1
    milestones = [
        {"week": w, "date": (today + timedelta(weeks=w)).isoformat(),
         "expected_weight_kg": round(current_weight_kg + sign * pace * w, 1)}
        for w in range(4, weeks, 4)
    ]
    return {
        "ok": True,
        "direction": direction,
        "today": today.isoformat(),
        "requested_pace_kg_per_week": weekly_change_kg,
        "pace_kg_per_week": pace,
        "pace_reduced_for_safety": pace < weekly_change_kg,
        "weeks": weeks,
        "goal_date": (today + timedelta(weeks=weeks)).isoformat(),
        "milestones": milestones,
    }
