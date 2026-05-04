"""
Формирование спринта на 2 недели.

Запуск: python build_sprint.py
Если вывод не виден — запустить с -u: python -u build_sprint.py
"""

import os
import sys
import re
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
        TEAM, BOARDS, STATUS_BUCKET, STATUS_PRIORITY,
        HOURS_PER_PERSON, DEFAULT_TASK_HOURS,
        BUCKET_HOURS_FIELD, ROLE_HOURS_FIELDS,
        SPRINT_FIELD, RESPONSIBLE_FIELD, STRICT_ASSIGNEE_BUCKETS,
        EXTRA_COMPONENTS,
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
    fields_list = ["summary", "status", "assignee", "reporter", "timeoriginalestimate", "issuetype"]
    if SP_FIELD:
        fields_list.append(SP_FIELD)
    # Все поля часов по ролям (для оценки + для отображения в выгрузке)
    fields_list.extend(ROLE_HOURS_FIELDS.values())
    # Поле Sprint — нужно для приоритизации
    fields_list.append(SPRINT_FIELD)
    # Поле Ответственный — приоритетный владелец задачи
    fields_list.append(RESPONSIBLE_FIELD)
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


def extract_max_sprint_number(sprints_value):
    """
    Из значения поля Sprint достать максимальный номер.
    Формат: список dict вида [{'id':14912,'name':'SHN Sprint 26','state':'active',...}].
    Возвращает (max_number, max_sprint_name) или (None, None) если поле пустое.
    """
    if not sprints_value:
        return None, None
    best_num = None
    best_name = None
    for s in sprints_value:
        name = s.get("name") if isinstance(s, dict) else str(s)
        m = re.search(r"(\d+)", name or "")
        if not m:
            continue
        num = int(m.group(1))
        if best_num is None or num > best_num:
            best_num = num
            best_name = name
    return best_num, best_name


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

def fetch_component_issues(component_name):
    """Все задачи проекта SHN с указанным компонентом — через JQL."""
    issues = []
    start = 0
    fields_list = ["summary", "status", "assignee", "reporter", "timeoriginalestimate", "issuetype"]
    if SP_FIELD:
        fields_list.append(SP_FIELD)
    fields_list.extend(ROLE_HOURS_FIELDS.values())
    fields_list.append(SPRINT_FIELD)
    fields_list.append(RESPONSIBLE_FIELD)
    fields_param = ",".join(fields_list)

    # Имя компонента может содержать пробелы — оборачиваем в кавычки
    jql = f'project = SHN AND component = "{component_name}"'
    while True:
        data = jira_get("/rest/api/3/search/jql", params={
            "jql": jql,
            "fields": fields_param,
            "maxResults": 100,
            "nextPageToken": getattr(fetch_component_issues, "_token", None),
        })
        # /search/jql использует токен пагинации, не startAt
        batch = data.get("issues", [])
        issues.extend(batch)
        next_token = data.get("nextPageToken")
        is_last = data.get("isLast", True)
        print(f"    получено {len(issues)}")
        if is_last or not next_token:
            break
        # для следующей итерации
        fetch_component_issues._token = next_token
    # сброс токена, чтобы не утёк между вызовами
    if hasattr(fetch_component_issues, "_token"):
        del fetch_component_issues._token
    return issues


