"""SQLite дерекқоры: кестелер, аккаунттар, сессиялар, деректер, әрекеттер тарихы.

HTTP бөлігі (server.py) осы функцияларды шақырады. Барлық SQL осы файлда.
"""
import datetime as dt
import hashlib
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import security
from decision import STAGES, match_and_gaps, parse_salary

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("SKILLGAP_DB", str(ROOT / "data" / "skillgap.sqlite3"))).resolve()
SESSION_DAYS = 14
STATUSES = list(STAGES)

SEED = [
    ("Kaspi.kz", "Junior Python Developer", "Алматы", "450 000 ₸", "Python:3, SQL:3, Docker:2, Git:3"),
    ("Beeline Kazakhstan", "QA Automation Intern", "Алматы", "350 000 ₸", "Python:2, Selenium:3, Git:2"),
    ("Halyk Bank", "Junior Backend Engineer", "Алматы", "400 000 ₸", "Java:3, SQL:3, Git:2"),
    ("Kolesa Group", "DevOps Intern", "Алматы", "400 000 ₸", "Docker:3, Linux:3, Git:3"),
    ("Choco", "Junior Fullstack Developer", "Алматы", "420 000 ₸", "Python:3, React:3, Git:2"),
    ("Jusan Bank", "Data Engineer Trainee", "Астана", "350 000 ₸", "Python:3, SQL:4, ETL:2"),
    ("Air Astana", "IT Support Intern", "Алматы", "300 000 ₸", "Linux:2, Python:2, Git:2"),
    ("Magnum Tech", "Frontend Intern", "Алматы", "320 000 ₸", "JavaScript:3, React:3, Git:2"),
    ("Freedom Finance", "Junior Data Analyst", "Алматы", "380 000 ₸", "SQL:4, Python:3, Excel:4"),
    ("Technodom", "Junior Web Developer", "Алматы", "350 000 ₸", "JavaScript:3, HTML:4, CSS:4, Git:2"),
]

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    password_hash TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    version INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vacancies (id TEXT NOT NULL, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    company TEXT NOT NULL, role TEXT NOT NULL, city TEXT NOT NULL DEFAULT '', salary TEXT NOT NULL DEFAULT '',
    skills TEXT NOT NULL, status TEXT NOT NULL, date TEXT NOT NULL DEFAULT '', link TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '', demo INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id,id));
CREATE TABLE IF NOT EXISTS skills (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL COLLATE NOCASE, level INTEGER NOT NULL CHECK(level BETWEEN 1 AND 5),
    PRIMARY KEY(user_id,name));
CREATE TABLE IF NOT EXISTS plans (user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    id TEXT NOT NULL, skill TEXT NOT NULL, progress INTEGER NOT NULL CHECK(progress BETWEEN 0 AND 100),
    deadline TEXT NOT NULL DEFAULT '', resource TEXT NOT NULL DEFAULT '', PRIMARY KEY(user_id,id));
