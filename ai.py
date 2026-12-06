"""Жасанды интеллект (ЖИ): мансап кеңесшісі, вакансияны талдау, оқу жоспары.

Қосымша кітапхана қажет емес — тек Python стандартты кітапханасы (urllib).
Екі провайдер қолданылады:
  1) Google Gemini (тегін кілт): https://aistudio.google.com/apikey
  2) OpenAI-үйлесімді кез келген API (Groq, OpenRouter, OpenAI т.б.)

Баптау (екі жолдың бірі):
  1) ai_config.json файлы (server.py жанында), мысалы:
       {"provider": "gemini", "api_key": "AIza...", "model": "gemini-flash-latest"}
       {"provider": "openai", "api_key": "gsk_...", "model": "llama-3.3-70b-versatile",
        "base_url": "https://api.groq.com/openai/v1"}
  2) орта айнымалылары: SKILLGAP_AI_PROVIDER, SKILLGAP_AI_KEY, SKILLGAP_AI_MODEL, SKILLGAP_AI_BASE_URL.

Кілт тек серверде сақталады, браузерге ешқашан жіберілмейді.
"""
import datetime as dt
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from pathlib import Path

from decision import STAGES, match_and_gaps, parse_skills

CONFIG_FILE = Path(__file__).resolve().parent / "ai_config.json"
DEFAULT_MODELS = {"gemini": "gemini-flash-latest", "openai": "gpt-4o-mini"}
DEFAULT_BASE = {"openai": "https://api.openai.com/v1"}
TIMEOUT = 60
HOURLY_LIMIT = 30              # бір пайдаланушыға сағатына ЖИ сұрауы (кілт квотасын қорғау)
MAX_MESSAGES = 20              # чат тарихының ұзындығы
MAX_MESSAGE_CHARS = 2000

# Автотестер үшін: (system, messages, json_mode) қабылдап, мәтін қайтаратын функция
TEST_TRANSPORT = None

MODES = {
    "analysis": "Вакансияны талдау",
    "letter": "Ілеспе хат (cover letter)",
    "interview": "Сұхбатқа дайындық сұрақтары",
}


class AIError(ValueError):
    """ЖИ жауап бермеді (пайдаланушыға түсінікті мәтін)."""


# ------------------------------------------------------------ баптау
def config():
    cfg = {}
    if CONFIG_FILE.exists():
        try:
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except (OSError, ValueError):
            pass
    provider = (os.environ.get("SKILLGAP_AI_PROVIDER") or cfg.get("provider") or "gemini").strip().lower()
    if provider not in DEFAULT_MODELS:
        provider = "gemini"
    return {
        "provider": provider,
        "key": (os.environ.get("SKILLGAP_AI_KEY") or cfg.get("api_key") or "").strip(),
        "model": (os.environ.get("SKILLGAP_AI_MODEL") or cfg.get("model") or DEFAULT_MODELS[provider]).strip(),
        "base_url": (os.environ.get("SKILLGAP_AI_BASE_URL") or cfg.get("base_url")
                     or DEFAULT_BASE.get(provider, "")).strip().rstrip("/"),
    }


def is_configured():
    if TEST_TRANSPORT is not None:
        return True
    c = config()
    return bool(c["key"]) and not c["key"].startswith("СІЗДІҢ")


def info():
    c = config()
    return {"configured": is_configured(), "provider": c["provider"], "model": c["model"]}


def _ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


# ------------------------------------------------------------ провайдерге сұрау
def _post(url, headers, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=_ssl_context()) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:300]
        print("AI HTTP ERROR:", error.code, detail)
        if error.code in (400, 401, 403) and re.search(r"key|auth|permission", detail, re.I):
            raise AIError("ЖИ кілті қате немесе рұқсат жоқ. ai_config.json файлын тексеріңіз.") from error
        if error.code == 404:
            raise AIError("ЖИ моделі табылмады. ai_config.json ішіндегі \"model\" атауын тексеріңіз.") from error
        if error.code == 429:
            raise AIError("ЖИ сұраулар шегі таусылды. Бір минуттан кейін қайталаңыз.") from error
        raise AIError(f"ЖИ сервері қате қайтарды (HTTP {error.code}).") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise AIError("ЖИ серверіне қосылу мүмкін болмады. Интернетті тексеріңіз.") from error
    except ValueError as error:
        raise AIError("ЖИ жауабын оқу мүмкін болмады.") from error