def process_issue(it, source_label, by_key, counters):
    """
    Обработать одну задачу: проверить статус, фильтры по людям, добавить в by_key.
    counters — словарь счётчиков {'matched', 'skipped_strict', 'skipped_epic'}.
    source_label — что писать в поле "board" (имя доски или 'component:3PL').
    """
    f = it["fields"]

    # Эпики не идут в спринт — это контейнеры, не работа
    issuetype = (f.get("issuetype") or {}).get("name", "")
    if issuetype.lower() in ("эпик", "epic"):
        counters["skipped_epic"] += 1
        return

    status_name = f["status"]["name"]
    bucket = STATUS_BUCKET.get(status_name)
    if not bucket:
        return

    assignee = f.get("assignee") or {}
    reporter = f.get("reporter") or {}
    responsible = f.get(RESPONSIBLE_FIELD) or {}

    assignee_id = assignee.get("accountId")
    reporter_id = reporter.get("accountId")
    responsible_id = responsible.get("accountId") if isinstance(responsible, dict) else None

    # STRICT-режим (если бакет в STRICT_ASSIGNEE_BUCKETS) — только assignee
    if bucket in STRICT_ASSIGNEE_BUCKETS:
        if assignee_id not in TEAM:
            counters["skipped_strict"] += 1
            return
        owner_id = assignee_id
    else:
        # Приоритет владельца: assignee → Ответственный → reporter
        if assignee_id in TEAM:
            owner_id = assignee_id
        elif responsible_id in TEAM:
            owner_id = responsible_id
        elif reporter_id in TEAM:
            owner_id = reporter_id
        else:
            return  # никто из наших не связан с задачей

    key = it["key"]
    if key in by_key:
        return  # дедуп: задача уже взята с другого источника

    sprint_num, sprint_name = extract_max_sprint_number(f.get(SPRINT_FIELD))

    # Сохраняем все «сырые» оценки из Jira — для отображения в выгрузке.
    # timeoriginalestimate приходит в секундах, переводим в часы.
    orig_sec = f.get("timeoriginalestimate")
    orig_hours = round(orig_sec / 3600, 1) if orig_sec else None

    # Сырые часы по ролям (нужны для решения по formal_only)
    h_analyst   = f.get(ROLE_HOURS_FIELDS["analyst"])
    h_tester    = f.get(ROLE_HOURS_FIELDS["tester"])
    h_developer = f.get(ROLE_HOURS_FIELDS["developer"])

    # Формальное участие: задача не назначена на нашего аналитика
    # и у неё не заполнены ни Время аналитика, ни Время тестировщика —
    # значит реальной работы аналитика по ней не предвидится.
    # Такие задачи показываются в выгрузке кандидатов, но НЕ берутся в спринт.
    formal_only = (
        assignee_id not in TEAM
        and not h_analyst
        and not h_tester
    )

    by_key[key] = {
        "key": key,
        "url": f"{BASE_URL}/browse/{key}",
        "summary": f.get("summary") or "",
        "status_name": status_name,
        "bucket": bucket,
        "owner_id": owner_id,
        "owner_file_name": TEAM[owner_id]["file_name"],
        "hours": estimate_hours(f, bucket),
        "board": source_label,
        "sprint_num": sprint_num,
        "sprint_name": sprint_name,
        "formal_only": formal_only,
        # Сырые оценки из Jira
        "hours_analyst":   h_analyst,
        "hours_tester":    h_tester,
        "hours_developer": h_developer,
        "hours_original":  orig_hours,
    }
    counters["matched"] += 1


def collect_candidates():
    by_key = {}

    # 1) Задачи с досок
    for board_name, board_id in BOARDS.items():
        print(f"\n  Доска '{board_name}' (id={board_id}):")
        try:
            issues = fetch_board_issues(board_id)
        except Exception as e:
            print(f"    ошибка: {e}")
            continue
        counters = {"matched": 0, "skipped_strict": 0, "skipped_epic": 0}
        for it in issues:
            process_issue(it, board_name, by_key, counters)
        msg = f"    подошло: {counters['matched']}"
        if counters["skipped_strict"]:
            msg += f"; отброшено в тесте (assignee — не наш): {counters['skipped_strict']}"
        if counters["skipped_epic"]:
            msg += f"; эпиков пропущено: {counters['skipped_epic']}"
        print(msg)

    # 2) Задачи по компонентам — через JQL
    for component_name in EXTRA_COMPONENTS:
        print(f"\n  Компонент '{component_name}':")
        try:
            issues = fetch_component_issues(component_name)
        except Exception as e:
            print(f"    ошибка: {e}")
            continue
        counters = {"matched": 0, "skipped_strict": 0, "skipped_epic": 0}
        for it in issues:
            process_issue(it, f"component:{component_name}", by_key, counters)
        msg = f"    подошло: {counters['matched']} (часть могла быть уже взята с досок)"
        if counters["skipped_strict"]:
            msg += f"; отброшено в тесте: {counters['skipped_strict']}"
        if counters["skipped_epic"]:
            msg += f"; эпиков пропущено: {counters['skipped_epic']}"
        print(msg)

    return list(by_key.values())


