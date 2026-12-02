"""Local persistence and budget calculations."""

from contextlib import closing
from calendar import monthrange
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import scrypt, sha256
from hmac import compare_digest
import json
from pathlib import Path
import re
import secrets
import sqlite3
from uuid import uuid4


SCHEMA = """
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    name TEXT NOT NULL, email TEXT NOT NULL, password TEXT NOT NULL,
    recovery TEXT NOT NULL, avatar BLOB
);
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), opening_day TEXT, opening_amount INTEGER NOT NULL
);
INSERT OR IGNORE INTO settings VALUES (1, NULL, 0);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, day TEXT NOT NULL,
    start TEXT, end TEXT, category TEXT NOT NULL, note TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'done', 'cancelled'))
);
CREATE INDEX IF NOT EXISTS tasks_day ON tasks(day);
CREATE TABLE IF NOT EXISTS operations (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
    category TEXT NOT NULL, planned_day TEXT NOT NULL, planned_amount INTEGER NOT NULL CHECK (planned_amount > 0),
    actual_day TEXT, actual_amount INTEGER CHECK (actual_amount > 0),
    status TEXT NOT NULL CHECK (status IN ('planned', 'posted', 'cancelled')),
    CHECK ((status = 'posted' AND actual_day IS NOT NULL AND actual_amount IS NOT NULL)
        OR (status <> 'posted' AND actual_day IS NULL AND actual_amount IS NULL))
);
CREATE INDEX IF NOT EXISTS operations_planned ON operations(planned_day);
CREATE INDEX IF NOT EXISTS operations_actual ON operations(actual_day);
PRAGMA user_version = 1;
"""

MIGRATE_PROFILE = """
BEGIN;
ALTER TABLE profile ADD COLUMN surname TEXT NOT NULL DEFAULT '';
ALTER TABLE settings ADD COLUMN theme TEXT NOT NULL DEFAULT 'dark' CHECK (theme IN ('dark', 'light'));
PRAGMA user_version = 2;
COMMIT;
"""

MIGRATE_PLANNER = """
BEGIN;
ALTER TABLE tasks ADD COLUMN entry_type TEXT NOT NULL DEFAULT 'task' CHECK (entry_type IN ('task','event'));
ALTER TABLE tasks ADD COLUMN location TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN teacher TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN series TEXT;
ALTER TABLE tasks ADD COLUMN reminder INTEGER NOT NULL DEFAULT -1;
ALTER TABLE settings ADD COLUMN visible_hours TEXT NOT NULL DEFAULT '0,24';
CREATE TABLE templates (kind TEXT NOT NULL, name TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (kind,name));
CREATE INDEX tasks_series ON tasks(series, day);
PRAGMA user_version = 3;
COMMIT;
"""

MIGRATE_AGENDA = """
BEGIN;
ALTER TABLE tasks ADD COLUMN outcome TEXT NOT NULL DEFAULT '' CHECK (outcome IN ('','partial','missed'));
CREATE TABLE balance_checks (
    id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, amount INTEGER NOT NULL, adjustment INTEGER NOT NULL
);
CREATE TABLE balance_included (
    check_id INTEGER NOT NULL, operation_id INTEGER NOT NULL, amount INTEGER NOT NULL,
    PRIMARY KEY(check_id, operation_id)
);
PRAGMA user_version = 4;
COMMIT;
"""

TASK_COLUMNS = ("title", "day", "start", "end", "category", "note", "status",
                "entry_type", "location", "teacher", "series", "reminder", "outcome")

VIEW_SCHEMA = "CREATE TABLE IF NOT EXISTS profile_view (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)"


def repeat_dates(first, last, repeat):
    if last < first:
        raise ValueError("Дата окончания повтора раньше первой записи.")
    if (last - first).days > 3660:
        raise ValueError("Период повторения должен быть не длиннее 10 лет.")
    offset = 0
    current = first
    while current <= last:
        yield current
        offset += 1
        if repeat == "monthly":
            year, month = divmod(first.year * 12 + first.month - 1 + offset, 12)
            if year > 9999:
                break
            current = date(year, month + 1, min(first.day, monthrange(year, month + 1)[1]))
        else:
            step = 14 if repeat == "fortnight" else 7
            if (last - current).days < step:
                break
            current += timedelta(days=step)


def parse_money(value):
    try:
        amount = Decimal(value.strip().replace(" ", "").replace(",", "."))
        if not amount.is_finite() or abs(amount) > 999_999_999_999:
            raise ValueError
        cents = amount * 100
        if cents != cents.to_integral_value():
            raise ValueError
        return int(cents)
    except (InvalidOperation, ValueError):
        raise ValueError("Введите сумму с точностью до копеек.") from None