def _gemini(c, system, messages, json_mode):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{c['model']}:generateContent"
    body = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["text"]}]}
                     for m in messages],
    }
    # temperature/top_p жіберілмейді: жаңа Gemini модельдерінде бұл параметрлер ескірген
    if json_mode:
        body["generationConfig"] = {"responseMimeType": "application/json"}
    data = _post(url, {"x-goog-api-key": c["key"]}, body)
    try:
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip()
    except (KeyError, IndexError, TypeError):
        reason = (data.get("promptFeedback") or {}).get("blockReason") if isinstance(data, dict) else None
        raise AIError("ЖИ жауап бермеді" + (f" ({reason})" if reason else "") + ". Сұрақты өзгертіп көріңіз.")


def _openai(c, system, messages, json_mode):
    body = {"model": c["model"],
            "messages": [{"role": "system", "content": system}]
            + [{"role": m["role"], "content": m["text"]} for m in messages]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    data = _post(c["base_url"] + "/chat/completions", {"Authorization": f"Bearer {c['key']}"}, body)
    try:
        return (data["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError):
        raise AIError("ЖИ жауап бермеді. Сұрақты өзгертіп көріңіз.")


def complete(system, messages, json_mode=False):
    """messages: [{"role": "user"|"assistant", "text": "..."}] → ЖИ жауабы (мәтін)."""
    if TEST_TRANSPORT is not None:
        return TEST_TRANSPORT(system, messages, json_mode)
    if not is_configured():
        raise AIError("ЖИ бапталмаған: server.py жанына ai_config.json файлын қосыңыз (README қараңыз).")
    c = config()
    text = (_gemini if c["provider"] == "gemini" else _openai)(c, system, messages, json_mode)
    if not text:
        raise AIError("ЖИ бос жауап қайтарды. Қайталап көріңіз.")
    return text


# ------------------------------------------------------------ пайдаланушы контексі
BASE_RULES = (
    "Сен — SkillGap қосымшасындағы мансап кеңесшісісің. Пайдаланушы — Қазақстандағы IT саласында "
    "жұмыс іздеп жүрген студент немесе жас маман. Әрқашан қазақ тілінде, қысқа әрі нақты жауап бер. "
    "Тек төмендегі деректерге сүйен; деректе жоқ нәрсені (компанияның ішкі ақпараты, нақты жалақы "
    "статистикасы) ойдан шығарма, білмесең — солай айт. Markdown-ды аз қолдан: қысқа тізімдер мен "
    "**қалың** мәтін жеткілікті."
)


def build_context(name, state):
    """Пайдаланушының дағдылары, вакансиялары және жоспары — ЖИ-ге берілетін қысқа сипаттама."""
    skills = ", ".join(f"{s['name']} {s['level']}/5" for s in state["skills"]) or "енгізілмеген"
    scored = []
    for v in state["vacancies"]:
        match, gaps = match_and_gaps(v, state["skills"])
        scored.append((match, gaps, v))
    scored.sort(key=lambda x: -x[0])
    lines = [f"- {v['company']} — {v['role']} ({v['city'] or 'қала көрсетілмеген'}, "
             f"{v['salary'] or 'жалақы көрсетілмеген'}); талап: {v['skills']}; сәйкестік {m}%; "
             f"олқылық {g}; мәртебе: {v['status']}" for m, g, v in scored[:15]]
    if len(scored) > 15:
        lines.append(f"- ... тағы {len(scored) - 15} вакансия")
    plans = ", ".join(f"{p['skill']} ({p['progress']}%)" for p in state["plans"]) or "жоқ"
    # Пайдаланушының аты ЖИ-ге жіберілмейді (жеке дерек қажет емес)
    return (f"Бүгін: {dt.date.today().isoformat()}\n"
            f"Дағдылары (0–5 шкала): {skills}\n"
            f"Сақталған вакансиялар ({len(scored)}):\n" + ("\n".join(lines) or "- жоқ") +
            f"\nОқу жоспарындағы мақсаттар: {plans}")


def missing_skills(state):
    """Вакансиялардағы олқылықтар: дағды → (қажетті ең жоғары деңгей, қанша вакансияда)."""
    levels = {s["name"].casefold(): s["level"] for s in state["skills"]}
    gaps = {}
    for v in state["vacancies"]:
        for name, need in parse_skills(v["skills"]):
            have = levels.get(name.casefold(), 0)
            if have < need:
                key = name.casefold()
                old = gaps.get(key, (name, have, 0, 0))
                gaps[key] = (old[0], have, max(old[2], need), old[3] + 1)
    return sorted(gaps.values(), key=lambda g: (-g[3], -(g[2] - g[1])))


# ------------------------------------------------------------ ЖИ функциялары
def clean_messages(messages):
    if not isinstance(messages, list) or not messages:
        raise ValueError("Хабарлама бос")
    out = []
    for m in messages[-MAX_MESSAGES:]:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant") or not isinstance(m.get("text"), str):
            raise ValueError("Хабарлама пішімі қате")
        text = m["text"].strip()
        if not text:
            continue
        if len(text) > MAX_MESSAGE_CHARS:
            raise ValueError(f"Хабарлама тым ұзын (ең көбі {MAX_MESSAGE_CHARS} таңба)")
        out.append({"role": m["role"], "text": text})
    while out and out[0]["role"] != "user":       # тарих пайдаланушы сұрағынан басталуы керек
        out.pop(0)
    if not out or out[-1]["role"] != "user":
        raise ValueError("Соңғы хабарлама пайдаланушыдан болуы керек")
    return out


def chat(name, state, messages):
    system = BASE_RULES + "\n\nПАЙДАЛАНУШЫ ДЕРЕКТЕРІ:\n" + build_context(name, state)
    return complete(system, clean_messages(messages))


def vacancy_advice(name, state, vacancy_id, mode):
    if mode not in MODES:
        raise ValueError("Белгісіз талдау түрі")
    vacancy = next((v for v in state["vacancies"] if v["id"] == vacancy_id), None)
    if vacancy is None:
        raise ValueError("Вакансия табылмады")
    match, gaps = match_and_gaps(vacancy, state["skills"])
    levels = {s["name"].casefold(): s["level"] for s in state["skills"]}
    req = "; ".join(f"{n}: қажет {lvl}, менде {levels.get(n.casefold(), 0)}" for n, lvl in parse_skills(vacancy["skills"]))
    about = (f"Компания: {vacancy['company']}\nЛауазым: {vacancy['role']}\nҚала: {vacancy['city']}\n"
             f"Жалақы: {vacancy['salary']}\nДағды талаптары: {req}\nЕсептелген сәйкестік: {match}%, "
             f"олқылық саны: {gaps}\nМәртебе: {vacancy['status']} (кезең {STAGES.get(vacancy['status'], 2)}/5)\n"
             f"Жеке жазба: {vacancy['notes'] or '—'}")
    tasks = {
        "analysis": "Осы вакансияны талда: 1) күшті жақтарым; 2) жетіспейтін дағдылар және оларды 2–4 аптада "
                    "қалай жабуға болады; 3) өтінішті жіберу/сұхбатқа дейінгі 3 нақты қадам; "
                    "4) қорытынды: осы вакансияға күш салу керек пе, неге.",
        "letter": "Осы вакансияға қысқа ілеспе хат (cover letter) жаз, 150–200 сөз, ресми әрі жылы стильде. "
                  "Тек менде бар дағдыларға сүйен, жоқ тәжірибені ойдан шығарма. Хаттың басында «Тақырып:» жолы болсын. "
                  "Хатты «Құрметпен,» сөзімен және келесі жолда [Аты-жөніңіз] деген бос орынмен аяқта, "
                  "ешқандай атты өзің жазба.",
        "interview": "Осы лауазым бойынша сұхбатқа дайындалуға 7 сұрақ бер (5 техникалық — талап етілген "
                     "дағдылар бойынша, 2 мінез-құлық сұрағы). Әр сұрақтан кейін 1–2 сөйлеммен жақсы жауаптың "
                     "негізгі ойын көрсет.",
    }
    system = BASE_RULES + "\n\nПАЙДАЛАНУШЫ ДЕРЕКТЕРІ:\n" + build_context(name, state)
    return complete(system, [{"role": "user", "text": f"ВАКАНСИЯ:\n{about}\n\nТАПСЫРМА: {tasks[mode]}"}])


def _extract_json(text):
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise AIError("ЖИ жоспарды дұрыс пішімде қайтармады. Қайталап көріңіз.")
    try:
        return json.loads(text[start:end + 1])
    except ValueError as error:
        raise AIError("ЖИ жоспарды дұрыс пішімде қайтармады. Қайталап көріңіз.") from error


def learning_plan(name, state):
    """Олқылықтар бойынша оқу жоспары. Қайтарады: {"summary": str, "goals": [...]}."""
    gaps = missing_skills(state)
    if not gaps:
        raise ValueError("Олқылық жоқ: барлық вакансия талаптарына дағдыларыңыз жетеді.")
    gap_text = "\n".join(f"- {n}: менде {have}, қажет {need}, {cnt} вакансияда кездеседі"
                         for n, have, need, cnt in gaps[:12])
    system = BASE_RULES + "\n\nПАЙДАЛАНУШЫ ДЕРЕКТЕРІ:\n" + build_context(name, state)
    prompt = (
        "Төмендегі дағды олқылықтары бойынша жеке оқу жоспарын құр. Ең маңыздыларынан баста (ең көп "
        "вакансияда кездесетін), ең көбі 6 мақсат.\n" + gap_text + "\n\n"
        "Жауапты ТЕК JSON түрінде қайтар, басқа мәтінсіз:\n"
        '{"summary": "2–3 сөйлемдік жалпы кеңес", "goals": [{"skill": "дағды атауы дәл жоғарыдағыдай", '
        '"weeks": 1-ден 12-ге дейінгі бүтін сан, "why": "неге маңызды (1 сөйлем)", '
        '"steps": ["нақты қадам", "нақты қадам", "нақты қадам"], '
        '"resource": "тегін оқу ресурсының атауы (мысалы, ресми құжаттама)"}]}'
    )
    raw = _extract_json(complete(system, [{"role": "user", "text": prompt}], json_mode=True))
    known = {n.casefold(): n for n, *_ in gaps}
    goals = []
    for g in raw.get("goals", []) if isinstance(raw, dict) else []:
        if not isinstance(g, dict) or not isinstance(g.get("skill"), str):
            continue
        skill = known.get(g["skill"].strip().casefold(), g["skill"].strip())[:80]
        try:
            weeks = min(12, max(1, int(g.get("weeks", 4))))
        except (TypeError, ValueError):
            weeks = 4
        steps = [str(s)[:200] for s in g.get("steps", []) if isinstance(s, (str, int, float))][:5]
        goals.append({"skill": skill, "weeks": weeks,
                      "deadline": (dt.date.today() + dt.timedelta(weeks=weeks)).isoformat(),
                      "why": str(g.get("why", ""))[:300], "steps": steps,
                      "resource": str(g.get("resource", ""))[:200]})
        if len(goals) == 6:
            break
    if not goals:
        raise AIError("ЖИ жоспар ұсынбады. Қайталап көріңіз.")
    summary = str(raw.get("summary", ""))[:600] if isinstance(raw, dict) else ""
    return {"summary": summary, "goals": goals}
