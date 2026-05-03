"""
Jira bootstrap: проверка подключения и сбор базовой информации.

Установка:
    pip install requests python-dotenv

Создай файл .env рядом со скриптом:
    JIRA_BASE_URL=https://yourcompany.atlassian.net
    JIRA_EMAIL=service-account@yourcompany.com
    JIRA_API_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxx
    JIRA_PROJECT_KEY=ABC

    # Прокси (если требуется корпоративный VPN/прокси).
    # Поддерживается формат http://user:pass@host:port или http://host:port
    HTTP_PROXY=http://proxy.corp.local:8080
    HTTPS_PROXY=http://proxy.corp.local:8080
    # Если корпоративный прокси использует самоподписанный сертификат —
    # положи CA-bundle и укажи путь, либо поставь VERIFY_SSL=false (НЕ рекомендуется).
    REQUESTS_CA_BUNDLE=/path/to/corp-ca.pem
    VERIFY_SSL=true

Запуск:
    python jira_bootstrap.py
"""

import os
import sys
import urllib3
from base64 import b64encode

import requests
from dotenv import load_dotenv

load_dotenv()

BASE_URL = os.getenv("JIRA_BASE_URL", "").rstrip("/")
EMAIL = os.getenv("JIRA_EMAIL")
TOKEN = os.getenv("JIRA_API_TOKEN")
PROJECT_KEY = os.getenv("JIRA_PROJECT_KEY")

if not all([BASE_URL, EMAIL, TOKEN, PROJECT_KEY]):
    sys.exit("Не хватает переменных в .env (BASE_URL, EMAIL, TOKEN, PROJECT_KEY)")

# Basic auth для Jira Cloud: email:api_token в base64
auth_str = b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
HEADERS = {
    "Authorization": f"Basic {auth_str}",
    "Accept": "application/json",
    "Content-Type": "application/json",
}

# --- Прокси / VPN ---
# requests сам подхватывает HTTP_PROXY / HTTPS_PROXY из окружения, но явно передаём
# для прозрачности и чтобы можно было увидеть в логе, что прокси реально применился.
PROXIES = {}
if os.getenv("HTTP_PROXY"):
    PROXIES["http"] = os.getenv("HTTP_PROXY")
if os.getenv("HTTPS_PROXY"):
    PROXIES["https"] = os.getenv("HTTPS_PROXY")

# SSL verify: путь к CA-bundle, либо True/False
_verify_env = os.getenv("VERIFY_SSL", "true").lower()
if os.getenv("REQUESTS_CA_BUNDLE"):
    VERIFY = os.getenv("REQUESTS_CA_BUNDLE")
elif _verify_env in ("false", "0", "no"):
    VERIFY = False
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    print("⚠  SSL verification DISABLED — используй только для отладки.")
else:
    VERIFY = True

if PROXIES:
    print(f"→ Прокси: {PROXIES}")


def get(path, params=None):
    """GET к Jira с обработкой ошибок."""
    url = f"{BASE_URL}{path}"
    try:
        r = requests.get(
            url,
            headers=HEADERS,
            params=params,
            proxies=PROXIES or None,
            verify=VERIFY,
            timeout=30,
        )
    except requests.exceptions.ProxyError as e:
        sys.exit(f"[PROXY ERROR] Не удалось подключиться через прокси: {e}\n"
                 f"Проверь VPN и значения HTTP_PROXY / HTTPS_PROXY в .env")
    except requests.exceptions.SSLError as e:
        sys.exit(f"[SSL ERROR] {e}\n"
                 f"Если корпоративный прокси подменяет сертификат — укажи REQUESTS_CA_BUNDLE.")
    except requests.exceptions.ConnectionError as e:
        sys.exit(f"[CONNECTION ERROR] {e}\n"
                 f"VPN включён? Из браузера {BASE_URL} открывается?")
    if r.status_code >= 400:
        print(f"[ERROR {r.status_code}] {url}\n{r.text[:500]}")
        r.raise_for_status()
    return r.json()


def check_auth():
    """1. Кто я в Jira."""
    me = get("/rest/api/3/myself")
    print(f"✓ Авторизация OK: {me.get('displayName')} <{me.get('emailAddress')}>")
    return me


def list_boards():
    """2. Доски проекта."""
    data = get("/rest/agile/1.0/board", params={"projectKeyOrId": PROJECT_KEY})
    boards = data.get("values", [])
    print(f"\n✓ Доски проекта {PROJECT_KEY}: найдено {len(boards)}")
    for b in boards:
        print(f"  - id={b['id']:>6}  type={b['type']:<6}  name={b['name']}")
    return boards


def list_sprints(board_id):
    """3. Спринты на доске (активные + будущие)."""
    data = get(
        f"/rest/agile/1.0/board/{board_id}/sprint",
        params={"state": "active,future"},
    )
    sprints = data.get("values", [])
    print(f"\n✓ Активные/будущие спринты на доске {board_id}: {len(sprints)}")
    for s in sprints:
        print(f"  - id={s['id']:>6}  state={s['state']:<6}  name={s['name']}")
    return sprints


def peek_backlog(board_id, limit=5):
    """4. Первые N задач из бэклога — проверим, что данные читаются."""
    data = get(
        f"/rest/agile/1.0/board/{board_id}/backlog",
        params={"maxResults": limit, "fields": "summary,status,priority,assignee"},
    )
    issues = data.get("issues", [])
    print(f"\n✓ Первые {len(issues)} задач из бэклога доски {board_id}:")
    for i in issues:
        f = i["fields"]
        assignee = f["assignee"]["displayName"] if f.get("assignee") else "—"
        print(f"  - {i['key']:<10}  [{f['status']['name']:<12}]  {f['summary'][:60]}  ({assignee})")
    return issues


if __name__ == "__main__":
    check_auth()
    boards = list_boards()
    if not boards:
        sys.exit("Доски не найдены — проверь PROJECT_KEY и права пользователя.")

    # Берём первую scrum-доску для проверки
    scrum = next((b for b in boards if b["type"] == "scrum"), boards[0])
    list_sprints(scrum["id"])
    peek_backlog(scrum["id"])

    print("\n— Готово. Подключение работает. —")