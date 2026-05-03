"""
Формирование спринта на 2 недели.

Запуск: python build_sprint.py
Если вывод не виден — запустить с -u: python -u build_sprint.py
"""

import os
import sys
import shutil
import traceback
from base64 import b64encode
from copy import copy

# Принудительно небуферизованный stdout — чтобы print выводился сразу
sys.stdout.reconfigure(line_buffering=True)

print("→ Старт скрипта", flush=True)

try:
    import requests
    from dotenv import load_dotenv
    from openpyxl import load_workbook
except ImportError as e:
    sys.exit(f"Не установлен модуль: {e}\nВыполни: pip install requests python-dotenv openpyxl")

try:
    from sprint_config import (
        TEAM, BOARDS, STATUS_BUCKET,
        HOURS_PER_PERSON, DEFAULT_TASK_HOURS,
        BUCKET_HOURS_FIELD,
        TEMPLATE_FILE, OUTPUT_FILE,
    )
except ImportError as e:
    sys.exit(f"Не найден sprint_config.py рядом со скриптом: {e}")

load_dotenv()

BASE_URL = os.getenv("JIRA_BASE_URL", "").rstrip("/")
EMAIL = os.getenv("JIRA_EMAIL")
TOKEN = os.getenv("JIRA_API_TOKEN")

print(f"  BASE_URL={BASE_URL}")
print(f"  EMAIL={EMAIL}")
print(f"  TOKEN={'есть' if TOKEN else 'НЕТ'}")

if not all([BASE_URL, EMAIL, TOKEN]):
    sys.exit("Не хватает JIRA_BASE_URL/JIRA_EMAIL/JIRA_API_TOKEN в .env")

auth = b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
HEADERS = {"Authorization": f"Basic {auth}", "Accept": "application/json"}

PROXIES = {}
if os.getenv("HTTP_PROXY"):
    PROXIES["http"] = os.getenv("HTTP_PROXY")
if os.getenv("HTTPS_PROXY"):
    PROXIES["https"] = os.getenv("HTTPS_PROXY")
VERIFY = os.getenv("REQUESTS_CA_BUNDLE") or (os.getenv("VERIFY_SSL", "true").lower() != "false")

print(f"  PROXIES={PROXIES or 'не используется'}")

# Глобальное поле Story Points — заполнится в main()
SP_FIELD = None


# -------------------- Jira --------------------

def jira_get(path, params=None):
    url = f"{BASE_URL}{path}"
    try:
        r = requests.get(url, headers=HEADERS, params=params,
                         proxies=PROXIES or None, verify=VERIFY, timeout=60)
    except requests.exceptions.ProxyError as e:
        sys.exit(f"[PROXY ERROR] {e}\nПроверь VPN и HTTP_PROXY/HTTPS_PROXY в .env")
    except requests.exceptions.SSLError as e:
        sys.exit(f"[SSL ERROR] {e}\nЕсли прокси подменяет сертификат — укажи REQUESTS_CA_BUNDLE.")
    except requests.exceptions.ConnectionError as e:
        sys.exit(f"[CONNECTION ERROR] {e}\nVPN включён? {BASE_URL} открывается из браузера?")
    except requests.exceptions.Timeout:
        sys.exit(f"[TIMEOUT] {url} — сервер не ответил за 60с")
    if r.status_code >= 400:
        print(f"[HTTP {r.status_code}] {url}\n{r.text[:400]}")
        r.raise_for_status()
    return r.json()


def find_story_points_field():
    fields = jira_get("/rest/api/3/field")
    for f in fields:
        name = (f.get("name") or "").lower()
        if name in ("story points", "story point estimate"):
            return f["id"]
    return None


def fetch_board_issues(board_id):
    """Все задачи доски постранично."""
    issues = []
    start = 0
    fields_list = ["summary", "status", "assignee", "reporter", "timeoriginalestimate"]
    if SP_FIELD:
        fields_list.append(SP_FIELD)
    # Поля часов по ролям — нужны для приоритетной оценки
    fields_list.extend(BUCKET_HOURS_FIELD.values())
    fields_param = ",".join(fields_list)

    while True:
        data = jira_get(
            f"/rest/agile/1.0/board/{board_id}/issue",
            params={"startAt": start, "maxResults": 100, "fields": fields_param},
        )
        batch = data.get("issues", [])
        issues.extend(batch)
        total = data.get("total", 0)
        print(f"    получено {len(issues)}/{total}")
        if start + len(batch) >= total or not batch:
            break
        start += len(batch)
    return issues


