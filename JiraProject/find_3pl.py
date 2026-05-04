"""
Поиск всего, что связано с 3PL:
- Доски с '3pl' в имени (по всем доступным проектам)
- Компоненты с '3pl' в имени в проекте SHN
- Если есть отдельный проект — покажем его ключ

Запуск: python find_3pl.py
"""

import os, sys
from base64 import b64encode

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


# 1. Все доски с '3pl' в имени
print("→ Доски с '3pl' в имени (по всем проектам):\n")
all_boards = jira_get("/rest/agile/1.0/board", params={"maxResults": 100}).get("values", [])
for b in all_boards:
    if "3pl" in b["name"].lower():
        loc = b.get("location", {})
        print(f"  [{b['type']:<6}] id={b['id']:<6} name='{b['name']}' "
              f"project={loc.get('projectKey','?')} ({loc.get('projectName','')})")

# 2. Все проекты с '3pl' в имени или ключе
print("\n→ Проекты с '3pl' в имени или ключе:\n")
projects = jira_get("/rest/api/3/project/search", params={"maxResults": 50}).get("values", [])
for p in projects:
    name = p.get("name", "")
    key = p.get("key", "")
    if "3pl" in name.lower() or "3pl" in key.lower():
        print(f"  key={key:<10} name='{name}' id={p.get('id')}")

# 3. Компоненты с '3pl' в проекте SHN
print("\n→ Компоненты с '3pl' в проекте SHN:\n")
components = jira_get("/rest/api/3/project/SHN/components")
found = False
for c in components:
    if "3pl" in c.get("name", "").lower():
        print(f"  id={c['id']:<8} name='{c['name']}'")
        found = True
if not found:
    print("  (нет таких компонентов в SHN)")

# 4. Бонус: примеры задач с компонентом 3PL — посмотреть статусы/исполнителей
print("\n→ Примеры задач c компонентом 3PL (первые 5):\n")
try:
    data = jira_get("/rest/api/3/search/jql", params={
        "jql": 'component = "3PL" OR component = "3pl"',
        "fields": "summary,status,project,assignee,components",
        "maxResults": 5,
    })
    for it in data.get("issues", []):
        f = it["fields"]
        comps = ", ".join(c["name"] for c in (f.get("components") or []))
        a = (f.get("assignee") or {}).get("displayName", "—")
        print(f"  {it['key']:<10} [{f['status']['name']:<15}] proj={f['project']['key']:<6} "
              f"assignee={a:<25} comps=[{comps}]")
except Exception as e:
    print(f"  не удалось: {e}")