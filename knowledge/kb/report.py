"""Present evaluated answers without changing inference or input data."""
from datetime import datetime, timezone
from html import escape
from pathlib import Path
import re


V2_HEADERS = {
    "Q11": ("Группа · такт", "Raw R / B / I2", "Temporal R / B / I2", "Итог", "Объяснение"),
    "Q12": ("Группа · такт", "Время свидетельства R", "Канал · направление", "Узлы R", "Рекомендация"),
    "Q13": ("Группа", "Положительный полуинтервал", "Тактность", "Длительность", "Границы наблюдения"),
    "Q14": ("Группы", "Пересечение", "Рекомендация и граница вывода"),
}
STATE = {"positive": "Positive", "negative": "Negative", "unknown": "Unknown"}
CLASS = {"one_tick": "однотактовое", "multiple_ticks": "многотактовое"}
LIMITS = (
    "Условный предел температуры действует только в учебном профиле. "
    "Оценка относится к отдельному измерению.",
    "Положительное решение V2 означает статистическое свидетельство. "
    "Для аппаратного диагноза и вывода об общей причине требуется дополнительная проверка.",
    "Unknown означает недостаточность данных. Negative означает отрицательное решение детектора.",
)


def display(value):
    if value is None or value == "":
        return "—"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, dict):
        return "; ".join(f"{key} = {display(item)}" for key, item in value.items()) or "—"
    if isinstance(value, (list, tuple)):
        return ", ".join(display(item) for item in value) or "—"
    return str(value)


def time_label(value):
    if not value:
        return "—"
    return datetime.fromisoformat(value).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def interval(start, end):
    return f"[{time_label(start)}, {time_label(end)})"


def question_titles():
    location = Path(__file__).resolve().parents[1] / "questions.md"
    titles = {}
    for line in location.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("| Q"):
            _, code, title, *_ = line.split("|")
            titles[code.strip()] = title.strip().replace("`", "")
    return titles


def title_for(row, titles):
    title = titles[row["question"]]
    if row.get("hostname"):
        title = title.replace("a01n01", row["hostname"])
    if row.get("timestamp"):
        title = title.replace("09:01 UTC", time_label(row["timestamp"]))
    return title


def pg_answer(row):
    question, answer = row["question"], row["answer"]
    if not answer:
        return []
    if question == "Q01":
        return [" → ".join(answer)]
    if question == "Q02":
        return [", ".join(f"{kind.upper()} — {count}" for kind, count in answer.items())]
    if question == "Q03":
        return [f"{item['code']} · {item['unit']}" for item in answer]
    if question == "Q05":
        return [f"{item['kind'].upper()}{item['local_index']} · {item['code']} "
                f"· источник {display(item['source_id'])}" for item in answer]
    if question == "Q06":
        return [f"{display(item['occurred_at'])} · {item['event_type']} · {item['message']}" for item in answer]
    if question == "Q07":
        return [
            *(f"{display(item['performed_at'])} · {item['maintenance_type']} · {display(item['notes'])}"
              for item in answer["maintenance"]),
            *(f"Ресурс: {item['name']} × {item['qty']}" for item in answer["maintenance_resource"]),
            *(f"Документ: {item['title']} · {item['url']}" for item in answer["document_by_node"]),
        ]
    unit = "°C" if answer["unit"] == "degC" else display(answer["unit"])
    values = [f"{answer['kind'].upper()}{answer['local_index']} · {answer['metric']}"]
    if question != "Q08":
        measurement = answer["value"]
        values.append(f"Измерение: {measurement} {unit}" if measurement is not None else "Измерение отсутствует")
    if question in ("Q08", "Q09") and answer["threshold"] is not None:
        values.append(f"Учебный предел: {answer['threshold']} {unit}")
    return [" · ".join(values)]