def allocate(candidates):
    """
    Распределение задач до точного значения HOURS_PER_PERSON на каждого.

    Приоритет:
      1) Задачи со спринтом — сначала; среди них с большим номером — раньше.
      2) Приоритет по статусу — STATUS_PRIORITY из конфига
         (по умолчанию: Тестирование > Анализ > Создано).
      3) Внутри — крупные задачи раньше.

    Проход 1: набираем целые задачи в этом порядке.
    Проход 2: если есть недобор — добиваем мелкими задачами целиком.
    Проход 3: если всё равно недобор — последнюю задачу режем до остатка
              (в файл попадает частичная оценка, в комментарий — пометка).

    Из выборки исключаются formal_only задачи — те, где аналитик указан
    только формально (не assignee и без часов аналитика/тестировщика).
    """
    # Фильтр formal_only: эти задачи остаются в кандидатах, но в спринт не идут
    candidates = [c for c in candidates if not c.get("formal_only")]

    # Признак "оценено по роли" — для бакета Анализ смотрим Время аналитика,
    # для Тестирование — Время тестировщика. Если соответствующее поле заполнено,
    # задача "оценённая"; иначе оценка ушла в фолбэк (timeoriginalestimate/SP/дефолт)
    # — это считаем неоценённой, и такие задачи уходят ниже в очереди.
    def is_estimated(task):
        if task["bucket"] == "Анализ":
            return bool(task.get("hours_analyst"))
        if task["bucket"] == "Тестирование":
            return bool(task.get("hours_tester"))
        return False

    # Сортировка:
    # 1) есть ли спринт у задачи
    # 2) номер спринта по убыванию
    # 3) оценено по роли (оцененные раньше)
    # 4) приоритет статуса (Тестирование > разработка > Анализ > Создано)
    # 5) часы по убыванию (крупные раньше)
    candidates.sort(key=lambda x: (
        0 if x.get("sprint_num") is not None else 1,
        -(x.get("sprint_num") or 0),
        0 if is_estimated(x) else 1,
        STATUS_PRIORITY.get(x["status_name"], 99),
        -x["hours"],
    ))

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