CREATE TABLE IF NOT EXISTS activity (id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, action TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS email_codes (id INTEGER PRIMARY KEY AUTOINCREMENT, purpose TEXT NOT NULL,
    email TEXT NOT NULL, code_hash TEXT NOT NULL, expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, used INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS activity_user ON activity(user_id, id);
"""
# Ескі дерекқорға жаңа бағандар қосылады (деректер жоғалмайды)
MIGRATIONS = {
    "users": [("failed_attempts", "INTEGER NOT NULL DEFAULT 0"), ("locked_until", "TEXT NOT NULL DEFAULT ''")],
    "activity": [("details", "TEXT NOT NULL DEFAULT ''")],
}

ACTION_TITLES = {
    "register": "Тіркелу", "login": "Жүйеге кіру", "login_failed": "Сәтсіз кіру", "locked": "Аккаунт бұғатталды",
    "logout": "Жүйеден шығу", "state_saved": "Деректер сақталды", "profile_updated": "Профиль өзгертілді",
    "password_changed": "Құпия сөз өзгертілді", "password_reset": "Құпия сөз қалпына келтірілді",
    "decision": "TOPSIS талдауы", "export": "Экспорт", "email_sent": "Хат жіберілді",
    "ai": "ЖИ сұрауы",
}


class ApiError(Exception):
    """Пайдаланушыға көрсетілетін қате және HTTP коды."""

    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.status, self.extra = status, extra


def now():
    return dt.datetime.now(dt.timezone.utc)


def iso(moment):
    return moment.isoformat()


@contextmanager
def connect():
    """Транзакция: сәтті болса commit, қате болса rollback, соңында байланыс жабылады."""
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 20000")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with connect() as c:
        c.executescript(SCHEMA)
        for table, columns in MIGRATIONS.items():
            have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
            for name, ddl in columns:
                if name not in have:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def log(c, uid, action, details=""):
    c.execute("INSERT INTO activity(user_id, action, details) VALUES(?,?,?)", (uid, action, details[:500]))


# ------------------------------------------------------------ тіркелу және кіру
def check_email(email):
    email = (email or "").strip().lower() if isinstance(email, str) else ""
    if not security.valid_email(email):
        raise ApiError("Электрондық пошта дұрыс емес")
    return email


def email_taken(c, email, exclude_uid=None):
    row = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    return row is not None and row["id"] != exclude_uid


def defaults_for_user(c, uid):
    for name, level in [("Python", 3), ("SQL", 2), ("Git", 4), ("JavaScript", 2)]:
        c.execute("INSERT INTO skills(user_id,name,level) VALUES(?,?,?)", (uid, name, level))
    for i, (company, role, city, salary, skills) in enumerate(SEED):
        c.execute("INSERT INTO vacancies(user_id,id,company,role,city,salary,skills,status,demo) "
                  "VALUES(?,?,?,?,?,?,?,?,1)", (uid, f"demo-{i + 1}", company, role, city, salary, skills,
                                                 "Жіберілді"))


def register(c, name, email, password, password2):
    name = (name or "").strip() if isinstance(name, str) else ""
    if not name or len(name) > 100:
        raise ApiError("Атыңызды енгізіңіз")
    email = check_email(email)
    problem = security.password_problem(password)
    if problem:
        raise ApiError(problem)
    if password != password2:
        raise ApiError("Құпия сөздер сәйкес келмейді")
    if email_taken(c, email):
        raise ApiError("Бұл пошта бұрын тіркелген", 409)
    cur = c.execute("INSERT INTO users(email,name,password_hash) VALUES(?,?,?)",
                    (email, name, security.hash_password(password)))
    uid = cur.lastrowid
    defaults_for_user(c, uid)
    log(c, uid, "register", email)
    return uid


def login(c, email, password):
    """Бес қате әрекеттен кейін аккаунт 15 минутқа бұғатталады."""
    email = check_email(email)
    row = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if row is None:
        raise ApiError("Пошта немесе құпия сөз қате", 401)
    if row["locked_until"] and row["locked_until"] > iso(now()):
        left = dt.datetime.fromisoformat(row["locked_until"]) - now()
        minutes = max(1, int(left.total_seconds() // 60) + 1)
        raise ApiError(f"Аккаунт уақытша бұғатталған. {minutes} минуттан кейін қайталаңыз.", 423)
    if not security.verify_password(password if isinstance(password, str) else "", row["password_hash"]):
        failed = row["failed_attempts"] + 1
        if failed >= security.MAX_FAILED_LOGINS:
            until = iso(now() + dt.timedelta(minutes=security.LOCK_MINUTES))
            c.execute("UPDATE users SET failed_attempts=0, locked_until=? WHERE id=?", (until, row["id"]))
            log(c, row["id"], "locked", f"{failed} қате әрекет")
            c.commit()                       # қате шыққанда да есептегіш сақталуы керек
            raise ApiError(f"Қате әрекеттер тым көп. Аккаунт {security.LOCK_MINUTES} минутқа бұғатталды.", 423)
        c.execute("UPDATE users SET failed_attempts=? WHERE id=?", (failed, row["id"]))
        log(c, row["id"], "login_failed", f"{failed}/{security.MAX_FAILED_LOGINS}")
        c.commit()
        raise ApiError(f"Пошта немесе құпия сөз қате. Қалған әрекет: "
                       f"{security.MAX_FAILED_LOGINS - failed}", 401)
    c.execute("UPDATE users SET failed_attempts=0, locked_until='' WHERE id=?", (row["id"],))
    log(c, row["id"], "login")
    return row["id"]


def create_session(c, uid):
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    c.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
              (digest, uid, iso(now() + dt.timedelta(days=SESSION_DAYS))))
    return token


def session_user(c, token):
    if not token:
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    return c.execute("SELECT users.* FROM sessions JOIN users ON users.id=sessions.user_id "
                     "WHERE token_hash=? AND expires_at>?", (digest, iso(now()))).fetchone()


def end_session(c, uid, token):
    """Сессияны аяқтау: токен дерекқордан өшіріледі, қорғалған деректерге қол жетпейді."""
    c.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
    log(c, uid, "logout")


# ------------------------------------------------------------ поштаға кодтар
def issue_code(c, purpose, email):
    code = security.new_code()
    c.execute("UPDATE email_codes SET used=1 WHERE purpose=? AND email=? AND used=0", (purpose, email))
    c.execute("INSERT INTO email_codes(purpose,email,code_hash,expires_at) VALUES(?,?,?,?)",
              (purpose, email, security.hash_code(code),
               iso(now() + dt.timedelta(minutes=security.CODE_MINUTES))))
    return code


def check_code(c, purpose, email, code):
    row = c.execute("SELECT * FROM email_codes WHERE purpose=? AND email=? AND used=0 ORDER BY id DESC LIMIT 1",
                    (purpose, email)).fetchone()
    if row is None or row["expires_at"] < iso(now()):
        raise ApiError("Код жарамсыз немесе мерзімі өтті. Жаңа код сұраңыз.")
    if row["attempts"] >= security.CODE_ATTEMPTS:
        raise ApiError("Код енгізу әрекеттері таусылды. Жаңа код сұраңыз.")
    if security.hash_code(str(code or "").strip()) != row["code_hash"]:
        c.execute("UPDATE email_codes SET attempts=attempts+1 WHERE id=?", (row["id"],))
        c.commit()
        raise ApiError("Код қате")
    c.execute("UPDATE email_codes SET used=1 WHERE id=?", (row["id"],))


def reset_password(c, email, code, password, password2):
    email = check_email(email)
    row = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    if row is None:
        raise ApiError("Код жарамсыз немесе мерзімі өтті. Жаңа код сұраңыз.")
    problem = security.password_problem(password)
    if problem:
        raise ApiError(problem)
    if password != password2:
        raise ApiError("Құпия сөздер сәйкес келмейді")
    check_code(c, "reset", email, code)
    c.execute("UPDATE users SET password_hash=?, failed_attempts=0, locked_until='' WHERE id=?",
              (security.hash_password(password), row["id"]))
    c.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))      # барлық құрылғыдан шығару
    log(c, row["id"], "password_reset")


# ------------------------------------------------------------ профиль
def profile(c, uid):
    row = c.execute("SELECT name,email,created_at FROM users WHERE id=?", (uid,)).fetchone()
    stats = c.execute("SELECT (SELECT COUNT(*) FROM vacancies WHERE user_id=?) v, "
                      "(SELECT COUNT(*) FROM skills WHERE user_id=?) s, "
                      "(SELECT COUNT(*) FROM plans WHERE user_id=?) p", (uid, uid, uid)).fetchone()
    last = c.execute("SELECT created_at FROM activity WHERE user_id=? AND action='login' ORDER BY id DESC "
                     "LIMIT 1 OFFSET 1", (uid,)).fetchone()
    return {"name": row["name"], "email": row["email"], "created_at": row["created_at"],
            "last_login": last["created_at"] if last else "", "vacancies": stats["v"],
            "skills": stats["s"], "plans": stats["p"]}


def update_profile(c, uid, name, email):
    name = (name or "").strip() if isinstance(name, str) else ""
    if not name or len(name) > 100:
        raise ApiError("Атыңызды енгізіңіз")
    email = check_email(email)
    if email_taken(c, email, exclude_uid=uid):
        raise ApiError("Бұл пошта басқа аккаунтқа тіркелген", 409)
    old = c.execute("SELECT name,email FROM users WHERE id=?", (uid,)).fetchone()
    if (old["name"], old["email"]) == (name, email):
        return False
    c.execute("UPDATE users SET name=?, email=? WHERE id=?", (name, email, uid))
    changes = [f"{k}: {old[k]} → {v}" for k, v in (("name", name), ("email", email)) if old[k] != v]
    log(c, uid, "profile_updated", "; ".join(changes))
    return True


def change_password(c, uid, old_password, password, password2):
    row = c.execute("SELECT password_hash FROM users WHERE id=?", (uid,)).fetchone()
    if not security.verify_password(old_password if isinstance(old_password, str) else "", row["password_hash"]):
        raise ApiError("Ағымдағы құпия сөз қате")
    problem = security.password_problem(password)
    if problem:
        raise ApiError(problem)
    if password != password2:
        raise ApiError("Жаңа құпия сөздер сәйкес келмейді")
    if password == old_password:
        raise ApiError("Жаңа құпия сөз ескісінен өзгеше болуы керек")
    c.execute("UPDATE users SET password_hash=? WHERE id=?", (security.hash_password(password), uid))
    log(c, uid, "password_changed")


# ------------------------------------------------------------ деректер
def get_state(c, uid):
    skills = [dict(r) for r in c.execute("SELECT name,level FROM skills WHERE user_id=? ORDER BY rowid", (uid,))]
    vacancies = [dict(r) for r in c.execute(
        "SELECT id,company,role,city,salary,skills,status,date,link,notes,demo FROM vacancies "
        "WHERE user_id=? ORDER BY rowid DESC", (uid,))]
    plans = [dict(r) for r in c.execute(
        "SELECT id,skill,progress,deadline,resource FROM plans WHERE user_id=? ORDER BY rowid", (uid,))]
    for v in vacancies:
        v["demo"] = bool(v["demo"])
    return {"skills": skills, "vacancies": vacancies, "plans": plans}


def _txt(v, limit=300):
    if not isinstance(v, str):
        raise ApiError("Мәтін түріндегі дерек күтілді")
    v = v.strip()
    if len(v) > limit:
        raise ApiError("Мәтін тым ұзын")
    return v


def validate_state(data):
    """Клиенттен келген деректерді толық тексеру (дерекқорға тек дұрыс мән жазылады)."""
    if not isinstance(data, dict):
        raise ApiError("Қате деректер пішімі")
    sk, va, pl = data.get("skills"), data.get("vacancies"), data.get("plans")
    if not isinstance(sk, list) or not isinstance(va, list) or not isinstance(pl, list):
        raise ApiError("Тізімдер толық емес")
    if len(sk) > 300 or len(va) > 3000 or len(pl) > 1000:
        raise ApiError("Жазбалар шегінен асты")
    out = {"skills": [], "vacancies": [], "plans": []}
    names, ids, pids = set(), set(), set()
    for s in sk:
        name, level = _txt(s.get("name", ""), 60), s.get("level")
        if (not name or not isinstance(level, int) or isinstance(level, bool) or not 1 <= level <= 5
                or name.casefold() in names):
            raise ApiError("Дағды дұрыс толтырылмаған")
        names.add(name.casefold())
        out["skills"].append((name, level))
    for v in va:
        id_ = _txt(v.get("id", ""), 100)
        if not id_ or id_ in ids:
            raise ApiError("Вакансия идентификаторы қайталанды")
        ids.add(id_)
        fields = [_txt(v.get(k, ""), lim) for k, lim in [("company", 100), ("role", 120), ("city", 80),
                  ("salary", 80), ("skills", 600), ("status", 40), ("date", 10), ("link", 2048),
                  ("notes", 2000)]]
        company, role, city, salary, skills, status, date, link, notes = fields
        if not company or not role or not skills or status not in STATUSES:
            raise ApiError("Вакансия мәліметтері дұрыс емес")
        if link and not link.startswith(("https://", "http://")):
            raise ApiError("Қате сілтеме")
        if date and not re.fullmatch(r"\d{4}-\d\d-\d\d", date):
            raise ApiError("Қате күн")
        out["vacancies"].append((id_, *fields, int(bool(v.get("demo", False)))))
    for p in pl:
        id_, skill = _txt(p.get("id", ""), 100), _txt(p.get("skill", ""), 80)
        progress = p.get("progress")
        deadline, resource = _txt(p.get("deadline", ""), 10), _txt(p.get("resource", ""), 2048)
        if (not id_ or id_ in pids or not skill or not isinstance(progress, int) or isinstance(progress, bool)
                or not 0 <= progress <= 100):
            raise ApiError("Оқу жоспары дұрыс толтырылмаған")
        if resource and not resource.startswith(("https://", "http://")):
            raise ApiError("Қате оқу ресурсы")
        if deadline and not re.fullmatch(r"\d{4}-\d\d-\d\d", deadline):
            raise ApiError("Қате мерзім")
        pids.add(id_)
        out["plans"].append((id_, skill, progress, deadline, resource))
    return out


def save_state(c, user, version, data):
    if not isinstance(version, int) or version != user["version"]:
        raise ApiError("Деректер басқа құрылғыда өзгерді. Бетті жаңартыңыз.", 409, conflict=True)
    validated = validate_state(data)
    uid = user["id"]
    before = get_state(c, uid)
    c.execute("DELETE FROM vacancies WHERE user_id=?", (uid,))
    c.execute("DELETE FROM skills WHERE user_id=?", (uid,))
    c.execute("DELETE FROM plans WHERE user_id=?", (uid,))
    c.executemany("INSERT INTO skills(user_id,name,level) VALUES(?,?,?)", [(uid, *r) for r in validated["skills"]])
    c.executemany("INSERT INTO vacancies(user_id,id,company,role,city,salary,skills,status,date,link,notes,demo) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", [(uid, *r) for r in validated["vacancies"]])
    c.executemany("INSERT INTO plans(user_id,id,skill,progress,deadline,resource) VALUES(?,?,?,?,?,?)",
                  [(uid, *r) for r in validated["plans"]])
    c.execute("UPDATE users SET version=version+1 WHERE id=?", (uid,))
    diff = (f"вакансия {len(before['vacancies'])}→{len(validated['vacancies'])}, "
            f"дағды {len(before['skills'])}→{len(validated['skills'])}, "
            f"мақсат {len(before['plans'])}→{len(validated['plans'])}")
    log(c, uid, "state_saved", diff)
    return version + 1


def search_vacancies(c, uid, q="", status="", sort="newest"):
    """Дерекқордан іздеу, шарт бойынша сүзу және сұрыптау."""
    sql = "SELECT id,company,role,city,salary,skills,status,date,demo FROM vacancies WHERE user_id=?"
    params = [uid]
    if status and status != "all":
        if status not in STATUSES:
            raise ApiError("Белгісіз мәртебе")
        sql += " AND status=?"
        params.append(status)
    rows = [dict(r) for r in c.execute(sql + " ORDER BY rowid DESC", params)]
    needle = (q or "").strip().casefold()
    if needle:                                       # LIKE қазақ әріптерінің регистрін ажыратпайды
        rows = [r for r in rows if needle in " ".join((r["company"], r["role"], r["city"], r["skills"])).casefold()]
    skills = [dict(r) for r in c.execute("SELECT name,level FROM skills WHERE user_id=?", (uid,))]
    for r in rows:
        r["match"], r["gaps"] = match_and_gaps(r, skills)
        r["salary_value"] = parse_salary(r["salary"])
    keys = {
        "newest": (lambda r: r["date"] or "", True),
        "match-desc": (lambda r: r["match"], True), "match-asc": (lambda r: r["match"], False),
        "salary-desc": (lambda r: r["salary_value"], True), "salary-asc": (lambda r: r["salary_value"], False),
        "company": (lambda r: r["company"].casefold(), False), "city": (lambda r: r["city"].casefold(), False),
        "status": (lambda r: STAGES.get(r["status"], 0), True),
    }
    if sort not in keys:
        raise ApiError("Белгісіз сұрыптау")
    key, reverse = keys[sort]
    rows.sort(key=key, reverse=reverse)
    return rows


def history(c, uid, q="", action="", limit=200):
    """Әрекеттер тарихын дерекқордан алу, іздеу және сүзу."""
    sql = "SELECT id,action,details,created_at FROM activity WHERE user_id=?"
    params = [uid]
    if action:
        if action not in ACTION_TITLES:
            raise ApiError("Белгісіз әрекет түрі")
        sql += " AND action=?"
        params.append(action)
    rows = [dict(r) for r in c.execute(sql + " ORDER BY id DESC LIMIT ?", [*params, 2000])]
    for r in rows:
        r["title"] = ACTION_TITLES.get(r["action"], r["action"])
    needle = (q or "").strip().casefold()
    if needle:
        rows = [r for r in rows if needle in f"{r['title']} {r['details']}".casefold()]
    return rows[:limit]


def stats(c, uid):
    """Қорытынды көрсеткіштер (есеп пен хат үшін)."""
    state = get_state(c, uid)
    vac = state["vacancies"]
    scores = [match_and_gaps(v, state["skills"])[0] for v in vac]
    by_status = {s: sum(1 for v in vac if v["status"] == s) for s in STATUSES}
    salaries = [parse_salary(v["salary"]) for v in vac if parse_salary(v["salary"])]
    return {"vacancies": len(vac), "avg_match": round(sum(scores) / len(scores)) if scores else 0,
            "max_salary": max(salaries) if salaries else 0,
            "avg_salary": round(sum(salaries) / len(salaries)) if salaries else 0,
            "by_status": by_status, "skills": len(state["skills"]), "plans": len(state["plans"])}
