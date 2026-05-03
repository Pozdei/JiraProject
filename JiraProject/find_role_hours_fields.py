"""
Поиск ID кастомных полей с часами по ролям.
Запуск: python find_role_hours_fields.py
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


print("→ Поиск полей с 'аналитик' / 'тестировщик' / 'разработчик' в имени:\n")
fields = jira_get("/rest/api/3/field")
for f in fields:
    name = (f.get("name") or "").lower()
    if any(k in name for k in ["аналитик", "тестировщик", "разработчик", "analyst", "tester", "developer"]):
        print(f"  {f['id']:<25} | {f['name']}")

# Доп. проверка: возьмём 1 задачу из проекта SHN, которая в статусе Анализ или Тестирование,
# и покажем у неё ВСЕ непустые кастомные поля с числовыми значениями — найдём
# поля по факту заполнения.
print("\n→ Проверка на реальной задаче (где есть оценки):\n")
data = jira_get("/rest/api/3/search/jql", params={
    "jql": 'project = SHN AND status in ("Анализ", "Тестирование") AND assignee is not EMPTY',
    "fields": "*all",
    "maxResults": 5,
})
for it in data.get("issues", []):
    f = it["fields"]
    print(f"  --- {it['key']}: {f.get('summary','')[:60]} ---")
    for fid, val in f.items():
        if not fid.startswith("customfield_"):
            continue
        if val is None or val == [] or val == "":
            continue
        # Интересны числовые
        if isinstance(val, (int, float)):
            # Найдём имя поля
            name = next((x["name"] for x in fields if x["id"] == fid), "?")
            print(f"     {fid:<22} = {val:<10} | {name}")