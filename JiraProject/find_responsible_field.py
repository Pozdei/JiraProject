"""
Найти правильное поле 'Ответственный' и посмотреть примеры задач
в статусах разработки (Готов к разработке / К разработке / Код-ревью).

Запуск: python find_responsible_field.py
"""

import os, sys
from base64 import b64encode
from collections import Counter

sys.stdout.reconfigure(line_buffering=True)
import requests
from dotenv import load_dotenv

load_dotenv()
BASE_URL = os.getenv("JIRA_BASE_URL", "").rstrip("/")
EMAIL = os.getenv("JIRA_EMAIL")
TOKEN = os.getenv("JIRA_API_TOKEN")
auth = b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
HEADERS = {"Authorization": f"Basic {auth}", "Accept": "application/json"}
PROXIES = {}
if os.getenv("HTTP_PROXY"): PROXIES["http"] = os.getenv("HTTP_PROXY")
if os.getenv("HTTPS_PROXY"): PROXIES["https"] = os.getenv("HTTPS_PROXY")
VERIFY = os.getenv("REQUESTS_CA_BUNDLE") or (os.getenv("VERIFY_SSL", "true").lower() != "false")

# Все 6 кандидатов из прошлой разведки
RESPONSIBLE_FIELDS = [
    "customfield_10105",
    "customfield_12407",  # "Ответственное подразделение" — отдельно
    "customfield_11604",  # BusinessOwner
    "customfield_10198",
    "customfield_11373",
    "customfield_10142",
]

# accountId наших аналитиков
TEAM = {
    "712020:4eef6bdf-ac1f-4ef0-821d-836758c09514": "Aida Badamova",
    "712020:abca6d44-4a90-4a35-951b-fa9bf2811287": "Aleksey Strazdin",
    "712020:ab0ca3ac-138c-4f14-b983-6211fc0bb850": "Aleksey Batrakov",
    "712020:02f9154d-d25a-4a6b-9226-4d092c3970c7": "Ruslan Amanov",
}


def jira_get(path, params=None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params,
                     proxies=PROXIES or None, verify=VERIFY, timeout=60)
    r.raise_for_status()
    return r.json()


# 1. Возьмём 50 задач в статусах разработки и посмотрим, какие из 6 полей заполнены
print("→ Задачи в статусах разработки/код-ревью:\n")
jql = ('project = SHN AND status in ("Готов к разработке", "К разработке", '
       '"В разработке", "Код-ревью")')
fields_param = ",".join([
    "summary", "status", "assignee", "issuetype",
    *RESPONSIBLE_FIELDS,
])
data = jira_get("/rest/api/3/search/jql", params={
    "jql": jql, "fields": fields_param, "maxResults": 50,
})
issues = data.get("issues", [])
print(f"  Найдено: {len(issues)}\n")

# Статистика: для каждого поля — сколько задач его имеют + сколько с нашими аналитиками
print("→ Статистика заполненности кандидатов 'Ответственный':\n")
filled = Counter()
filled_with_team = Counter()
for it in issues:
    f = it["fields"]
    for fid in RESPONSIBLE_FIELDS:
        v = f.get(fid)
        if v is None or v == [] or v == "":
            continue
        filled[fid] += 1
        # Для user-полей значение — dict с accountId
        if isinstance(v, dict) and v.get("accountId") in TEAM:
            filled_with_team[fid] += 1
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, dict) and item.get("accountId") in TEAM:
                    filled_with_team[fid] += 1
                    break

print(f"  {'Поле':<22} {'заполнено':>10} {'из них наш аналитик':>22}")
for fid in RESPONSIBLE_FIELDS:
    print(f"  {fid:<22} {filled[fid]:>10} {filled_with_team[fid]:>22}")

# 2. Примеры задач, где есть наш аналитик в каком-то из полей
print("\n→ Примеры задач (статус, исполнитель, ответственные с нашими аналитиками):\n")
shown = 0
for it in issues:
    if shown >= 15:
        break
    f = it["fields"]
    # ищем поля с нашим аналитиком
    matches = []
    for fid in RESPONSIBLE_FIELDS:
        v = f.get(fid)
        if isinstance(v, dict) and v.get("accountId") in TEAM:
            matches.append(f"{fid}={TEAM[v['accountId']]}")
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, dict) and item.get("accountId") in TEAM:
                    matches.append(f"{fid}={TEAM[item['accountId']]}")
    if not matches:
        continue
    a = (f.get("assignee") or {}).get("displayName", "—")
    print(f"  {it['key']:<10} [{f['status']['name']:<22}] type={f['issuetype']['name']:<8} "
          f"assignee={a:<25}")
    for m in matches:
        print(f"     {m}")
    shown += 1

if shown == 0:
    print("  Не нашлось ни одной задачи с нашими аналитиками в полях 'Ответственный'.")
    print("  Возможно, 'Ответственный' для этих задач — поле другого вида,")
    print("  либо задачи распределяются иначе. Покажи в чате 1-2 примера задач,")
    print("  где аналитик чётко указан, и я разберусь.")