def v2_cells(question, row):
    answer = row["answer"]
    facts = row["explanation"]["input_facts"]
    if question in ("Q11", "Q12"):
        context = f"{facts['group']} · {time_label(facts['timestamp'])}"
    if question == "Q11":
        def states(values):
            return " / ".join(STATE[values[key]] for key in ("r", "b", "i2"))

        comments = [answer[key] for key in ("assessment", "rb", "ri2", "bi2", "raw_coverage", "temporal_carry")
                    if key in answer]
        return context, states(answer["raw_states"]), states(answer), STATE[answer["vote"]], " ".join(comments)
    if question == "Q12":
        witness = answer["localization"]
        if not witness:
            return context, "—", "—", "—", "Доступной локализации R нет."
        direction = {-1: "вниз", 1: "вверх"}[witness["direction"]]
        return (context, time_label(witness["timestamp"]),
                f"{witness['metric']} · {direction}", display(witness["hosts"]), answer["action"])
    if question == "Q13":
        boundaries = [label for key, label in (
            ("left_censored_by_window", "начало ограничено окном"),
            ("right_censored_by_missing", "окончание ограничено пропуском"),
            ("right_censored_by_window", "окончание ограничено окном"),
        ) if answer[key]]
        return (answer["group"], interval(answer["detected"], answer["positive_end_exclusive"]),
                f"{CLASS[answer['tick_class']]} · тактов {answer['positive_ticks']}",
                f"{answer['duration_seconds']} с", ", ".join(boundaries) or "Цензурирования нет")
    return (" и ".join(answer["groups"]), interval(answer["start"], answer["end_exclusive"]), answer["message"])


def render_text(answers):
    titles = question_titles()
    lines = ["База знаний Summit", ""]
    for row in answers:
        question = row["question"]
        lines.append(f"{question}  {title_for(row, titles)}")
        if question in V2_HEADERS:
            lines.append(f"  Выгрузка: {row['source']} · {row['contract']}")
            lines.append("  " + " | ".join(V2_HEADERS[question]))
            for result in row["results"]:
                lines.append("  " + " | ".join(v2_cells(question, result)))
                trace = " → ".join(step["rule_id"] for step in result["explanation"]["trace"])
                if trace:
                    lines.append(f"    Правила: {trace}")
            if not row["results"]:
                lines.append("  Для вопроса нет результатов в этой выгрузке.")
        else:
            lines.append(f"  {row['message']}")
            lines.extend(f"  {value}" for value in pg_answer(row))
            lines.append(f"  Правило: {row['explanation']['rule_id']}")
        lines.append("")
    lines.extend(("Границы интерпретации", *(f"  {limit}" for limit in LIMITS)))
    return "\n".join(lines)


def table(headers, rows):
    head = "".join(f"<th scope=\"col\">{escape(title)}</th>" for title in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(display(cell))}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<div class="table"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def detail(title, content):
    return f"<details><summary>{escape(title)}</summary>{content}</details>"


def input_tables(values):
    tables = []
    fields = []
    for label, value in values.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            keys = list(dict.fromkeys(key for item in value for key in item))
            tables.append(f"<h4>{escape(label)}</h4>" + table(keys, ([item.get(key) for key in keys] for item in value)))
        else:
            fields.append((label, value))
    return (table(("Поле", "Значение"), fields) if fields else "") + "".join(tables)


def sources(items):
    by_id = {item["id"]: item for item in items}
    if not by_id:
        return ""
    entries = []
    for item in by_id.values():
        source = item["source"]
        url = re.search(r"https?://[^\s<>]+", source)
        reference = escape(source)
        if url:
            link = url.group()
            reference = reference.replace(escape(link), f'<a href="{escape(link)}">источник ↗</a>', 1)
        entries.append(f"<li><code>{escape(item['id'])}</code> {escape(item['statement'])}"
                       f"<small>{reference} · {escape(item['section'])}</small></li>")
    return detail("Источники знаний", "<ul class=\"sources\">" + "".join(entries) + "</ul>")


def conditions(checks):
    return "; ".join(f"{check['fact']} = {display(check['actual'])} "
                     f"(ожидалось {display(check['expected'])})" for check in checks)