def estimate_hours(fields, bucket):
    """
    Приоритет оценки:
    1) Поле часов по роли (Время аналитика / Время тестировщика) — в зависимости от бакета.
    2) timeoriginalestimate (секунды).
    3) Story Points × 4.
    4) Дефолт DEFAULT_TASK_HOURS.
    """
    role_field = BUCKET_HOURS_FIELD.get(bucket)
    if role_field:
        v = fields.get(role_field)
        if v is not None and v != "":
            try:
                v = float(v)
                if v > 0:
                    return v
            except (TypeError, ValueError):
                pass

    sec = fields.get("timeoriginalestimate")
    if sec:
        return round(sec / 3600, 1)
    if SP_FIELD:
        sp = fields.get(SP_FIELD)
        if sp:
            return float(sp) * 4
    return DEFAULT_TASK_HOURS


# -------------------- Сборка спринта --------------------

def collect_candidates():
    by_key = {}
    for board_name, board_id in BOARDS.items():
        print(f"\n  Доска '{board_name}' (id={board_id}):")
        try:
            issues = fetch_board_issues(board_id)
        except Exception as e:
            print(f"    ошибка: {e}")
            continue

        matched = 0
        for it in issues:
            f = it["fields"]
            status_name = f["status"]["name"]
            bucket = STATUS_BUCKET.get(status_name)
            if not bucket:
                continue

            assignee = f.get("assignee") or {}
            reporter = f.get("reporter") or {}
            related = {assignee.get("accountId"), reporter.get("accountId")}
            related.discard(None)

            our_ids = related & set(TEAM.keys())
            if not our_ids:
                continue

            owner_id = (assignee.get("accountId")
                        if assignee.get("accountId") in our_ids
                        else next(iter(our_ids)))

            key = it["key"]
            if key in by_key:
                continue

            by_key[key] = {
                "key": key,
                "url": f"{BASE_URL}/browse/{key}",
                "summary": f.get("summary") or "",
                "status_name": status_name,
                "bucket": bucket,
                "owner_id": owner_id,
                "owner_file_name": TEAM[owner_id]["file_name"],
                "hours": estimate_hours(f, bucket),
                "board": board_name,
            }
            matched += 1
        print(f"    подошло (наши люди + статус): {matched}")
    return list(by_key.values())


def allocate(candidates):
    """
    Распределение задач до точного значения HOURS_PER_PERSON на каждого.

    Проход 1: набираем целые задачи (приоритет: Тестирование → Анализ, внутри — крупные).
    Проход 2: если есть недобор — добиваем мелкими задачами целиком, пока влезают.
    Проход 3: если всё равно остался недобор — последнюю задачу режем до остатка
              (в файл попадает частичная оценка, в комментарий — пометка).
    """
    bucket_priority = {"Тестирование": 0, "Анализ": 1}
    candidates.sort(key=lambda x: (bucket_priority.get(x["bucket"], 9), -x["hours"]))

    allocated = []
    used = {acc_id: 0.0 for acc_id in TEAM}
    remaining = list(candidates)

    # Проход 1: целые задачи, крупные сначала
    rest = []
    for task in remaining:
        owner = task["owner_id"]
        if used[owner] + task["hours"] <= HOURS_PER_PERSON:
            used[owner] += task["hours"]
            allocated.append(task)
        else:
            rest.append(task)

    # Проход 2: оставшиеся, но теперь сначала маленькие — добираем недогруженных
    rest.sort(key=lambda t: t["hours"])
    rest2 = []
    for task in rest:
        owner = task["owner_id"]
        if used[owner] + task["hours"] <= HOURS_PER_PERSON:
            used[owner] += task["hours"]
            allocated.append(task)
        else:
            rest2.append(task)

    # Проход 3: режем задачу до точного добивания до 80ч
    overflow = []
    used_per_owner = {}  # чтобы не резать дважды у одного и того же человека
    for task in rest2:
        owner = task["owner_id"]
        gap = HOURS_PER_PERSON - used[owner]
        if gap > 0 and owner not in used_per_owner:
            partial = task.copy()
            partial["hours"] = round(gap, 1)
            partial["partial_from"] = task["hours"]  # пометка, что задача переходящая
            used[owner] = HOURS_PER_PERSON
            used_per_owner[owner] = True
            allocated.append(partial)
        else:
            overflow.append(task)

    return allocated, overflow, used


