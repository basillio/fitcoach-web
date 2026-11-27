"""База даних: користувачі, профілі, журнал ваги, історія чату.

Локально — SQLite-файл, на Railway — Postgres (змінна DATABASE_URL).
Кожен запис прив'язаний до user_id: усі запити фільтруються за ним, тож
користувачі не бачать даних одне одного.

Шифрування: усі особисті поля мають тип Enc* — SQLAlchemy шифрує їх перед записом
і розшифровує після читання (див. security.py). У самій базі лежить лише шифротекст;
відкриті тільки службові поля: id, user_id, роль повідомлення, дати, хеш пароля і HMAC логіна.
"""
import os
from datetime import datetime, timezone

from sqlalchemy import (Boolean, DateTime, ForeignKey, Integer, String, Text, TypeDecorator,
                        create_engine, inspect, select)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .security import decrypt, encrypt


# ── Зашифровані типи колонок ─────────────────────────────────────────────────
class EncText(TypeDecorator):
    """Рядок, який у БД зберігається як шифротекст Fernet."""
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else encrypt(str(value))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        plain = decrypt(value)
        return self.cast(plain) if plain is not None else self.undecryptable()

    @staticmethod
    def cast(plain):
        return plain

    @staticmethod
    def undecryptable():
        return "[не вдалося розшифрувати: інший ENCRYPTION_KEY]"


class EncFloat(EncText):
    cache_ok = True

    @staticmethod
    def cast(plain):
        return float(plain)

    @staticmethod
    def undecryptable():
        return None


class EncInt(EncText):
    cache_ok = True

    @staticmethod
    def cast(plain):
        return int(float(plain))

    @staticmethod
    def undecryptable():
        return None


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "sqlite:///./fitcoach.db")
    # Railway дає postgres:// або postgresql:// — SQLAlchemy потрібен драйвер psycopg (v3)
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = _database_url()
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def now_utc():
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # HMAC логіна для пошуку
    username: Mapped[str] = mapped_column(EncText)                                   # логін для показу
    password_hash: Mapped[str] = mapped_column(String(300))                          # scrypt
    api_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True)             # Gemini-ключ (Fernet)
    model_id: Mapped[str] = mapped_column(EncText, default="gemini-3.5-flash-lite")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class Profile(Base):
    __tablename__ = "profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    age: Mapped[int | None] = mapped_column(EncInt, nullable=True)
    sex: Mapped[str | None] = mapped_column(EncText, nullable=True)
    height_cm: Mapped[float | None] = mapped_column(EncFloat, nullable=True)
    weight_kg: Mapped[float | None] = mapped_column(EncFloat, nullable=True)
    activity_level: Mapped[str | None] = mapped_column(EncText, nullable=True)
    goal: Mapped[str | None] = mapped_column(EncText, nullable=True)
    equipment: Mapped[str] = mapped_column(EncText, default="")       # через кому
    exclude_tags: Mapped[str] = mapped_column(EncText, default="")    # через кому
    target_kcal: Mapped[int | None] = mapped_column(EncInt, nullable=True)
    bmi: Mapped[float | None] = mapped_column(EncFloat, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, onupdate=now_utc)

    def as_dict(self) -> dict:
        return {
            "age": self.age, "sex": self.sex, "height_cm": self.height_cm, "weight_kg": self.weight_kg,
            "activity_level": self.activity_level, "goal": self.goal,
            "equipment": split_list(self.equipment), "exclude_tags": split_list(self.exclude_tags),
            "target_kcal": self.target_kcal, "bmi": self.bmi,
        }

    def is_complete(self) -> bool:
        return all(v is not None for v in (self.age, self.sex, self.height_cm, self.weight_kg,
                                            self.activity_level, self.goal))


class WeightEntry(Base):
    __tablename__ = "weight_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    weight_kg: Mapped[float] = mapped_column(EncFloat)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


class ChatMessage(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(12))          # user | assistant
    content: Mapped[str] = mapped_column(EncText)
    tools: Mapped[str] = mapped_column(EncText, default="")   # які інструменти викликано (для показу)
    is_fixed: Mapped[bool] = mapped_column(Boolean, default=False)  # відповідь без LLM (pre-check, помилка)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)


def split_list(value: str | None) -> list[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip()]


def init_db():
    insp = inspect(engine)
    if insp.has_table("users") and "username_hash" not in {c["name"] for c in insp.get_columns("users")}:
        raise RuntimeError(
            "База створена старою версією FitCoach (без шифрування). Локально видаліть файл fitcoach.db "
            "і перезапустіть сервер — таблиці створяться заново.")
    Base.metadata.create_all(engine)


def get_or_create_profile(session, user_id: int) -> Profile:
    profile = session.get(Profile, user_id)
    if profile is None:
        profile = Profile(user_id=user_id)
        session.add(profile)
        session.flush()
    return profile


def recent_messages(session, user_id: int, limit: int) -> list[ChatMessage]:
    rows = session.scalars(
        select(ChatMessage).where(ChatMessage.user_id == user_id)
        .order_by(ChatMessage.id.desc()).limit(limit)
    ).all()
    return list(reversed(rows))
