"""
Поиск поля Sprint и просмотр его значений в реальных задачах.
Запуск: python find_sprint_field.py
"""

import os, sys, re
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


def jira_get(path, params=None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params,
                     proxies=PROXIES or None, verify=VERIFY, timeout=60)
    r.raise_for_status()
    return r.json()


# 1. Найти кастомное поле Sprint
print("→ Поиск поля Sprint:\n")
fields = jira_get("/rest/api/3/field")
sprint_field_id = None
for f in fields:
    name = (f.get("name") or "").lower()
    if name == "sprint" or "спринт" in name:
        print(f"  {f['id']:<25} | {f['name']} | custom={f.get('custom')}")
        if not sprint_field_id and "sprint" in name:
            sprint_field_id = f["id"]

if not sprint_field_id:
    sys.exit("Поле Sprint не найдено")

print(f"\n  Используем: {sprint_field_id}")

# 2. Посмотреть значения поля у 10 задач с непустым Sprint
print("\n→ Примеры значений поля Sprint (10 задач):\n")
data = jira_get("/rest/api/3/search/jql", params={
    "jql": f'project = SHN AND sprint is not EMPTY',
    "fields": f"summary,status,{sprint_field_id}",
    "maxResults": 10,
})
sprint_names = []
for it in data.get("issues", []):
    f = it["fields"]
    sprints = f.get(sprint_field_id) or []
    print(f"  --- {it['key']}: {f.get('summary','')[:50]} ---")
    for s in sprints:
        if isinstance(s, dict):
            print(f"     id={s.get('id')}  state={s.get('state'):<10}  name='{s.get('name')}'")
            sprint_names.append(s.get("name", ""))
        else:
            # старый формат — строка
            print(f"     {s}")
            sprint_names.append(str(s))

# 3. Уникальные шаблоны имён — посмотреть, как извлекать номер
print("\n→ Уникальные имена спринтов в этой выборке:")
for n in sorted(set(sprint_names)):
    # пробуем извлечь номер
    m = re.search(r"(\d+)", n)
    print(f"  '{n}' -> номер {m.group(1) if m else '?'}")