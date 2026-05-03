"""
Поиск всех задач Бадамовой и определение их досок.
Запуск: python find_badamova.py
"""

import os
import sys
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

BADAMOVA = "712020:4eef6bdf-ac1f-4ef0-821d-836758c09514"


def jira_get(path, params=None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params,
                     proxies=PROXIES or None, verify=VERIFY, timeout=60)
    r.raise_for_status()
    return r.json()


# 1. Сколько у неё всего задач в активных статусах
print("→ Активные задачи Бадамовой (assignee OR reporter):")
jql = (f'(assignee = "{BADAMOVA}" OR reporter = "{BADAMOVA}") '
       f'AND statusCategory != Done')
data = jira_get("/rest/api/3/search/jql",
                params={"jql": jql, "fields": "summary,status,project", "maxResults": 200})
issues = data.get("issues", [])
print(f"  Всего: {len(issues)}\n")

# 2. По проектам и статусам
from collections import Counter
by_project = Counter()
by_status = Counter()
for it in issues:
    f = it["fields"]
    by_project[f["project"]["key"]] += 1
    by_status[f["status"]["name"]] += 1

print("  По проектам:")
for k, v in by_project.most_common():
    print(f"    {k:<10} {v}")
print("\n  По статусам:")
for k, v in by_status.most_common():
    print(f"    {k:<25} {v}")

# 3. Первые 15 задач — посмотреть, что это за зверь
print("\n  Примеры задач (первые 15):")
for it in issues[:15]:
    f = it["fields"]
    print(f"    {it['key']:<10} [{f['status']['name']:<20}] {f['summary'][:70]}")

# 4. Узнать, в какие доски попадают её задачи
print("\n→ На каких досках в проекте SHN присутствуют её задачи:")
boards = jira_get("/rest/agile/1.0/board",
                  params={"projectKeyOrId": "SHN", "maxResults": 50}).get("values", [])
for b in boards:
    try:
        # JQL-фильтр самой доски + наш фильтр по человеку
        d = jira_get(f"/rest/agile/1.0/board/{b['id']}/issue",
                     params={"jql": f'assignee = "{BADAMOVA}" OR reporter = "{BADAMOVA}"',
                             "fields": "summary", "maxResults": 5})
        cnt = d.get("total", 0)
        if cnt > 0:
            print(f"    [{b['type']:<6}] id={b['id']:<6} '{b['name']}' — {cnt} задач")
    except Exception as e:
        print(f"    [{b['type']:<6}] id={b['id']:<6} '{b['name']}' — ошибка: {e}")