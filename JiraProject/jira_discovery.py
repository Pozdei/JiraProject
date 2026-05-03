"""
Разведка перед сборкой основного скрипта:
1) Перечислить все кастомные поля Jira — найти "Ответственный" (если есть).
2) Для нужных досок показать их статусы — чтобы построить маппинг
   "статус из Jira" -> "Анализ"/"Тестирование".
3) Найти accountId для нужных людей по имени.

Запуск: python jira_discovery.py
Вывод сохраняется в discovery_output.txt — пришли его мне.
"""

import os
import sys
from base64 import b64encode

import requests
from dotenv import load_dotenv

load_dotenv()

BASE_URL = os.getenv("JIRA_BASE_URL", "").rstrip("/")
EMAIL = os.getenv("JIRA_EMAIL")
TOKEN = os.getenv("JIRA_API_TOKEN")
PROJECT_KEY = os.getenv("JIRA_PROJECT_KEY")

auth = b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
HEADERS = {"Authorization": f"Basic {auth}", "Accept": "application/json"}

PROXIES = {}
if os.getenv("HTTP_PROXY"):
    PROXIES["http"] = os.getenv("HTTP_PROXY")
if os.getenv("HTTPS_PROXY"):
    PROXIES["https"] = os.getenv("HTTPS_PROXY")
VERIFY = os.getenv("REQUESTS_CA_BUNDLE") or (os.getenv("VERIFY_SSL", "true").lower() != "false")

INTERESTING_BOARDS = ["Serial", "Purchase Order Management", "Retail Wms", "Space"]

# Имена для поиска — те, что ты прислал
PEOPLE = ["Badamova Aida", "Aleksey Strazdin", "Aleksey Batrakov", "Amanov Ruslan"]


def get(path, params=None):
    r = requests.get(f"{BASE_URL}{path}", headers=HEADERS, params=params,
                     proxies=PROXIES or None, verify=VERIFY, timeout=30)
    r.raise_for_status()
    return r.json()


def section(title, fh):
    line = "=" * 70
    fh.write(f"\n{line}\n{title}\n{line}\n")
    print(f"\n{title}")


def main():
    with open("discovery_output.txt", "w", encoding="utf-8") as fh:

        # 1. Кастомные поля — ищем "Ответственный"/"Responsible"
        section("1. ПОИСК КАСТОМНОГО ПОЛЯ 'Ответственный'", fh)
        fields = get("/rest/api/3/field")
        candidates = []
        for f in fields:
            name = (f.get("name") or "").lower()
            if any(k in name for k in ["ответствен", "responsib", "owner"]):
                candidates.append(f)
        if candidates:
            for f in candidates:
                line = f"  {f['id']:<25} | {f['name']} | custom={f.get('custom')}"
                print(line); fh.write(line + "\n")
        else:
            msg = "  Не найдено поля с 'ответственный/responsible/owner'. Возможно, используется только assignee/reporter."
            print(msg); fh.write(msg + "\n")

        # 2. Доски и их статусы
        section("2. НУЖНЫЕ ДОСКИ И ИХ СТАТУСЫ", fh)
        all_boards = get("/rest/agile/1.0/board",
                         params={"projectKeyOrId": PROJECT_KEY, "maxResults": 50}).get("values", [])
        target_boards = [b for b in all_boards if b["name"] in INTERESTING_BOARDS]
        for b in target_boards:
            header = f"\n--- Board: {b['name']} (id={b['id']}, type={b['type']}) ---"
            print(header); fh.write(header + "\n")
            try:
                cfg = get(f"/rest/agile/1.0/board/{b['id']}/configuration")
                cols = cfg.get("columnConfig", {}).get("columns", [])
                for col in cols:
                    statuses = ", ".join(s.get("self", "").rsplit("/", 1)[-1] for s in col.get("statuses", []))
                    line = f"  Колонка: {col['name']:<25} -> status_ids: [{statuses}]"
                    print(line); fh.write(line + "\n")
            except Exception as e:
                line = f"  [не удалось получить конфиг доски: {e}]"
                print(line); fh.write(line + "\n")

        # Дополнительно — резолвим status_id -> имя статуса (на уровне проекта)
        section("3. ВСЕ СТАТУСЫ ПРОЕКТА (id -> name)", fh)
        statuses = get(f"/rest/api/3/project/{PROJECT_KEY}/statuses")
        seen = {}
        for issue_type in statuses:
            for s in issue_type.get("statuses", []):
                seen[s["id"]] = (s["name"], s.get("statusCategory", {}).get("key"))
        for sid, (sname, cat) in sorted(seen.items()):
            line = f"  {sid:<6} | {sname:<30} | category={cat}"
            print(line); fh.write(line + "\n")

        # 4. Поиск accountId для людей
        section("4. ПОИСК accountId ДЛЯ КОМАНДЫ", fh)
        for person in PEOPLE:
            try:
                users = get("/rest/api/3/user/search", params={"query": person})
                if not users:
                    line = f"  '{person}' -> НЕ НАЙДЕН"
                else:
                    for u in users:
                        line = (f"  '{person}' -> displayName='{u.get('displayName')}' "
                                f"email='{u.get('emailAddress')}' accountId={u.get('accountId')}")
                        print(line); fh.write(line + "\n")
                        break
                    if not users:
                        print(line); fh.write(line + "\n")
            except Exception as e:
                line = f"  '{person}' -> ошибка: {e}"
                print(line); fh.write(line + "\n")

        print("\n→ Полный вывод сохранён в discovery_output.txt")


if __name__ == "__main__":
    main()