"""SkillGap автотестері: қауіпсіздік, TOPSIS, дерекқор және HTTP API.

Іске қосу (жоба папкасынан):  python -m unittest discover -s tests -v
Тесттер бөлек уақытша дерекқорды қолданады, нақты хат жібермейді.
"""
import http.cookiejar
import json
import os
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp()
os.environ["SKILLGAP_DB"] = os.path.join(TMP, "test.sqlite3")

import ai                       # noqa: E402
import database as db          # noqa: E402
import decision                # noqa: E402
import mailer                  # noqa: E402
import security                # noqa: E402
import server                  # noqa: E402


class SecurityTests(unittest.TestCase):
    def test_hash_and_verify(self):
        stored = security.hash_password("Secret123")
        self.assertNotIn("Secret123", stored)
        self.assertTrue(security.verify_password("Secret123", stored))
        self.assertFalse(security.verify_password("secret123", stored))

    def test_old_pbkdf2_hash_still_works(self):
        import base64, hashlib
        salt = b"0123456789abcdef"
        raw = hashlib.pbkdf2_hmac("sha256", b"OldPass1", salt, 260000)
        old = f"pbkdf2_sha256$260000${base64.b64encode(salt).decode()}${base64.b64encode(raw).decode()}"
        self.assertTrue(security.verify_password("OldPass1", old))

    def test_password_rules(self):
        self.assertIsNotNone(security.password_problem("short1"))
        self.assertIsNotNone(security.password_problem("onlyletters"))
        self.assertIsNone(security.password_problem("Letters123"))
        self.assertFalse(security.valid_email("bad@mail"))
        self.assertTrue(security.valid_email("ok@mail.kz"))


class DecisionTests(unittest.TestCase):
    def test_dominant_alternative_wins(self):
        res = decision.topsis([[90, 500, 0, 5], [50, 300, 3, 2], [10, 100, 6, 1]],
                              [0.4, 0.3, 0.2, 0.1], [True, True, False, True])
        self.assertEqual(res["ranking"], [0, 1, 2])
        self.assertAlmostEqual(res["closeness"][0], 1.0)
        self.assertAlmostEqual(res["closeness"][2], 0.0)

    def test_weights_change_ranking(self):
        vac = [{"id": "a", "company": "A", "role": "r", "salary": "200 000 ₸", "skills": "Python:2",
                "status": "Жіберілді"},
               {"id": "b", "company": "B", "role": "r", "salary": "900 000 ₸", "skills": "Rust:5",
                "status": "Жіберілді"}]
        skills = [{"name": "Python", "level": 3}]
        by_match = decision.rank_vacancies(vac, skills, {"match": 1, "salary": 0, "gaps": 0, "stage": 0})
        by_salary = decision.rank_vacancies(vac, skills, {"match": 0, "salary": 1, "gaps": 0, "stage": 0})
        self.assertEqual(by_match["rows"][0]["id"], "a")
        self.assertEqual(by_salary["rows"][0]["id"], "b")

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            decision.topsis([], [1], [True])
        with self.assertRaises(ValueError):
            decision.topsis([[1, 2]], [0, 0], [True, True])
        self.assertEqual(decision.parse_salary("450 000 ₸"), 450000)