def trace_view(explanation):
    entries = []
    for step in explanation["trace"]:
        passes = escape(conditions(step["conditions"]))
        conclusion = escape(display(step["conclusion"]))
        references = escape(", ".join(step["knowledge_ids"]))
        message = f"<p>{escape(step['message'])}</p>" if "message" in step else ""
        entries.append(f"<li><code>{escape(step['rule_id'])}</code> · приоритет {step['priority']}"
                       f"<div>{passes} → <strong>{conclusion}</strong></div>{message}"
                       f"<small>Знания: {references}</small></li>")
    flow = "<ol class=\"trace\">" + "".join(entries) + "</ol>" if entries else "<p>Правила не сработали.</p>"
    references = [item for step in explanation["trace"] for item in step["knowledge"]]
    return flow + sources(references)


def timeline(explanation, overlap):
    spans = [(item["input_facts"]["group"], item["input_facts"]["detected"],
              item["input_facts"]["positive_end_exclusive"]) for item in explanation["events"]]
    spans.append(("Пересечение", overlap["start"], overlap["end_exclusive"]))
    points = [(datetime.fromisoformat(start), datetime.fromisoformat(end)) for _, start, end in spans]
    left = min(start for start, _ in points)
    right = max(end for _, end in points)
    scale = (right - left).total_seconds()
    bars = []
    for (label, start, end), (a, b) in zip(spans, points):
        offset = (a - left).total_seconds() / scale * 100
        width = (b - a).total_seconds() / scale * 100
        bars.append(f'<div class="lane"><strong>{escape(label)}</strong>'
                    f'<div class="track" aria-hidden="true"><span style="left:{offset:.6f}%;width:{width:.6f}%"></span></div>'
                    f'<small>{escape(interval(start, end))}</small></div>')
    return '<figure><figcaption>Положительные полуинтервалы, время UTC</figcaption>' + "".join(bars) + "</figure>"


def v2_section(row):
    question = row["question"]
    results = row["results"]
    summary = table(V2_HEADERS[question], (v2_cells(question, item) for item in results))
    parts = [f"<p class=\"meta\">Выгрузка: {escape(row['source'])} · {escape(row['contract'])} "
             f"· записей: {len(results)}</p>"]
    if not results:
        return "".join(parts) + "<p>Для вопроса нет результатов в этой выгрузке.</p>"
    parts.append(summary)
    for result in results:
        explanation = result["explanation"]
        facts = explanation["input_facts"]
        label = v2_cells(question, result)[0]
        if question == "Q13":
            label += f" · {time_label(facts['detected'])}"
        if question == "Q14":
            label += f" · {time_label(facts['start'])}"
            parts.append(timeline(explanation, result["answer"]))
        evidence = input_tables(facts) + trace_view(explanation)
        for event in explanation.get("events", []):
            group = event["input_facts"]["group"]
            evidence += detail(f"Исходное событие группы {group}",
                               input_tables(event["input_facts"]) + trace_view(event))
        parts.append(detail(f"Исходные данные и цепочка правил · {label}", evidence))
    return "".join(parts)


def pg_section(row):
    explanation = row["explanation"]
    metadata = f"PostgreSQL · {display(row['hostname'])} · {time_label(row['timestamp'])} · {row['profile']}"
    answer = "".join(f"<li>{escape(item)}</li>" for item in pg_answer(row))
    trace = table(("Правило", "Приоритет", "Условия", "Ответ"),
                  [(explanation["rule_id"], explanation["priority"],
                    conditions(explanation["conditions"]), row["message"])])
    data = input_tables({"Узел": explanation["node"], "Факты": explanation["facts"], **explanation["rows"]})
    return (f'<p class="meta">{escape(metadata)}</p><p class="answer">{escape(row["message"])}</p>'
            + (f"<ul>{answer}</ul>" if answer else "")
            + detail("Исходные данные PostgreSQL", data)
            + detail("Сработавшее правило", trace) + sources(explanation["knowledge"]))


