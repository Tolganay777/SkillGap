"""Есептер: CSV файл (Excel ашады) және басып шығаруға/PDF-ке арналған HTML есеп."""
import csv
import datetime as dt
import html
import io

from decision import match_and_gaps, rank_vacancies

CSV_HEADERS = ["Компания", "Лауазым", "Қала", "Жалақы", "Дағдылар", "Сәйкестік, %",
               "Олқылық саны", "Мәртебе", "Күні"]


def vacancies_csv(state):
    """UTF-8 BOM қосылған CSV: Excel қазақ әріптерін дұрыс көрсетеді."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(CSV_HEADERS)
    for v in state["vacancies"]:
        match, gaps = match_and_gaps(v, state["skills"])
        writer.writerow([v["company"], v["role"], v["city"], v["salary"], v["skills"], match, gaps,
                         v["status"], v["date"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def summary_text(name, stats):
    lines = [f"SkillGap есебі — {name}", f"Күні: {dt.date.today().strftime('%d.%m.%Y')}", "",
             f"Вакансиялар: {stats['vacancies']}", f"Орташа сәйкестік: {stats['avg_match']}%",
             f"Орташа жалақы: {stats['avg_salary']:,} ₸".replace(",", " "),
             f"Дағдылар: {stats['skills']}, оқу мақсаттары: {stats['plans']}", "", "Мәртебелер:"]
    lines += [f"  • {k}: {n}" for k, n in stats["by_status"].items()]
    return "\n".join(lines)


def html_report(name, state, stats):
    """Браузерде ашылып, «Басып шығару → PDF ретінде сақтау» арқылы PDF-ке айналады."""
    e = html.escape
    rows = "".join(
        f"<tr><td>{e(v['company'])}</td><td>{e(v['role'])}</td><td>{e(v['city'])}</td>"
        f"<td>{e(v['salary'])}</td><td>{match_and_gaps(v, state['skills'])[0]}%</td>"
        f"<td>{e(v['status'])}</td></tr>" for v in state["vacancies"])
    ranking = ""
    if state["vacancies"]:
        res = rank_vacancies(state["vacancies"], state["skills"])
        ranking = "".join(f"<tr><td>{r['place']}</td><td>{e(r['company'])} — {e(r['role'])}</td>"
                          f"<td>{r['closeness']:.3f}</td></tr>" for r in res["rows"][:5])
    status = "".join(f"<li>{e(k)}: <b>{n}</b></li>" for k, n in stats["by_status"].items())
    return f"""<!doctype html><html lang="kk"><head><meta charset="utf-8">
<title>SkillGap есебі — {e(name)}</title>
<style>body{{font-family:Arial,sans-serif;margin:32px;color:#1d2b36}}h1{{color:#1e6c93;margin:0}}
table{{border-collapse:collapse;width:100%;margin:12px 0 24px}}th,td{{border:1px solid #cfdbe4;padding:6px 8px;
font-size:13px;text-align:left}}th{{background:#1e6c93;color:#fff}}.kpi{{display:flex;gap:16px;margin:16px 0}}
.kpi div{{border:1px solid #cfdbe4;border-radius:10px;padding:10px 16px}}.kpi b{{display:block;font-size:22px;
color:#1e6c93}}.no-print{{margin:16px 0}}@media print{{.no-print{{display:none}}}}</style></head><body>
<div class="no-print"><button onclick="print()">Басып шығару / PDF ретінде сақтау</button></div>
<h1>SkillGap — жеке есеп</h1><p>{e(name)} · {dt.date.today().strftime('%d.%m.%Y')}</p>
<div class="kpi"><div>Вакансия<b>{stats['vacancies']}</b></div><div>Орташа сәйкестік<b>{stats['avg_match']}%</b></div>
<div>Дағды<b>{stats['skills']}</b></div><div>Оқу мақсаты<b>{stats['plans']}</b></div></div>
<h2>Мәртебелер</h2><ul>{status}</ul>
<h2>TOPSIS бойынша үздік 5 вакансия</h2><table><tr><th>Орын</th><th>Вакансия</th><th>C</th></tr>{ranking}</table>
<h2>Барлық вакансиялар</h2><table><tr><th>Компания</th><th>Лауазым</th><th>Қала</th><th>Жалақы</th>
<th>Сәйкестік</th><th>Мәртебе</th></tr>{rows}</table></body></html>"""
