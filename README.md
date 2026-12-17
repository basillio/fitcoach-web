# FitCoach — веб-версія

Фітнес-асистент для офісних працівників 30–45 років: норма калорій, тренування під інвентар і обмеження, журнал ваги.
Фінальний проєкт курсу AI Fundamentals (Василь Березовський). Логіка агента перенесена з ДЗ8 (LangChain) і ДЗ11 (Agno).

**Головний принцип:** модель розуміє людину і пояснює, а числа, вправи й безпеку дає код.

## Що вміє

- Реєстрація і вхід: логін/пароль або **через Google** (OAuth 2.0 + PKCE). У кожного користувача свій профіль, журнал ваги й історія чату; усі запити до БД фільтруються за `user_id`.
- Кожен користувач вводить **свій** Gemini API-ключ (Google AI Studio). На сервері ключ зберігається зашифрованим (Fernet), на сторінці показується лише маска.
- Чат з агентом на Agno + Gemini з інструментами:
  - `calculate_body_metrics` — ІМТ, базовий обмін (Mifflin–St Jeor), добова потреба, ціль з «підлогою» 1200/1500 ккал; зберігає результат у профіль;
  - `find_exercises` — курована база вправ; протипоказання з профілю код додає сам;
  - `log_weight` — журнал ваги;
  - `save_profile` — постійний інвентар і обмеження;
  - `estimate_goal_date` — дата мети з безпечним темпом.
- **Safety pre-check** (без AI): біль у грудях, запаморочення, вагітність, вік до 18 → фіксована відповідь, модель не викликається.
- **Перевірка виходу:** якщо модель назвала калорії без калькулятора, код просить повторити з інструментом, а якщо не вийшло — відповідає шаблоном з числами калькулятора. Якщо модель переписала число — додає точне. Це закриває дефект, який ловили тести T1/T5/T11.
- **Перебір моделей:** спершу обрана користувачем, далі по черзі `gemini-3.5-flash-lite → 3.8-flash → 3.7-flash → 3.6-flash → 3.5-flash → flash-latest → 2.5-flash`, якщо модель перевантажена (503), вичерпано ліміт (429) або її не знайдено (404). Невалідний ключ не перебирається. Під відповіддю видно, яка модель відповіла.
- **Debug-панель** у чаті (під профілем): pre-check, які моделі пробували і з якою помилкою, виклики інструментів з аргументами й результатами, перевірка виходу, контекст для моделі, токени і час. Кнопка `debug #N` під відповіддю показує дані саме цієї відповіді.
- **«Спитати ще раз»:** кнопка під помилкою API надсилає те саме повідомлення ще раз; невдалі спроби не потрапляють в історію.

## Архітектура

```
браузер → FastAPI (сесія, CSRF) → safety pre-check → Agno Agent (Gemini, ключ користувача)
                                                        ↓ інструменти, прив'язані до user_id
                                                     БД: users · profiles · weight_log · messages
                                   ← перевірка виходу ←
```

Контекст моделі: профіль із БД + останні 10 повідомлень діалогу.

## Локальний запуск

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Відкрийте http://127.0.0.1:8000, зареєструйтеся і додайте ключ у «Налаштуваннях».
Локально дані лежать у файлі `fitcoach.db` (SQLite).

## Тести

```bash
pip install -r requirements-dev.txt
pytest
```

36 тестів: розрахунки, фільтри, pre-check, CSRF, шифрування всіх даних у БД (перевірка сирим SQL), ізоляція користувачів, вхід через Google (state, PKCE, відмова, непідтверджений email), перебір моделей при 503/404 і повний цикл агента
через мок-сервер Gemini (справжні Agno і google-genai, але без мережі й ключа).

## Вхід через Google

1. [Google Cloud Console](https://console.cloud.google.com/) → створіть проєкт → **APIs & Services → OAuth consent screen**: тип External, назва FitCoach, ваш email; scopes `openid`, `email`, `profile`. Поки застосунок у статусі Testing, додайте тестових користувачів (або натисніть Publish app).
2. **Credentials → Create credentials → OAuth client ID → Web application**. Authorized redirect URIs:
   - `https://<ваш-домен>.up.railway.app/auth/google/callback`
   - `http://127.0.0.1:8000/auth/google/callback` (для локального запуску)
3. Змінні середовища: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, а на Railway ще `PUBLIC_URL=https://<ваш-домен>.up.railway.app`.
4. Для Branding: Application home page — `<PUBLIC_URL>/`, Privacy policy — `<PUBLIC_URL>/privacy`, Terms — `<PUBLIC_URL>/terms`.
   `CONTACT_EMAIL` — email для зв'язку на цих сторінках. `GOOGLE_SITE_VERIFICATION` — код з Google Search Console (метатег на головній).

Без цих змінних кнопка Google просто не показується. Токени Google не зберігаються; у БД — лише HMAC від Google-id і зашифрований email.

## Шифрування даних

Усе особисте шифрується на рівні застосунку (Fernet: AES-128 + HMAC) до запису в БД:
логін, Gemini-ключ, профіль (вік, стать, зріст, вага, мета…), журнал ваги, історія чату, обрана модель.
Пароль — лише scrypt-хеш. Логін для пошуку — HMAC-хеш (сліпий індекс).
Відкриті тільки службові поля: `id`, `user_id`, роль повідомлення, дати.

Ключ шифрування — змінна `ENCRYPTION_KEY`. **Втратите ключ — втратите всі дані користувачів.**
Ротація: `ENCRYPTION_KEY=новий,старий` (новим шифрується, обома — розшифровується).

## Деплой на Railway (CLI, без GitHub)

```powershell
cd "D:\Projects\AI Fundamentals\fitcoach-web"
npm i -g @railway/cli
railway login
railway init                                # новий проєкт, напр. fitcoach
railway add --database postgres             # база
railway add --service fitcoach-web          # сервіс застосунку
railway service fitcoach-web                # прив'язати папку до сервісу

# секрети (згенеруйте свої, див. нижче)
railway variable set 'DATABASE_URL=${{Postgres.DATABASE_URL}}'
railway variable set APP_SECRET=<довгий випадковий рядок>
railway variable set ENCRYPTION_KEY=<ключ Fernet>
railway variable set COOKIE_SECURE=true

railway up --detach                         # завантажити і зібрати
railway domain                              # отримати публічну адресу
railway logs                                # подивитися логи
```

Згенерувати секрети:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Таблиці створюються автоматично під час старту. Без `APP_SECRET` і `ENCRYPTION_KEY` застосунок на Railway не стартує навмисно.

## Межі

- FitCoach не лікар і не складає раціонів.
- База вправ мала (16 вправ) — це навчальний MVP.
- Безкоштовний Gemini API має денні ліміти на кожен ключ.