def money(value):
    sign = "−" if value < 0 else ""
    rubles, cents = divmod(abs(value), 100)
    return f"{sign}{rubles:,}".replace(",", " ") + f",{cents:02d} ₽"


def encode_secret(value):
    salt = secrets.token_bytes(16)
    digest = scrypt(value.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2)
    return salt.hex() + ":" + digest.hex()


def verify_secret(value, encoded):
    salt, digest = map(bytes.fromhex, encoded.split(":"))
    actual = scrypt(value.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2)
    return compare_digest(actual, digest)


def local_email(value):
    address = value.strip().casefold()
    mailbox, _, domain = address.partition("@")
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError:
        domain = ""
    atoms = mailbox.split(".")
    labels = domain.split(".")
    if (len(mailbox) > 64 or len(mailbox) + len(domain) + 1 > 254
            or any(not re.fullmatch(r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+", atom) for atom in atoms)
            or len(labels) < 2 or not re.search("[a-z]", labels[-1])
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in labels)):
        raise ValueError("Введите email в формате name@example.com.")
    return f"{mailbox}@{domain}"


def matches_email(value, stored):
    if value.strip().casefold() == stored:
        return True
    try:
        return local_email(value) == stored
    except ValueError:
        return False


def checked_password(value):
    if len(value) < 8:
        raise ValueError("Пароль должен содержать минимум 8 символов.")
    return encode_secret(value)


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.task_undo = None
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            self.db.executescript(SCHEMA)
            version = 1
        if version == 1:
            self.db.executescript(MIGRATE_PROFILE)
            version = 2
        if version == 2:
            self.db.executescript(MIGRATE_PLANNER)
            version = 3
        if version == 3:
            self.db.executescript(MIGRATE_AGENDA)
        elif version != 4:
            raise ValueError("Версия базы данных не поддерживается.")
        self.db.execute(VIEW_SCHEMA)

    def view_settings(self):
        row = self.db.execute("SELECT data FROM profile_view WHERE id=1").fetchone()
        return json.loads(row[0]) if row else {}

    def save_view_settings(self, settings):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO profile_view VALUES(1,?)", (json.dumps(settings),))

    def chart_data(self, first, last, today):
        changes = self.db.execute("""
            SELECT planned_day, SUM(CASE kind WHEN 'income' THEN planned_amount ELSE -planned_amount END)
            FROM operations WHERE status='planned' AND planned_day<=? GROUP BY planned_day
        """, (str(last),)).fetchall() if last >= today else []
        deltas = dict(changes)
        base = self.balance_at(today) if last >= today else None
        future = sum(delta for day, delta in changes if day < str(max(first, today)))
        actual, forecast = [], []
        for offset in range((last-first).days + 1):
            day = first + timedelta(days=offset)
            if day <= today:
                amount = self.balance_at(day)
                if amount is not None:
                    actual.append((day, amount))
            if day >= today and base is not None:
                future += deltas.get(str(day), 0)
                forecast.append((day, base + future))
        categories = self.db.execute("""
            SELECT TRIM(category), SUM(actual_amount) FROM operations
            WHERE kind='expense' AND status='posted' AND actual_day BETWEEN ? AND ?
            GROUP BY TRIM(category) ORDER BY SUM(actual_amount) DESC, TRIM(category)
        """, (str(first), str(min(today, last)))).fetchall()
        return actual, forecast, [tuple(row) for row in categories]

    def profile(self):
        return self.db.execute("SELECT * FROM profile WHERE id=1").fetchone()

    def remember_login(self):
        marker = self.path.with_suffix(".session")
        marker.write_bytes(sha256(self.profile()["password"].encode()).digest())

    def remembered_login(self):
        profile = self.profile()
        if profile is None:
            return False
        try:
            saved = self.path.with_suffix(".session").read_bytes()
        except FileNotFoundError:
            return False
        return compare_digest(saved, sha256(profile["password"].encode()).digest())

    def forget_login(self):
        self.path.with_suffix(".session").unlink(missing_ok=True)

    def set_avatar(self, data):
        with self.db:
            self.db.execute("UPDATE profile SET avatar=? WHERE id=1", (data,))

    def register(self, name, email, password, surname=""):
        recovery = secrets.token_hex(16)
        with self.db:
            self.db.execute("INSERT INTO profile(id,name,email,password,recovery,surname) VALUES (1, ?, ?, ?, ?, ?)",
                            (name, local_email(email), checked_password(password), encode_secret(recovery), surname))
        return recovery

    def authenticate(self, email, password):
        profile = self.profile()
        return profile and matches_email(email, profile["email"]) and verify_secret(password, profile["password"])

    def reset_password(self, email, recovery, password):
        profile = self.profile()
        if not matches_email(email, profile["email"]) or not verify_secret(recovery.strip().lower(), profile["recovery"]):
            raise ValueError("Проверьте почту и код восстановления.")
        new_code = secrets.token_hex(16)
        with self.db:
            self.db.execute("UPDATE profile SET password=?, recovery=? WHERE id=1",
                            (checked_password(password), encode_secret(new_code)))
        return new_code

    def update_profile(self, name, surname, email):
        stored_email = self.profile()["email"]
        address = stored_email if email.strip().casefold() == stored_email else local_email(email)
        with self.db:
            self.db.execute("UPDATE profile SET name=?, surname=?, email=? WHERE id=1",
                            (name, surname, address))

    def change_password(self, current, new):
        if not verify_secret(current, self.profile()["password"]):
            raise ValueError("Текущий пароль указан неверно.")
        with self.db:
            self.db.execute("UPDATE profile SET password=? WHERE id=1", (checked_password(new),))

    def theme(self):
        return self.db.execute("SELECT theme FROM settings WHERE id=1").fetchone()[0]

    def set_theme(self, value):
        with self.db:
            self.db.execute("UPDATE settings SET theme=? WHERE id=1", (value,))

    def tasks(self, first, last):
        return self.db.execute("SELECT * FROM tasks WHERE day BETWEEN ? AND ? ORDER BY day, start, id",
                               (str(first), str(last))).fetchall()

    def overdue_tasks(self, today):
        return self.db.execute("SELECT * FROM tasks WHERE day < ? AND status='open' AND outcome<>'missed' AND entry_type='task' ORDER BY day, start",
                               (str(today),)).fetchall()

    def save_task(self, values, task_id=None):
        fields = dict(zip(TASK_COLUMNS, values))
        if task_id is not None:
            old = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if old and old["series"] and (old["day"], old["start"], old["end"]) != (
                    fields["day"], fields["start"], fields["end"]):
                fields["series"] = None
        self.change_tasks([(task_id, fields)])

    def change_tasks(self, changes):
        before, after = {}, {}
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for task_id, fields in changes:
                if task_id is None:
                    columns = ", ".join(fields)
                    marks = ", ".join("?" for _ in fields)
                    cursor = self.db.execute(f"INSERT INTO tasks({columns}) VALUES({marks})", tuple(fields.values()))
                    task_id = cursor.lastrowid
                    before[task_id] = None
                else:
                    old = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
                    if old is None:
                        raise ValueError("Запись уже изменилась в другом окне.")
                    before[task_id] = tuple(old)
                    if fields is None:
                        self.db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
                    else:
                        assignments = ", ".join(f"{key}=?" for key in fields)
                        self.db.execute(f"UPDATE tasks SET {assignments} WHERE id=?", (*fields.values(), task_id))
                row = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
                after[task_id] = tuple(row) if row else None
        self.task_undo = before, after

    def undo_task(self):
        if not self.task_undo:
            return
        before, after = self.task_undo
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for task_id, expected in after.items():
                row = self.db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
                if (tuple(row) if row else None) != expected:
                    raise ValueError("После этого действия запись изменилась в другом окне.")
            for task_id, row in before.items():
                self.db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
                if row:
                    marks = ", ".join("?" for _ in row)
                    self.db.execute(f"INSERT INTO tasks VALUES({marks})", row)
        self.task_undo = None

    def future_series(self, row):
        return self.db.execute("SELECT * FROM tasks WHERE series=? AND day>=? ORDER BY day,id",
                               (row["series"], row["day"])).fetchall()

    def set_task_status(self, task_id, status):
        self.change_tasks([(task_id, {"status": status})])

    def templates(self, kind):
        return [(row["name"], json.loads(row["data"])) for row in self.db.execute(
            "SELECT name,data FROM templates WHERE kind=? ORDER BY name", (kind,))]

    def save_template(self, kind, name, data):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO templates VALUES(?,?,?)",
                            (kind, name, json.dumps(data, ensure_ascii=False)))

    def delete_template(self, kind, name):
        with self.db:
            self.db.execute("DELETE FROM templates WHERE kind=? AND name=?", (kind, name))

    def visible_hours(self):
        value = self.db.execute("SELECT visible_hours FROM settings WHERE id=1").fetchone()[0]
        return tuple(map(int, value.split(",")))

    def set_visible_hours(self, first, last):
        with self.db:
            self.db.execute("UPDATE settings SET visible_hours=? WHERE id=1", (f"{first},{last}",))

    def search_tasks(self, query):
        self.db.create_function("casefold", 1, str.casefold)
        return self.db.execute("""SELECT * FROM tasks
            WHERE instr(casefold(title || ' ' || note || ' ' || location || ' ' || teacher), ?) > 0
            ORDER BY day DESC, start LIMIT 250""", (query.casefold(),)).fetchall()

    def operations(self, first=None, last=None):
        if first is None and last is None:
            return self.db.execute("""
                SELECT *, COALESCE(actual_day, planned_day) AS day,
                    COALESCE(actual_amount, planned_amount) AS amount
                FROM operations ORDER BY day DESC, id DESC
            """).fetchall()
        return self.db.execute("""
            SELECT *, COALESCE(actual_day, planned_day) AS day,
                COALESCE(actual_amount, planned_amount) AS amount
            FROM operations WHERE COALESCE(actual_day, planned_day) BETWEEN ? AND ?
            ORDER BY day, id
        """, (str(first), str(last))).fetchall()

    def pending(self, before):
        return self.db.execute("""
            SELECT *, planned_day AS day, planned_amount AS amount
            FROM operations WHERE status='planned' AND planned_day < ? ORDER BY planned_day, id
        """, (str(before),)).fetchall()

    def save_operation(self, values, operation_id=None, repeats=(), included=False):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if operation_id is None:
                # Reconciliations retain the original amounts of deleted operations.
                # Never give a new operation an ID still referenced by that history.
                operation_id = self.db.execute("""
                    SELECT MAX(COALESCE((SELECT MAX(id) FROM operations), 0),
                               COALESCE((SELECT MAX(operation_id) FROM balance_included), 0)) + 1
                """).fetchone()[0]
                self.db.execute("""
                    INSERT INTO operations(id,title,kind,category,planned_day,planned_amount,actual_day,actual_amount,status)
                    VALUES(?,?,?,?,?,?,?,?,?)
                """, (operation_id, *values))
                self.db.executemany("""
                    INSERT INTO operations(title,kind,category,planned_day,planned_amount,actual_day,actual_amount,status)
                    VALUES(?,?,?,?,?,NULL,NULL,'planned')
                """, ((*values[:3], str(day), values[4]) for day in repeats))
            else:
                cursor = self.db.execute("""
                    UPDATE operations SET title=?,kind=?,category=?,planned_day=?,planned_amount=?,
                    actual_day=?,actual_amount=?,status=? WHERE id=?
                """, (*values, operation_id))
                if cursor.rowcount == 0:
                    raise ValueError("Операция уже удалена.")
            if included and values[7] == "posted":
                signed = values[6] if values[1] == "income" else -values[6]
                self.db.execute("""
                    INSERT OR IGNORE INTO balance_included(check_id, operation_id, amount)
                    SELECT id, ?, ? FROM balance_checks WHERE date(recorded_at)>=?
                """, (operation_id, signed, values[5]))

    def delete_operation(self, operation_id):
        with self.db:
            cursor = self.db.execute("DELETE FROM operations WHERE id=?", (operation_id,))
            if cursor.rowcount == 0:
                raise ValueError("Операция уже удалена.")

    def opening(self):
        return tuple(self.db.execute("SELECT opening_day, opening_amount FROM settings WHERE id=1").fetchone())

    def set_opening(self, day, amount):
        with self.db:
            earlier = self.db.execute("SELECT 1 FROM operations WHERE actual_day < ? LIMIT 1", (day,)).fetchone()
            if earlier:
                raise ValueError("Дата остатка должна быть не позже самой ранней проведённой операции.")
            self.db.execute("UPDATE settings SET opening_day=?, opening_amount=? WHERE id=1", (day, amount))

    def latest_balance_check(self, through):
        return self.db.execute("SELECT * FROM balance_checks WHERE date(recorded_at)<=? ORDER BY recorded_at DESC,id DESC LIMIT 1",
                               (str(through),)).fetchone()

    def balance_at(self, through):
        check = self.latest_balance_check(through)
        opening_day, opening_amount = self.opening()
        if not check and opening_day and str(through) < opening_day:
            return None
        from_day = "" if check else opening_day or ""
        posted = self.db.execute("""
            SELECT COALESCE(SUM(CASE kind WHEN 'income' THEN actual_amount ELSE -actual_amount END), 0)
            FROM operations WHERE status='posted' AND actual_day BETWEEN ? AND ?
        """, (from_day, str(through))).fetchone()[0]
        if not check:
            return opening_amount + posted
        already_counted = self.db.execute("SELECT COALESCE(SUM(amount),0) FROM balance_included WHERE check_id=?",
                                          (check["id"],)).fetchone()[0]
        return check["amount"] + posted - already_counted

    def reconcile_balance(self, amount, now=None):
        now = now or datetime.now()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            previous = self.balance_at(now.date())
            cursor = self.db.execute("INSERT INTO balance_checks(recorded_at,amount,adjustment) VALUES(?,?,?)",
                                     (now.isoformat(timespec="seconds"), amount, amount - (previous or 0)))
            self.db.execute("""
                INSERT INTO balance_included
                SELECT ?, id, CASE kind WHEN 'income' THEN actual_amount ELSE -actual_amount END
                FROM operations WHERE status='posted' AND actual_day<=?
            """, (cursor.lastrowid, str(now.date())))

    def totals(self, first, last, today):
        income = expense = 0
        through = min(last, today)
        for row in self.operations(first, through):
            if row["status"] == "posted":
                if row["kind"] == "income":
                    income += row["amount"]
                else:
                    expense += row["amount"]
        balance = self.balance_at(through)
        forecast = None
        if last >= today and balance is not None:
            forecast = balance + self.db.execute("""
                SELECT COALESCE(SUM(CASE kind WHEN 'income' THEN planned_amount ELSE -planned_amount END), 0)
                FROM operations WHERE status='planned' AND planned_day <= ?
            """, (str(last),)).fetchone()[0]
        return income, expense, balance, forecast

    def budget_projection(self, first, last, today, balance):
        if last < today or balance is None:
            return None
        first = max(first, today)
        changes = self.db.execute("""
            SELECT planned_day, SUM(CASE kind WHEN 'income' THEN planned_amount ELSE -planned_amount END)
            FROM operations WHERE status='planned' AND planned_day<=? GROUP BY planned_day ORDER BY planned_day
        """, (str(last),)).fetchall()
        daily = {}
        for day, delta in changes:
            effective = max(date.fromisoformat(day), today)
            daily[effective] = daily.get(effective, 0) + delta
        balance += sum(delta for day, delta in daily.items() if day <= first)
        minimum = balance, first
        for day, delta in sorted(daily.items()):
            if day > first:
                balance += delta
                if balance < minimum[0]:
                    minimum = balance, day
        return minimum

    def planned_totals(self, first, last):
        amounts = dict(self.db.execute("""SELECT kind, SUM(planned_amount) FROM operations
            WHERE planned_day BETWEEN ? AND ? AND status<>'cancelled' GROUP BY kind""",
            (str(first), str(last))))
        return amounts.get("income", 0), amounts.get("expense", 0)

    def backup(self, path):
        if Path(path).resolve() == self.path.resolve():
            raise ValueError("Выберите отдельный файл резервной копии.")
        with closing(sqlite3.connect(path)) as destination:
            self.db.backup(destination)

    def restore(self, path, previous):
        if Path(path).resolve() == self.path.resolve():
            raise ValueError("Выберите файл резервной копии.")
        with (closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as source,
              closing(sqlite3.connect(":memory:")) as snapshot):
            version = source.execute("PRAGMA user_version").fetchone()[0]
            if version not in (1, 2, 3, 4) or source.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Этот файл не является совместимой резервной копией.")
            source.backup(snapshot)
            if version == 1:
                snapshot.executescript(MIGRATE_PROFILE)
            if version < 3:
                snapshot.executescript(MIGRATE_PLANNER)
            if version < 4:
                snapshot.executescript(MIGRATE_AGENDA)
            snapshot.execute(VIEW_SCHEMA)
            expected = {r[0]: r[1] for r in self.db.execute("SELECT name, sql FROM sqlite_schema WHERE type='table'")}
            actual = {r[0]: r[1] for r in snapshot.execute("SELECT name, sql FROM sqlite_schema WHERE type='table'")}
            if (actual != expected
                    or snapshot.execute("SELECT COUNT(*) FROM profile").fetchone()[0] != 1
                    or snapshot.execute("SELECT COUNT(*) FROM settings").fetchone()[0] != 1):
                raise ValueError("Этот файл не является совместимой резервной копией.")
            self.backup(previous)
            self.forget_login()
            snapshot.backup(self.db)
            self.task_undo = None