# -------------------- Excel --------------------

def write_excel(allocated):
    if not os.path.exists(TEMPLATE_FILE):
        sys.exit(f"Не найден файл-шаблон '{TEMPLATE_FILE}'. Положи рядом со скриптом.")

    shutil.copy(TEMPLATE_FILE, OUTPUT_FILE)
    wb = load_workbook(OUTPUT_FILE)
    ws = wb["Спринт"]

    # Стили строки-образца (берём строку 2)
    sample_styles = {}
    for col in range(1, 15):
        cell = ws.cell(row=2, column=col)
        sample_styles[col] = {
            "font": copy(cell.font),
            "fill": copy(cell.fill),
            "border": copy(cell.border),
            "alignment": copy(cell.alignment),
            "number_format": cell.number_format,
        }

    # Очистить колонки A..N до последней строки с данными
    last_row = 1
    for r in range(2, ws.max_row + 1):
        if ws.cell(row=r, column=1).value:
            last_row = r
    for r in range(2, last_row + 1):
        for c in range(1, 15):
            ws.cell(row=r, column=c).value = None

    # Сортировка
    file_name_order = {info["file_name"]: i for i, info in enumerate(TEAM.values())}
    bucket_order = {"Анализ": 0, "Тестирование": 1}
    allocated.sort(key=lambda t: (
        file_name_order.get(t["owner_file_name"], 99),
        bucket_order.get(t["bucket"], 9),
        -t["hours"],
    ))

    for i, task in enumerate(allocated):
        row = 2 + i
        ws.cell(row=row, column=1, value=task["url"])
        ws.cell(row=row, column=2, value=task["summary"])
        ws.cell(row=row, column=3, value=task["owner_file_name"])
        ws.cell(row=row, column=4, value=task["bucket"])
        ws.cell(row=row, column=5, value=task["hours"])
        # G (колонка 7): комментарий — пометка для переходящих задач
        if task.get("partial_from"):
            ws.cell(row=row, column=7,
                    value=f"переходящая задача, всего {task['partial_from']}ч, "
                          f"в этом спринте {task['hours']}ч")
        ws.cell(row=row, column=14, value=f"=COUNTIF($A$2:$A{row},A{row})")

        for col in range(1, 15):
            cell = ws.cell(row=row, column=col)
            st = sample_styles[col]
            cell.font = copy(st["font"])
            cell.fill = copy(st["fill"])
            cell.border = copy(st["border"])
            cell.alignment = copy(st["alignment"])
            cell.number_format = st["number_format"]

    wb.save(OUTPUT_FILE)


# -------------------- main --------------------

def main():
    global SP_FIELD

    print("\n→ Поиск поля Story Points…")
    SP_FIELD = find_story_points_field()
    print(f"  Story Points field: {SP_FIELD or 'не найдено'}")

    print("\n→ Сбор задач с досок:")
    candidates = collect_candidates()
    print(f"\n  Всего подходящих задач (после дедупа): {len(candidates)}")

    print("\n→ Распределение по людям (бюджет 80 ч/чел):")
    allocated, overflow, used = allocate(candidates)

    for acc_id, info in TEAM.items():
        print(f"  {info['file_name']:<15} занято {used[acc_id]:>5.1f} ч / {HOURS_PER_PERSON} ч")
    print(f"\n  В спринт попало: {len(allocated)}")
    print(f"  Не влезло:        {len(overflow)}")

    if overflow:
        print("\n  Не вошли:")
        for t in overflow[:20]:
            print(f"    [{t['owner_file_name']:<15}] {t['key']:<10} {t['bucket']:<13} "
                  f"{t['hours']:>4.1f}ч  {t['summary'][:60]}")
        if len(overflow) > 20:
            print(f"    … и ещё {len(overflow) - 20}")

    print(f"\n→ Запись в {OUTPUT_FILE}…")
    write_excel(allocated)
    print(f"  Готово: {OUTPUT_FILE}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        print("\n[НЕОБРАБОТАННАЯ ОШИБКА]")
        traceback.print_exc()
        sys.exit(1)