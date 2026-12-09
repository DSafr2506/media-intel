import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import HTTPException


def now():
    return datetime.now(timezone.utc)


def stamp():
    return now().isoformat()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def identifier():
    return secrets.token_hex(16)


def email_address(value):
    value = value.strip().casefold()
    if len(value) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise HTTPException(422, "Укажите корректный email")
    return value


class Identity:
    def __init__(self, storage, config):
        self.db, self.config = storage, config
        self.hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
        self.dummy = self.hasher.hash(secrets.token_urlsafe(24))

    def audit(self, actor, action, target):
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO audit(id,actor,action,target,created_at) VALUES(?,?,?,?,?)",
                (identifier(), actor, action, target, stamp()),
            )

    def create_admin(self, email, password, name):
        email = email_address(email)
        self.validate_password(password)
        hashed = self.hasher.hash(password)
        with self.db.connect() as conn:
            self.db.lock(conn)
            if conn.execute("SELECT id FROM users LIMIT 1").fetchone():
                raise ValueError(
                    "Bootstrap is available only for an empty user database"
                )
            user_id = identifier()
            conn.execute(
                "INSERT INTO users(id,email,name,password,role,active,created_at) VALUES(?,?,?,?,?,1,?)",
                (user_id, email, name.strip()[:100], hashed, "admin", stamp()),
            )
            self.audit(user_id, "bootstrap", user_id)
        return user_id

    @staticmethod
    def validate_password(password):
        if not 12 <= len(password) <= 128:
            raise HTTPException(422, "Пароль должен содержать от 12 до 128 символов")

    def invite(self, actor, role):
        if actor["role"] != "admin":
            raise HTTPException(403, "Нужны права администратора")
        if role not in ("member", "editor"):
            raise HTTPException(422, "Недопустимая роль")
        token = secrets.token_urlsafe(32)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM invites WHERE expires_at<?", (stamp(),))
            conn.execute(
                "INSERT INTO invites(id,role,expires_at) VALUES(?,?,?)",
                (digest(token), role, (now() + timedelta(days=2)).isoformat()),
            )
            self.audit(actor["id"], "invite", role)
        return token

    def accept(self, token, email, password, name):
        email = email_address(email)
        self.validate_password(password)
        with self.db.connect() as conn:
            candidate = conn.execute(
                "SELECT used_by,expires_at FROM invites WHERE id=?", (digest(token),)
            ).fetchone()
            if (
                not candidate
                or candidate["used_by"]
                or candidate["expires_at"] <= stamp()
            ):
                raise HTTPException(400, "Приглашение недействительно или истекло")
        hashed = self.hasher.hash(password)
        with self.db.connect() as conn:
            self.db.lock(conn)
            invite = conn.execute(
                "SELECT * FROM invites WHERE id=?", (digest(token),)
            ).fetchone()
            if not invite or invite["used_by"] or invite["expires_at"] <= stamp():
                raise HTTPException(400, "Приглашение недействительно или истекло")
            if (
                conn.execute("SELECT COUNT(*) n FROM users WHERE active=1").fetchone()[
                    "n"
                ]
                >= 10
            ):
                raise HTTPException(409, "Достигнут лимит 10 участников")
            if conn.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone():
                raise HTTPException(409, "Аккаунт с таким email уже существует")
            user_id = identifier()
            conn.execute(
                "INSERT INTO users(id,email,name,password,role,active,created_at) VALUES(?,?,?,?,?,1,?)",
                (user_id, email, name.strip(), hashed, invite["role"], stamp()),
            )
            conn.execute(
                "UPDATE invites SET used_by=? WHERE id=?", (user_id, digest(token))
            )
            self.audit(user_id, "join", user_id)
        return user_id

    def login(self, email, password, ip):
        email = email_address(email)
        keys = [(digest("ip:" + ip), 40), (digest("email:" + email), 8)]
        blocked = False
        with self.db.connect() as conn:
            self.db.lock(conn)
            for key, limit in keys:
                row = conn.execute(
                    "SELECT * FROM login_attempts WHERE id=?", (key,)
                ).fetchone()
                if row and row["until_at"] > stamp() and row["attempts"] >= limit:
                    blocked = True
            if not blocked:
                conn.execute("DELETE FROM login_attempts WHERE until_at<=?", (stamp(),))
                for key, _ in keys:
                    conn.execute(
                        "INSERT INTO login_attempts(id,attempts,until_at) VALUES(?,1,?) "
                        "ON CONFLICT(id) DO UPDATE SET attempts=login_attempts.attempts+1",
                        (key, (now() + timedelta(minutes=15)).isoformat()),
                    )
            user = conn.execute(
                "SELECT * FROM users WHERE email=?", (email,)
            ).fetchone()
        if blocked:
            raise HTTPException(
                429,
                "Слишком много попыток. Повторите через 15 минут.",
                headers={"Retry-After": "900"},
            )
        try:
            valid = self.hasher.verify(
                user["password"] if user else self.dummy, password
            )
        except (VerificationError, InvalidHashError):
            valid = False
        if not valid or not user or not user["active"]:
            raise HTTPException(401, "Неверный email или пароль")
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM login_attempts WHERE id=?", (keys[1][0],))
            conn.execute("DELETE FROM sessions WHERE expires_at<=?", (stamp(),))
            conn.execute(
                "INSERT INTO sessions(id,user_id,csrf,expires_at) VALUES(?,?,?,?)",
                (
                    digest(token),
                    user["id"],
                    csrf,
                    (now() + timedelta(hours=self.config.session_hours)).isoformat(),
                ),
            )
            if self.hasher.check_needs_rehash(user["password"]):
                conn.execute(
                    "UPDATE users SET password=? WHERE id=?",
                    (self.hasher.hash(password), user["id"]),
                )
            self.audit(user["id"], "login", user["id"])
        return token, csrf, self.public_user(user)

    @staticmethod
    def public_user(user):
        return {key: user[key] for key in ("id", "email", "name", "role")}

    def require(self, request):
        token = request.cookies.get("media_session", "")
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT u.*,s.csrf FROM sessions s JOIN users u ON u.id=s.user_id "
                "WHERE s.id=? AND s.expires_at>? AND u.active=1",
                (digest(token), stamp()),
            ).fetchone()
        if not row:
            raise HTTPException(401, "Войдите в аккаунт")
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            if not hmac.compare_digest(
                request.headers.get("x-csrf-token", ""), row["csrf"]
            ):
                raise HTTPException(
                    403, "Обновите страницу: проверка сессии не пройдена"
                )
        return {**self.public_user(row), "csrf": row["csrf"]}

    def pairing(self, user_id, kind):
        token = secrets.token_urlsafe(24)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM pairings WHERE expires_at<=?", (stamp(),))
            conn.execute(
                "DELETE FROM pairings WHERE user_id=? AND kind=?", (user_id, kind)
            )
            conn.execute(
                "INSERT INTO pairings(id,user_id,kind,expires_at) VALUES(?,?,?,?)",
                (
                    digest(token),
                    user_id,
                    kind,
                    (now() + timedelta(minutes=10)).isoformat(),
                ),
            )
        return token

    def consume_pairing(self, token, kind, conn):
        row = conn.execute(
            "SELECT p.* FROM pairings p JOIN users u ON u.id=p.user_id "
            "WHERE p.id=? AND p.kind=? AND p.expires_at>? AND u.active=1",
            (digest(token), kind, stamp()),
        ).fetchone()
        if not row:
            raise HTTPException(400, "Код подключения недействителен или истёк")
        conn.execute("DELETE FROM pairings WHERE id=?", (digest(token),))
        return row["user_id"]