CSS = """
:root{color-scheme:light;--ink:#173331;--muted:#365957;--line:#d4e3df;--accent:#087b70;--paper:#f3f8f6}
*{box-sizing:border-box}html{scroll-padding-top:1rem}body{margin:0;background:var(--paper);color:var(--ink);overflow-wrap:anywhere;
font:16px/1.55 system-ui,sans-serif}header,main{max-width:76rem;margin:auto;padding:1.7rem clamp(1rem,4vw,3rem)}
header{padding-top:2.8rem;border-bottom:1px solid var(--line)}h1{font-size:clamp(2rem,5vw,3.3rem);line-height:1.1;margin:.3rem 0 .8rem}
header p,.meta,small{color:var(--muted)}nav{display:flex;flex-wrap:wrap;gap:.45rem}nav a{border:1px solid var(--line);
background:white;text-decoration:none;padding:.35rem .65rem;border-radius:.4rem;font-weight:650}
a{color:#05665e}a:focus-visible,summary:focus-visible{outline:2px solid #05665e;outline-offset:3px}
section{background:white;border:1px solid var(--line);border-radius:.75rem;padding:clamp(1rem,3vw,2rem);margin-bottom:1rem}
h2{line-height:1.25;margin:0 0 .55rem;font-size:clamp(1.23rem,2.5vw,1.6rem)}h2 span{color:var(--accent);margin-right:.4rem}
h4{margin:1rem 0 .2rem}p{margin:.4rem 0 .8rem}.answer{font-weight:650}.meta{font-size:.9rem}
.table{max-width:100%;overflow-x:auto;margin:.65rem 0 1rem}table{width:100%;border-collapse:collapse;font-size:.9rem}
th,td{text-align:left;vertical-align:top;padding:.5rem .65rem;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
th{background:#e6f1ee;color:var(--ink)}tbody tr:nth-child(even){background:#f7faf9}
#Q11>.table td:first-child{min-width:11rem}#Q11>.table td:nth-child(2),#Q11>.table td:nth-child(3){min-width:8rem}
#Q11>.table td:nth-child(4),#Q14>.table td:first-child{white-space:nowrap;font-weight:650}
#Q13>.table td:nth-child(2),#Q14>.table td:nth-child(2){min-width:15rem}
details{border-top:1px solid var(--line);padding:.55rem 0}summary{cursor:pointer;font-weight:650;color:#05665e}
.trace>li,.sources>li{margin:.4rem 0 .75rem}small{display:block;overflow-wrap:anywhere}
code{background:#e6f1ee;border-radius:.2rem;padding:.1rem .22rem;overflow-wrap:anywhere}
figure{margin:1rem 0;background:#f3f8f6;border-radius:.5rem;padding:1rem}figcaption{font-weight:650;margin-bottom:.6rem}
.lane{display:grid;grid-template-columns:7.5rem 1fr;gap:.2rem .8rem;align-items:center;margin-bottom:.65rem}
.lane small{grid-column:2}.track{height:.8rem;background:#d4e3df;border-radius:.4rem;position:relative;overflow:hidden}
.track span{position:absolute;top:0;height:100%;background:#087b70;border-radius:inherit}.lane:last-child .track span{background:#995123}
@media print{body{background:white}nav{display:none}section{break-inside:avoid;padding:.8rem}}
"""


def render_html(answers):
    titles = question_titles()
    nav = []
    sections = []
    for row in answers:
        question = row["question"]
        nav.append(f'<a href="#{escape(question)}">{escape(question)}</a>')
        content = v2_section(row) if question in V2_HEADERS else pg_section(row)
        sections.append(f'<section id="{escape(question)}"><h2><span>{escape(question)}</span> '
                        f'{escape(title_for(row, titles))}</h2>{content}</section>')
    limits = "".join(f"<li>{escape(limit)}</li>" for limit in LIMITS)
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Отчёт базы знаний Summit</title><style>{CSS}</style></head><body>"
        '<header><h1>Отчёт базы знаний Summit</h1><p>Ответы, исходные данные и основания вывода</p>'
        f'<nav aria-label="Вопросы">{"".join(nav)}</nav></header><main>'
        f'{"".join(sections)}<section><h2>Границы интерпретации</h2><ul>{limits}</ul></section>'
        "</main></body></html>"
    )
