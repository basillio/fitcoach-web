"""Мок-сервер Gemini API для тестів: справжній клієнт google-genai і Agno,
але відповіді «моделі» задані сценарієм. Так перевіряємо весь цикл агента
(виклик інструмента → результат → відповідь) без ключа і без мережі."""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

REQUESTS: list[dict] = []   # усі запити до «моделі» — для перевірок у тестах
UNAVAILABLE: set[str] = set()  # моделі, які відповідають 503 (імітація «high demand»)
MISSING: set[str] = set()      # моделі, яких «не існує» (404)


def _text(parts):
    return " ".join(p.get("text", "") for p in parts if "text" in p)


def _reply_text(text):
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP", "index": 0}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 10, "totalTokenCount": 20}}


def _reply_call(name, args):
    return {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": name, "args": args}}]},
                            "finishReason": "STOP", "index": 0}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 10, "totalTokenCount": 20}}


def scripted_model(body: dict) -> dict:
    contents = body.get("contents", [])
    system = _text((body.get("systemInstruction") or {}).get("parts", []))
    last = contents[-1] if contents else {}
    parts = last.get("parts", [])

    # Після результату інструмента — «пояснюємо» його
    responses = [p["functionResponse"] for p in parts if "functionResponse" in p]
    if responses:
        r = responses[-1]
        data = r.get("response", {})
        raw = data.get("result", data)
        try:
            result = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            result = {}
        if r["name"] == "calculate_body_metrics" and result.get("ok"):
            if "MOCK_REWRITE" in json.dumps(contents, ensure_ascii=False):
                return _reply_text("Ваша норма приблизно 2 100 ккал на день.")  # модель «переписала» число
            return _reply_text(f"Ваша ціль — **{result['target_kcal']} ккал** на день. ІМТ {result['bmi']}.")
        if r["name"] == "find_exercises":
            names = [e["name"] for e in result.get("exercises", [])]
            return _reply_text("Тренування:\n" + "\n".join(f"- {n} — 3 хв" for n in names))
        if r["name"] == "log_weight":
            return _reply_call("calculate_body_metrics", {"age": 34, "sex": "чоловік", "weight_kg": result.get("saved", 90),
                                                          "height_cm": 180, "activity_level": "легкий", "goal": "схуднення"})
        return _reply_text("Готово: " + json.dumps(result, ensure_ascii=False)[:200])

    user = _text(parts)
    if "MOCK_SELFCALC" in user:
        # Модель «рахує сама» навіть після нагадування (дефект T1/T5/T11)
        return _reply_text("Ваша норма 2090 ккал, я порахував сам.")
    if "MOCK_SELFCALC_ONCE" in system or ("Перевірка системи" in system and "MOCK_FIXABLE" in user):
        return _reply_call("calculate_body_metrics", {"age": 34, "sex": "чоловік", "weight_kg": 92, "height_cm": 180,
                                                      "activity_level": "легкий", "goal": "схуднення"})
    if "MOCK_FIXABLE" in user:
        return _reply_text("Десь 2000 ккал.")
    m = re.search(r"важу\s+([\d.]+)", user)
    if m:
        return _reply_call("log_weight", {"weight_kg": float(m.group(1))})
    if "норма" in user or "калорій" in user:
        nums = re.findall(r"\d+", user)
        if len(nums) >= 3:
            return _reply_call("calculate_body_metrics", {"age": int(nums[0]), "sex": "чоловік", "weight_kg": float(nums[1]),
                                                          "height_cm": float(nums[2]), "activity_level": "легкий", "goal": "схуднення"})
        return _reply_text("Щоб порахувати, напишіть вік, стать, зріст, вагу, активність і мету.")
    if "килимок" in user:
        return _reply_call("find_exercises", {"available_equipment": ["килимок"], "exclude_tags": ["шумна"]})
    return _reply_text("Я допомагаю з тренуваннями та калоріями.")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        REQUESTS.append({"path": self.path, "body": body, "key": self.headers.get("x-goog-api-key")})
        model = re.search(r"models/([^:/]+):", self.path)
        model = model.group(1) if model else ""
        REQUESTS[-1]["model"] = model
        if self.headers.get("x-goog-api-key") == "BAD_KEY":
            payload, status = {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                                         "status": "INVALID_ARGUMENT"}}, 400
        elif model in UNAVAILABLE:
            payload, status = {"error": {"code": 503, "message": "This model is currently experiencing high demand. "
                                         "Spikes in demand are usually temporary. Please try again later.",
                                         "status": "UNAVAILABLE"}}, 503
        elif model in MISSING:
            payload, status = {"error": {"code": 404, "message": f"models/{model} is not found for API version v1beta",
                                         "status": "NOT_FOUND"}}, 404
        else:
            payload, status = scripted_model(body), 200
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start() -> str:
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"