class ServerCase(unittest.TestCase):
    """Нақты HTTP сервер бөлек ағында іске қосылады."""

    @classmethod
    def setUpClass(cls):
        cls.mails = []
        mailer.TEST_TRANSPORT = lambda to, subject, body, att: cls.mails.append((to, subject, body, att))
        cls.srv = server.make_server("127.0.0.1", 0)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/api/"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        mailer.TEST_TRANSPORT = None

    def client(self):
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, opener, path, body=None):
        req = urllib.request.Request(self.base + path, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with opener.open(req) as resp:
                raw = resp.read()
                return resp.status, (json.loads(raw) if resp.headers.get_content_type() == "application/json"
                                     else raw)
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def code(self):
        return re.search(r"\b(\d{6})\b", self.mails[-1][2]).group(1)

    def register(self, email, password="Secret123"):
        user = self.client()
        self.call(user, "register/code", {"email": email})
        status, _ = self.call(user, "register", {"name": "Тест", "email": email, "password": password,
                                                  "password2": password, "code": self.code()})
        self.assertEqual(status, 200)
        return user


class ApiTests(ServerCase):
    def test_registration_rules(self):
        user = self.client()
        status, res = self.call(user, "register", {"name": "А", "email": "r1@mail.kz", "password": "Secret123",
                                                    "password2": "Other123", "code": "000000"})
        self.assertEqual(status, 400)                        # код жоқ / құпия сөз сәйкес емес
        self.register("r1@mail.kz")
        status, res = self.call(self.client(), "register/code", {"email": "r1@mail.kz"})
        self.assertEqual(status, 409)                        # пошта бұрын тіркелген
        status, _ = self.call(self.client(), "me")
        self.assertEqual(status, 401)                        # авторизациясыз кіруге болмайды

    def test_login_lockout(self):
        self.register("lock@mail.kz")
        anon = self.client()
        for _ in range(4):
            self.assertEqual(self.call(anon, "login", {"email": "lock@mail.kz", "password": "wrong1"})[0], 401)
        self.assertEqual(self.call(anon, "login", {"email": "lock@mail.kz", "password": "wrong1"})[0], 423)
        status, res = self.call(anon, "login", {"email": "lock@mail.kz", "password": "Secret123"})
        self.assertEqual(status, 423)                        # дұрыс құпия сөз болса да бұғатталған

    def test_profile_password_and_reset(self):
        user = self.register("p1@mail.kz")
        status, res = self.call(user, "profile", {"name": "Жаңа Ат", "email": "p2@mail.kz"})
        self.assertEqual((status, res["profile"]["email"]), (200, "p2@mail.kz"))
        self.assertEqual(self.call(user, "password/change", {"old": "Bad12345", "password": "Newpass1",
                                                             "password2": "Newpass1"})[0], 400)
        self.assertEqual(self.call(user, "password/change", {"old": "Secret123", "password": "Newpass1",
                                                             "password2": "Newpass1"})[0], 200)
        anon = self.client()
        self.call(anon, "password/forgot", {"email": "p2@mail.kz"})
        code = self.code()
        self.assertEqual(self.call(anon, "password/reset", {"email": "p2@mail.kz", "code": code,
                                                            "password": "Reset123", "password2": "Reset123"})[0], 200)
        self.assertEqual(self.call(anon, "password/reset", {"email": "p2@mail.kz", "code": code,
                                                            "password": "Again123", "password2": "Again123"})[0], 400)
        self.assertEqual(self.call(anon, "login", {"email": "p2@mail.kz", "password": "Reset123"})[0], 200)

    def test_search_decision_history_export_email(self):
        user = self.register("d1@mail.kz")
        status, res = self.call(user, "vacancies?q=python&sort=salary-desc")
        self.assertEqual(status, 200)
        self.assertTrue(all("python" in r["skills"].lower() or "python" in r["role"].lower() for r in res["rows"]))
        salaries = [r["salary_value"] for r in res["rows"]]
        self.assertEqual(salaries, sorted(salaries, reverse=True))
        status, res = self.call(user, "decision", {"weights": {"match": 0.5, "salary": 0.3, "gaps": 0.1,
                                                                "stage": 0.1}})
        self.assertEqual(len(res["rows"]), 10)
        self.assertGreaterEqual(res["rows"][0]["closeness"], res["rows"][-1]["closeness"])
        status, raw = self.call(user, "export.csv")
        self.assertIn("Kaspi.kz", raw.decode("utf-8-sig"))
        self.assertEqual(self.call(user, "email/report", {"to": "bad-address"})[0], 502)
        self.assertEqual(self.call(user, "email/report", {"to": "boss@mail.kz"})[0], 200)
        self.assertEqual(self.mails[-1][3][0][0], "skillgap_vacancies.csv")
        status, res = self.call(user, "history?action=decision")
        self.assertEqual(len(res["rows"]), 1)
        self.assertIn("Үздік", res["rows"][0]["details"])

    def test_logout_closes_session(self):
        user = self.register("out@mail.kz")
        self.assertEqual(self.call(user, "logout", {})[0], 200)
        self.assertEqual(self.call(user, "me")[0], 401)

    def test_state_validation(self):
        user = self.register("st@mail.kz")
        status, me = self.call(user, "me")
        bad = {**me["data"], "skills": [{"name": "Python", "level": 9}]}
        self.assertEqual(self.call(user, "state", {"version": me["version"], "data": bad})[0], 400)
        good = {**me["data"], "skills": [{"name": "Python", "level": 4}]}
        self.assertEqual(self.call(user, "state", {"version": me["version"], "data": good})[0], 200)
        self.assertEqual(self.call(user, "state", {"version": me["version"], "data": good})[0], 409)


class AiTests(ServerCase):
    """ЖИ: нақты провайдерге сұрау жіберілмейді, ai.TEST_TRANSPORT ауыстырады."""

    def setUp(self):
        self.prompts = []
        self.answer = "Сәлем! **Python** дағдыңызды дамытыңыз."
        ai.TEST_TRANSPORT = lambda system, messages, json_mode: (
            self.prompts.append((system, messages, json_mode)) or self.answer)

    def tearDown(self):
        ai.TEST_TRANSPORT = None

    def test_chat_uses_user_data(self):
        user = self.register("ai1@mail.kz")
        status, info = self.call(user, "ai")
        self.assertEqual((status, info["configured"]), (200, True))
        status, res = self.call(user, "ai/chat", {"messages": [{"role": "user", "text": "Не үйренейін?"}]})
        self.assertEqual((status, res["reply"]), (200, self.answer))
        system, messages, _ = self.prompts[-1]
        self.assertIn("Kaspi.kz", system)                     # ЖИ пайдаланушы вакансияларын көреді
        self.assertIn("Python 3/5", system)                   # және дағды деңгейлерін
        self.assertNotIn("Тест", system)                      # пайдаланушы аты ЖИ-ге жіберілмейді
        self.assertEqual(messages[-1]["text"], "Не үйренейін?")
        self.assertEqual(self.call(self.client(), "ai/chat", {"messages": []})[0], 401)   # авторизациясыз жоқ
        status, res = self.call(user, "history?action=ai")
        self.assertIn("Не үйренейін?", res["rows"][0]["details"])

    def test_chat_validation(self):
        user = self.register("ai2@mail.kz")
        self.assertEqual(self.call(user, "ai/chat", {"messages": [{"role": "assistant", "text": "x"}]})[0], 400)
        self.assertEqual(self.call(user, "ai/chat", {"messages": [{"role": "user", "text": "x" * 2001}]})[0], 400)
        self.assertEqual(self.call(user, "ai/chat", {"messages": "hello"})[0], 400)

    def test_vacancy_modes(self):
        user = self.register("ai3@mail.kz")
        vid = self.call(user, "me")[1]["data"]["vacancies"][0]["id"]
        self.assertEqual(self.call(user, "ai/vacancy", {"id": vid, "mode": "poem"})[0], 400)
        self.assertEqual(self.call(user, "ai/vacancy", {"id": "nope", "mode": "letter"})[0], 400)
        for mode in ai.MODES:
            status, res = self.call(user, "ai/vacancy", {"id": vid, "mode": mode})
            self.assertEqual(status, 200)
            self.assertIn(ai.MODES[mode], res["title"])
        self.assertIn("ВАКАНСИЯ:", self.prompts[-1][1][0]["text"])

    def test_learning_plan_json(self):
        user = self.register("ai4@mail.kz")
        self.answer = ('```json\n{"summary": "Алдымен SQL.", "goals": [{"skill": "sql", "weeks": 40, '
                       '"why": "5 вакансияда", "steps": ["JOIN", "GROUP BY"], "resource": "SQLBolt"}]}\n```')
        status, res = self.call(user, "ai/plan", {})
        self.assertEqual(status, 200)
        self.assertTrue(self.prompts[-1][2])                  # JSON режимі сұралды
        goal = res["goals"][0]
        self.assertEqual((goal["skill"], goal["weeks"]), ("SQL", 12))   # атау түзетілді, апта шектелді
        self.assertRegex(goal["deadline"], r"^\d{4}-\d\d-\d\d$")
        self.answer = "кешіріңіз, JSON жоқ"
        self.assertEqual(self.call(user, "ai/plan", {})[0], 502)

    def test_hourly_limit_and_provider_error(self):
        user = self.register("ai5@mail.kz")
        old, ai.HOURLY_LIMIT = ai.HOURLY_LIMIT, 2
        try:
            msg = {"messages": [{"role": "user", "text": "сәлем"}]}
            self.assertEqual(self.call(user, "ai/chat", msg)[0], 200)
            self.assertEqual(self.call(user, "ai/chat", msg)[0], 200)
            self.assertEqual(self.call(user, "ai/chat", msg)[0], 429)
        finally:
            ai.HOURLY_LIMIT = old
        user2 = self.register("ai6@mail.kz")

        def fail(*_):
            raise ai.AIError("ЖИ серверіне қосылу мүмкін болмады.")
        ai.TEST_TRANSPORT = fail
        status, res = self.call(user2, "ai/chat", {"messages": [{"role": "user", "text": "сәлем"}]})
        self.assertEqual(status, 502)
        self.assertIn("қосылу", res["error"])

    def test_not_configured(self):
        ai.TEST_TRANSPORT = None
        saved = ai.CONFIG_FILE, {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("SKILLGAP_AI")}
        ai.CONFIG_FILE = ai.Path(TMP) / "no_ai_config.json"
        try:
            user = self.register("ai7@mail.kz")
            self.assertFalse(self.call(user, "ai")[1]["configured"])
            self.assertEqual(self.call(user, "ai/chat", {"messages": [{"role": "user", "text": "x"}]})[0], 503)
        finally:
            ai.CONFIG_FILE = saved[0]
            os.environ.update(saved[1])

    def test_gemini_request_format(self):
        sent = {}

        def fake_post(url, headers, body):
            sent.update(url=url, headers=headers, body=body)
            return {"candidates": [{"content": {"parts": [{"text": "Жауап"}]}}]}
        old = ai._post
        ai._post = fake_post
        try:
            cfg = {"provider": "gemini", "key": "k123", "model": "gemini-flash-latest", "base_url": ""}
            text = ai._gemini(cfg, "жүйе", [{"role": "user", "text": "a"}, {"role": "assistant", "text": "b"},
                                             {"role": "user", "text": "c"}], False)
        finally:
            ai._post = old
        self.assertEqual(text, "Жауап")
        self.assertIn("gemini-flash-latest:generateContent", sent["url"])
        self.assertEqual(sent["headers"]["x-goog-api-key"], "k123")       # кілт URL-де емес, тақырыпта
        self.assertEqual([c["role"] for c in sent["body"]["contents"]], ["user", "model", "user"])
        self.assertNotIn("generationConfig", sent["body"])


if __name__ == "__main__":
    unittest.main()
