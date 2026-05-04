"""
Показать всё, что мы знаем про конкретную задачу из Jira.
Запуск: python check_issue.py SHN-1989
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


key = sys.argv[1] if len(sys.argv) > 1 else "SHN-1989"
print(f"→ Загружаю {key}…\n")
data = jira_get(f"/rest/api/3/issue/{key}", params={"fields": "*all"})
f = data["fields"]

print(f"  Summary:  {f.get('summary')}")
print(f"  Status:   {f['status']['name']}")
print(f"  Type:     {f['issuetype']['name']}")
print(f"  Assignee: {(f.get('assignee') or {}).get('displayName')}")
print(f"  Reporter: {(f.get('reporter') or {}).get('displayName')}")
print(f"  Components: {[c['name'] for c in (f.get('components') or [])]}")

print("\n→ Все поля с 'sprint'/'спринт' в значении:\n")
# Найдём имена полей
fields_meta = jira_get("/rest/api/3/field")
name_by_id = {fm["id"]: fm["name"] for fm in fields_meta}

for fid, val in f.items():
    if val is None or val == [] or val == "":
        continue
    name = name_by_id.get(fid, fid)
    if "sprint" in name.lower() or "спринт" in name.lower() or "sprint" in fid.lower():
        print(f"  {fid:<22} ({name})")
        if isinstance(val, list):
            for v in val:
                if isinstance(v, dict):
                    print(f"     id={v.get('id')} name='{v.get('name')}' state={v.get('state')}")
                else:
                    print(f"     {v}")
        else:
            print(f"     {val}")

print("\n→ Поля часов:\n")
for fid in ["customfield_10235", "customfield_11406", "customfield_10234", "timeoriginalestimate"]:
    print(f"  {name_by_id.get(fid, fid):<28} ({fid}) = {f.get(fid)}")

print("\n→ Поле Ответственный (customfield_10105):\n")
r = f.get("customfield_10105")
if isinstance(r, dict):
    print(f"  {r.get('displayName')} ({r.get('accountId')})")
else:
    print(f"  {r}")