def write_excel(allocated, output_path):
    if not os.path.exists(TEMPLATE_FILE):
        sys.exit(f"Не найден файл-шаблон '{TEMPLATE_FILE}'. Положи рядом со скриптом.")

    shutil.copy(TEMPLATE_FILE, output_path)
    wb = load_workbook(output_path)
    ws = wb["Спринт"]

    # Стили строки-образца (берём строку 2)
    sample_styles = {}
    for col in range(1, 16):  # A..O
        cell = ws.cell(row=2, column=col)
        sample_styles[col] = {
            "font": copy(cell.font),
            "fill": copy(cell.fill),
            "border": copy(cell.border),
            "alignment": copy(cell.alignment),
            "number_format": cell.number_format,
        }

    # Шапка для нового столбца O — Статус Jira (если ещё не добавлен)
    if ws.cell(row=1, column=15).value != "Статус Jira":
        ws.cell(row=1, column=15, value="Статус Jira")
        # Применим стиль шапки из соседней ячейки
        header_cell = ws.cell(row=1, column=14)  # N1 — рядом
        new_header = ws.cell(row=1, column=15)
        new_header.font = copy(header_cell.font)
        new_header.fill = copy(header_cell.fill)
        new_header.border = copy(header_cell.border)
        new_header.alignment = copy(header_cell.alignment)

    # Очистить колонки A..O до последней строки с данными
    last_row = 1
    for r in range(2, ws.max_row + 1):
        if ws.cell(row=r, column=1).value:
            last_row = r
    for r in range(2, last_row + 1):
        for c in range(1, 16):
            ws.cell(row=r, column=c).value = None

    # Сортировка: по людям (порядок TEAM) → приоритет статуса → крупные раньше
    file_name_order = {info["file_name"]: i for i, info in enumerate(TEAM.values())}
    allocated.sort(key=lambda t: (
        file_name_order.get(t["owner_file_name"], 99),
        STATUS_PRIORITY.get(t["status_name"], 99),
        -t["hours"],
    ))

    for i, task in enumerate(allocated):
        row = 2 + i
        ws.cell(row=row, column=1, value=task["url"])
        ws.cell(row=row, column=2, value=task["summary"])
        ws.cell(row=row, column=3, value=task["owner_file_name"])
        ws.cell(row=row, column=4, value=task["bucket"])
        ws.cell(row=row, column=5, value=task["hours"])
        # G (колонка 7): комментарий — спринт из Jira + пометка о частичной задаче
        notes = []
        if task.get("sprint_name"):
            notes.append(f"из {task['sprint_name']}")
        if task.get("partial_from"):
            notes.append(f"переходящая, всего {task['partial_from']}ч, "
                         f"в этом спринте {task['hours']}ч")
        if notes:
            ws.cell(row=row, column=7, value="; ".join(notes))
        ws.cell(row=row, column=14, value=f"=COUNTIF($A$2:$A{row},A{row})")
        # O (колонка 15): реальный статус Jira (для бакета "Тестирование"
        # это может быть Код-ревью / В разработке / Готов к разработке и т.п.)
        ws.cell(row=row, column=15, value=task["status_name"])

        for col in range(1, 16):
            cell = ws.cell(row=row, column=col)
            st = sample_styles[col]
            cell.font = copy(st["font"])
            cell.fill = copy(st["fill"])
            cell.border = copy(st["border"])
            cell.alignment = copy(st["alignment"])
            cell.number_format = st["number_format"]

    wb.save(output_path)


# -------------------- main --------------------

def main():
    global SP_FIELD

    print("\n→ Поиск поля Story Points…")
    SP_FIELD = find_story_points_field()
    print(f"  Story Points field: {SP_FIELD or 'не найдено'}")

    print("\n→ Сбор задач с досок:")
    candidates = collect_candidates()
    print(f"\n  Всего подходящих задач (после дедупа): {len(candidates)}")

    # Сводка по спринтам
    with_sprint = [c for c in candidates if c.get("sprint_num") is not None]
    without_sprint = len(candidates) - len(with_sprint)
    if with_sprint:
        max_n = max(c["sprint_num"] for c in with_sprint)
        print(f"  Из них со спринтом: {len(with_sprint)} (макс. номер: {max_n}); без спринта: {without_sprint}")
    else:
        print(f"  Со спринтом: 0; без спринта: {without_sprint}")

    formal_count = sum(1 for c in candidates if c.get("formal_only"))
    if formal_count:
        print(f"  Формальных (не assignee, без часов аналитика/тестировщика — "
              f"останутся в кандидатах, но не пойдут в спринт): {formal_count}")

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

    # Имя выходного файла: sprint_<max_num>.xlsx если есть задачи со спринтом,
    # иначе используем дефолтное имя из конфига.
    if with_sprint:
        max_n = max(c["sprint_num"] for c in with_sprint)
        output_path = f"sprint_{max_n}.xlsx"
    else:
        output_path = OUTPUT_FILE

    print(f"\n→ Запись в {output_path}…")
    write_excel(allocated, output_path)
    print(f"  Готово: {output_path}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        print("\n[НЕОБРАБОТАННАЯ ОШИБКА]")
        traceback.print_exc()
        sys.exit(1)