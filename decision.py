"""Шешім қабылдау әдісі: TOPSIS бойынша вакансияларды салыстыру.

Әр вакансия — балама. Критерийлер:
  1. Дағды сәйкестігі, %        — көп болғаны жақсы (benefit)
  2. Жалақы, ₸                   — көп болғаны жақсы (benefit)
  3. Дағды олқылықтарының саны   — аз болғаны жақсы (cost)
  4. Өтініш кезеңі (1–5)         — алға жылжыған сайын жақсы (benefit)

Қадамдар: салмақтарды қалыптау → векторлық нормалау → салмақтау →
идеал (A⁺) және антиидеал (A⁻) нүктелер → D⁺, D⁻ қашықтықтары →
жақындық коэффициенті C = D⁻ / (D⁺ + D⁻). C үлкен болса, балама жақсы.
"""
import math
import re

CRITERIA = [
    ("match", "Дағды сәйкестігі, %", True),
    ("salary", "Жалақы, ₸", True),
    ("gaps", "Дағды олқылықтары", False),
    ("stage", "Өтініш кезеңі", True),
]
DEFAULT_WEIGHTS = {"match": 0.4, "salary": 0.3, "gaps": 0.2, "stage": 0.1}
STAGES = {"Бас тарту": 1, "Жіберілді": 2, "Тест тапсырмасы": 3, "Сұхбат": 4, "Ұсыныс (Offer)": 5}


def parse_skills(text):
    result = []
    for part in str(text or "").split(","):
        part = part.strip()
        if not part:
            continue
        name, _, level = part.partition(":")
        try:
            lvl = int(float(level))
        except ValueError:
            lvl = 3
        result.append((name.strip(), min(5, max(1, lvl))))
    return result


def parse_salary(text):
    """'450 000 ₸' → 450000. Сан болмаса 0."""
    digits = re.sub(r"[^\d]", "", str(text or ""))
    return int(digits) if digits else 0


def match_and_gaps(vacancy, skills):
    """Пайдаланушы дағдылары бойынша сәйкестік % және жетіспейтін дағдылар саны."""
    levels = {s["name"].casefold(): s["level"] for s in skills}
    req = parse_skills(vacancy["skills"])
    if not req:
        return 0, 0
    ratio = sum(min(levels.get(n.casefold(), 0) / lvl, 1) for n, lvl in req) / len(req)
    gaps = sum(1 for n, lvl in req if levels.get(n.casefold(), 0) < lvl)
    return round(100 * ratio), gaps


def build_matrix(vacancies, skills):
    rows = []
    for v in vacancies:
        match, gaps = match_and_gaps(v, skills)
        rows.append([match, parse_salary(v["salary"]), gaps, STAGES.get(v["status"], 2)])
    return rows


def topsis(matrix, weights, benefit):
    """Таза TOPSIS. Қайтарады: closeness, d_plus, d_minus, ranking (индекстер)."""
    if not matrix:
        raise ValueError("Салыстыру үшін кемінде бір вакансия керек")
    m, n = len(matrix), len(matrix[0])
    if len(weights) != n or len(benefit) != n:
        raise ValueError("Критерийлер саны сәйкес емес")
    if any(w < 0 for w in weights) or sum(weights) <= 0:
        raise ValueError("Салмақтар теріс емес және қосындысы нөлден үлкен болуы керек")
    total = sum(weights)
    w = [x / total for x in weights]
    norms = [math.sqrt(sum(matrix[i][j] ** 2 for i in range(m))) or 1.0 for j in range(n)]
    v = [[w[j] * matrix[i][j] / norms[j] for j in range(n)] for i in range(m)]
    best = [max(col) if benefit[j] else min(col) for j, col in enumerate(zip(*v))]
    worst = [min(col) if benefit[j] else max(col) for j, col in enumerate(zip(*v))]
    d_plus = [math.sqrt(sum((v[i][j] - best[j]) ** 2 for j in range(n))) for i in range(m)]
    d_minus = [math.sqrt(sum((v[i][j] - worst[j]) ** 2 for j in range(n))) for i in range(m)]
    closeness = [dm / (dp + dm) if dp + dm else 0.0 for dp, dm in zip(d_plus, d_minus)]
    ranking = sorted(range(m), key=lambda i: -closeness[i])
    return {"weights": w, "closeness": closeness, "d_plus": d_plus, "d_minus": d_minus,
            "ranking": ranking}


def rank_vacancies(vacancies, skills, weights=None):
    """Вакансиялар рейтингі: әр жолда критерий мәндері мен C коэффициенті."""
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    keys = [k for k, _, _ in CRITERIA]
    for k in keys:
        if not isinstance(weights[k], (int, float)) or isinstance(weights[k], bool):
            raise ValueError("Салмақ сан болуы керек")
    matrix = build_matrix(vacancies, skills)
    res = topsis(matrix, [float(weights[k]) for k in keys], [b for _, _, b in CRITERIA])
    rows = []
    for place, i in enumerate(res["ranking"], start=1):
        v = vacancies[i]
        rows.append({
            "place": place, "id": v["id"], "company": v["company"], "role": v["role"],
            "values": dict(zip(keys, matrix[i])),
            "closeness": round(res["closeness"][i], 4),
            "d_plus": round(res["d_plus"][i], 4), "d_minus": round(res["d_minus"][i], 4),
        })
    return {"criteria": [{"key": k, "title": t, "benefit": b} for k, t, b in CRITERIA],
            "weights": dict(zip(keys, (round(x, 4) for x in res["weights"]))), "rows": rows}
