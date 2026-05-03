"""
Найти всё, что связано с WFM:
- Доски с 'wfm' в названии (по всем проектам, не только SHN)
- Компоненты в проекте SHN
- Какие компоненты у задач Бадамовой
"""

import os
import sys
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

BADAMOVA = "712020:4eef6bdf-ac1f-4ef0-821d-836758c09514"


def jira_get(path, params=None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params,
                     proxies=PROXIES or None, verify=VERIFY, timeout=60)
    r.raise_for_status()
    return r.json()


# 1. Все доски с 'wfm' в названии — постранично, по всем проектам
print("→ Поиск досок с 'wfm' в имени:")
start = 0
found_wfm = []
while True:
    d = jira_get("/rest/agile/1.0/board", params={"startAt": start, "maxResults": 50})
    for b in d.get("values", []):
        if "wfm" in b["name"].lower():
            found_wfm.append(b)
    if d.get("isLast", True) or not d.get("values"):
        break
    start += len(d["values"])

if found_wfm:
    for b in found_wfm:
        loc = b.get("location", {})
        print(f"  [{b['type']:<6}] id={b['id']:<6} '{b['name']}' "
              f"(project={loc.get('projectKey') or loc.get('projectName') or '?'})")
else:
    print("  Доски с 'wfm' в имени не найдено")

# 2. Компоненты проекта SHN
print("\n→ Компоненты проекта SHN:")
comps = jira_get("/rest/api/3/project/SHN/components")
wfm_comps = [c for c in comps if "wfm" in c["name"].lower()]
print(f"  Всего компонентов: {len(comps)}")
print(f"  С 'wfm' в имени:")
for c in wfm_comps:
    print(f"    id={c['id']}  '{c['name']}'")

# 3. Какие компоненты у задач Бадамовой
print("\n→ Компоненты задач Бадамовой (active):")
jql = (f'(assignee = "{BADAMOVA}" OR reporter = "{BADAMOVA}") '
       f'AND statusCategory != Done AND project = SHN')
data = jira_get("/rest/api/3/search/jql",
                params={"jql": jql, "fields": "components,status", "maxResults": 200})
issues = data.get("issues", [])
print(f"  Задач: {len(issues)}")
comp_counter = Counter()
no_comp = 0
for it in issues:
    comps_list = it["fields"].get("components") or []
    if not comps_list:
        no_comp += 1
    for c in comps_list:
        comp_counter[c["name"]] += 1
print(f"  Без компонента: {no_comp}")
print("  Распределение по компонентам:")
for k, v in comp_counter.most_common():
    print(f"    {v:>3}  {k}")

# 4. Первые задачи Бадамовой со статусом из нашего интересующего списка
print("\n→ Задачи Бадамовой в наших целевых статусах (Анализ/Тестирование):")
jql2 = (f'(assignee = "{BADAMOVA}" OR reporter = "{BADAMOVA}") '
        f'AND project = SHN '
        f'AND status in ("Создана", "Новый", "Анализ", "В работе", '
        f'"К тестированию", "Тестирование")')
d2 = jira_get("/rest/api/3/search/jql",
              params={"jql": jql2, "fields": "summary,status,components", "maxResults": 50})
print(f"  Найдено: {d2.get('total')} задач (показываю первые 20):")
for it in d2.get("issues", [])[:20]:
    f = it["fields"]
    comps_str = ",".join(c["name"] for c in (f.get("components") or [])) or "—"
    print(f"    {it['key']:<10} [{f['status']['name']:<15}] comps=[{comps_str}]  {f['summary'][:55]}")
