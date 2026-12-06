"""SkillGap HTTP сервері: статикалық файлдар және JSON API.

Модульдер:
  database.py — SQLite кестелері мен барлық сұраулар
  security.py — құпия сөз хэші, ережелер, кодтар
  decision.py — TOPSIS шешім қабылдау әдісі
  mailer.py   — Gmail арқылы хат жіберу
  reports.py  — CSV және HTML/PDF есеп
  ai.py       — жасанды интеллект (Gemini / OpenAI-үйлесімді API)
"""
import json
import os
import threading
import urllib.parse
import webbrowser
from contextlib import contextmanager
from http import cookies
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ai
import database as db
import mailer
import reports
from decision import CRITERIA, DEFAULT_WEIGHTS, rank_vacancies

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "skillgap_work"
HOST = os.environ.get("SKILLGAP_HOST", "127.0.0.1")
PORT = int(os.environ.get("SKILLGAP_PORT", "8765"))
COOKIE_SECURE = os.environ.get("SKILLGAP_HTTPS", "") == "1"
LOCK = threading.RLock()
COOKIE = "sg_session"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def log_message(self, fmt, *args):
        print("[SkillGap]", fmt % args)

    def end_headers(self):
        # Статикалық файлдар: браузер әр жолы серверден жаңа нұсқаны тексереді (ескі кэш қалмайды)
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    # ------------------------------------------------------------ жауаптар
    def send_bytes(self, raw, content_type, status=200, cookie=None, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(raw)

    def send_json(self, obj, status=200, cookie=None):
        self.send_bytes(json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                        status, cookie)

    def cookie_header(self, token="", max_age=None):
        parts = [f"{COOKIE}={token}", "HttpOnly", "SameSite=Lax", "Path=/"]
        if COOKIE_SECURE:
            parts.append("Secure")
        if max_age is not None:
            parts.append(f"Max-Age={max_age}")
        return "; ".join(parts)

    def token(self):
        jar = cookies.SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
        except cookies.CookieError:
            return ""
        return jar[COOKIE].value if COOKIE in jar else ""

    def check_origin(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parts = urllib.parse.urlsplit(origin)
        return parts.netloc == self.headers.get("Host", "") and parts.scheme in ("http", "https")

    def body(self):
        size = int(self.headers.get("Content-Length", "0"))
        if size > 2_000_000 or size < 1:
            raise db.ApiError("Өтініш көлемі қате")
        payload = json.loads(self.rfile.read(size).decode("utf-8"))
        if not isinstance(payload, dict):
            raise db.ApiError("Қате JSON")
        return payload

    def require_user(self, c):
        user = db.session_user(c, self.token())
        if not user:
            raise db.ApiError("Сессия аяқталды, қайта кіріңіз", 401)   # авторизациясыз кіруге шектеу
        return user

    def handle_api(self, method):
        url = urllib.parse.urlsplit(self.path)
        path, query = url.path[len("/api/"):], dict(urllib.parse.parse_qsl(url.query))
        try:
            if method == "POST" and not self.check_origin():
                raise db.ApiError("Origin рұқсат етілмеген", 403)
            payload = self.body() if method == "POST" else {}
            ai_route = AI_ROUTES.get((method, path))
            if ai_route is not None:                     # ЖИ: желі сұрауы құлыпсыз орындалады
                return ai_route(self, payload)
            route = ROUTES.get((method, path))
            if route is None:
                raise db.ApiError("Табылмады", 404)
            with locked() as c:
                return route(self, c, payload, query)
        except db.ApiError as error:
            return self.send_json({"error": str(error), **error.extra}, error.status)
        except (mailer.MailError, ai.AIError) as error:
            return self.send_json({"error": str(error)}, 502)
        except (ValueError, KeyError, TypeError) as error:
            return self.send_json({"error": str(error)[:250] or "Қате сұрау"}, 400)
        except Exception as error:                                   # дерекқор және басқа қателер
            print("API ERROR:", repr(error))
            return self.send_json({"error": "Сервер қатесі. Әрекетті қайталаңыз."}, 500)

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self.handle_api("GET")
        if urllib.parse.urlsplit(self.path).path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        if not self.path.startswith("/api/"):
            return self.send_json({"error": "Табылмады"}, 404)
        return self.handle_api("POST")


@contextmanager
def locked():
    """Дерекқорға қысқа транзакция (бір мезетте бір жазу)."""
    with LOCK, db.connect() as c:
        yield c


# ================================================================ API өңдегіштері
def api_health(h, c, p, q):
    h.send_json({"ok": True, "db": "sqlite", "mail": mailer.is_configured()})


def api_register_code(h, c, p, q):
    """Тіркелу: поштаға растау коды (пошта бапталса)."""
    email = db.check_email(p.get("email"))
    if db.email_taken(c, email):
        raise db.ApiError("Бұл пошта бұрын тіркелген", 409)
    code = db.issue_code(c, "register", email)
    mailer.send(email, f"SkillGap — тіркелу коды: {code}",
                f"Сәлеметсіз бе!\n\nSkillGap тіркелу коды: {code}\nКод 10 минут жарамды.")
    h.send_json({"ok": True})


def api_register(h, c, p, q):
    if mailer.is_configured():                                    # поштаны растау
        db.check_code(c, "register", db.check_email(p.get("email")), p.get("code"))
    uid = db.register(c, p.get("name"), p.get("email"), p.get("password"), p.get("password2"))
    token = db.create_session(c, uid)
    h.send_json({"ok": True}, cookie=h.cookie_header(token, db.SESSION_DAYS * 86400))


def api_login(h, c, p, q):
    uid = db.login(c, p.get("email"), p.get("password"))
    token = db.create_session(c, uid)
    h.send_json({"ok": True}, cookie=h.cookie_header(token, db.SESSION_DAYS * 86400))


def api_logout(h, c, p, q):
    user = h.require_user(c)
    db.end_session(c, user["id"], h.token())
    h.send_json({"ok": True}, cookie=h.cookie_header("", 0))


def api_me(h, c, p, q):
    user = h.require_user(c)
    h.send_json({"user": {"name": user["name"], "email": user["email"]}, "data": db.get_state(c, user["id"]),
                 "version": user["version"], "mail": mailer.is_configured()})


def api_state(h, c, p, q):
    user = h.require_user(c)
    h.send_json({"ok": True, "version": db.save_state(c, user, p.get("version"), p.get("data"))})


def api_vacancies(h, c, p, q):
    user = h.require_user(c)
    rows = db.search_vacancies(c, user["id"], q.get("q", ""), q.get("status", ""), q.get("sort", "newest"))
    h.send_json({"rows": rows})


def api_profile(h, c, p, q):
    user = h.require_user(c)
    h.send_json(db.profile(c, user["id"]))


def api_profile_update(h, c, p, q):
    user = h.require_user(c)
    changed = db.update_profile(c, user["id"], p.get("name"), p.get("email"))
    h.send_json({"ok": True, "changed": changed, "profile": db.profile(c, user["id"])})


def api_password_change(h, c, p, q):
    user = h.require_user(c)
    db.change_password(c, user["id"], p.get("old"), p.get("password"), p.get("password2"))
    h.send_json({"ok": True})


def api_password_forgot(h, c, p, q):
    """Жауап бәріне бірдей: поштаның тіркелгенін бөгде адам біле алмайды."""
    email = db.check_email(p.get("email"))
    if not mailer.is_configured():
        raise db.ApiError("Пошта бапталмаған, код жіберу мүмкін емес", 503)
    if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
        code = db.issue_code(c, "reset", email)
        mailer.send(email, f"SkillGap — қалпына келтіру коды: {code}",
                    f"Сәлеметсіз бе!\n\nҚұпия сөзді қалпына келтіру коды: {code}\n"
                    "Код 10 минут жарамды. Егер сіз сұрамасаңыз, хатты елемеңіз.")
    h.send_json({"ok": True})


def api_password_reset(h, c, p, q):
    db.reset_password(c, p.get("email"), p.get("code"), p.get("password"), p.get("password2"))
    h.send_json({"ok": True})


def api_decision(h, c, p, q):
    user = h.require_user(c)
    state = db.get_state(c, user["id"])
    result = rank_vacancies(state["vacancies"], state["skills"], p.get("weights"))
    best = result["rows"][0]
    db.log(c, user["id"], "decision",
           f"Үздік: {best['company']} — {best['role']} (C = {best['closeness']:.3f})")
    h.send_json(result)


def api_decision_meta(h, c, p, q):
    h.require_user(c)
    h.send_json({"criteria": [{"key": k, "title": t, "benefit": b} for k, t, b in CRITERIA],
                 "weights": DEFAULT_WEIGHTS})


def api_history(h, c, p, q):
    user = h.require_user(c)
    h.send_json({"rows": db.history(c, user["id"], q.get("q", ""), q.get("action", "")),
                 "actions": db.ACTION_TITLES})


def api_export_csv(h, c, p, q):
    user = h.require_user(c)
    raw = reports.vacancies_csv(db.get_state(c, user["id"]))
    db.log(c, user["id"], "export", "CSV")
    h.send_bytes(raw, "text/csv; charset=utf-8", filename="skillgap_vacancies.csv")


def api_report(h, c, p, q):
    user = h.require_user(c)
    state, stats = db.get_state(c, user["id"]), db.stats(c, user["id"])
    db.log(c, user["id"], "export", "HTML/PDF есеп")
    h.send_bytes(reports.html_report(user["name"], state, stats).encode(), "text/html; charset=utf-8")


def api_email_report(h, c, p, q):
    user = h.require_user(c)
    to = p.get("to") if isinstance(p.get("to"), str) else ""
    note = p.get("note") if isinstance(p.get("note"), str) else ""
    state, stats = db.get_state(c, user["id"]), db.stats(c, user["id"])
    body = (note.strip() + "\n\n" if note.strip() else "") + reports.summary_text(user["name"], stats)
    mailer.send(to, "SkillGap — вакансиялар есебі", body,
                [("skillgap_vacancies.csv", reports.vacancies_csv(state), "text/csv")])
    db.log(c, user["id"], "email_sent", to.strip())
    h.send_json({"ok": True})


# ---------------------------------------------------------------- жасанды интеллект
def api_ai_info(h, c, p, q):
    h.require_user(c)
    h.send_json({**ai.info(), "modes": ai.MODES, "limit": ai.HOURLY_LIMIT})


def ai_begin(h):
    """1-кезең (құлып ішінде): сессия, баптау және сағаттық шекті тексеру, деректерді алу.
    ЖИ сұрауы ұзаққа созылуы мүмкін, сондықтан ол құлыптан тыс орындалады."""
    with locked() as c:
        user = h.require_user(c)
        if not ai.is_configured():
            raise db.ApiError("ЖИ бапталмаған: server.py жанына ai_config.json файлын қосыңыз (README).", 503)
        used = c.execute("SELECT COUNT(*) FROM activity WHERE user_id=? AND action='ai' "
                         "AND created_at > datetime('now','-1 hour')", (user["id"],)).fetchone()[0]
        if used >= ai.HOURLY_LIMIT:
            raise db.ApiError(f"ЖИ сұрауларының сағаттық шегі ({ai.HOURLY_LIMIT}) таусылды. "
                              "Біраз уақыттан кейін қайталаңыз.", 429)
        return user["id"], user["name"], db.get_state(c, user["id"])


def ai_finish(uid, details):
    """3-кезең: нәтижені әрекеттер тарихына жазу."""
    with locked() as c:
        db.log(c, uid, "ai", details)


def api_ai_chat(h, p):
    uid, name, state = ai_begin(h)
    messages = ai.clean_messages(p.get("messages"))
    reply = ai.chat(name, state, messages)
    ai_finish(uid, "Чат: " + messages[-1]["text"][:150])
    h.send_json({"reply": reply})


def api_ai_vacancy(h, p):
    mode, vid = p.get("mode"), p.get("id")
    if mode not in ai.MODES or not isinstance(vid, str):
        raise db.ApiError("Вакансия мен талдау түрін таңдаңыз")
    uid, name, state = ai_begin(h)
    reply = ai.vacancy_advice(name, state, vid, mode)
    v = next(v for v in state["vacancies"] if v["id"] == vid)
    ai_finish(uid, f"{ai.MODES[mode]}: {v['company']} — {v['role']}")
    h.send_json({"reply": reply, "title": f"{ai.MODES[mode]} · {v['company']}"})


def api_ai_plan(h, p):
    uid, name, state = ai_begin(h)
    result = ai.learning_plan(name, state)
    ai_finish(uid, "Оқу жоспары: " + ", ".join(g["skill"] for g in result["goals"]))
    h.send_json(result)


AI_ROUTES = {
    ("POST", "ai/chat"): api_ai_chat, ("POST", "ai/vacancy"): api_ai_vacancy, ("POST", "ai/plan"): api_ai_plan,
}

ROUTES = {
    ("GET", "health"): api_health, ("GET", "me"): api_me, ("GET", "profile"): api_profile,
    ("GET", "vacancies"): api_vacancies, ("GET", "history"): api_history,
    ("GET", "decision"): api_decision_meta, ("GET", "export.csv"): api_export_csv,
    ("GET", "report"): api_report, ("GET", "ai"): api_ai_info,
    ("POST", "register/code"): api_register_code, ("POST", "register"): api_register,
    ("POST", "login"): api_login, ("POST", "logout"): api_logout, ("POST", "state"): api_state,
    ("POST", "profile"): api_profile_update, ("POST", "password/change"): api_password_change,
    ("POST", "password/forgot"): api_password_forgot, ("POST", "password/reset"): api_password_reset,
    ("POST", "decision"): api_decision, ("POST", "email/report"): api_email_report,
}


def make_server(host=HOST, port=PORT):
    db.init_db()
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    server = make_server()
    print(f"\nSkillGap ready: http://{HOST}:{PORT}/")
    print("SQLite database:", db.DB)
    print("Пошта:", "бапталған" if mailer.is_configured() else "бапталмаған (mail_config.json)")
    info = ai.info()
    print("ЖИ:", f"бапталған ({info['provider']}, {info['model']})" if info["configured"]
          else "бапталмаған (ai_config.json)")
    print("Stop server: Ctrl+C\n")
    if os.environ.get("SKILLGAP_OPEN_BROWSER", "1") == "1" and HOST in ("127.0.0.1", "localhost"):
        threading.Timer(1.2, lambda: webbrowser.open(f"http://{HOST}:{PORT}/")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
