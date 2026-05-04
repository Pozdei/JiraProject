"""
Выгрузка всех задач-кандидатов в спринт в плоский Excel.
В отличие от build_sprint.py не делает распределения по бюджету —
просто показывает, что прошло фильтры.

Запуск: python export_candidates.py
"""

import os
import sys
import traceback

sys.stdout.reconfigure(line_buffering=True)

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
except ImportError:
    sys.exit("Не установлен openpyxl. Выполни: pip install openpyxl")

# Переиспользуем логику из build_sprint.py: подключение, парсинг, сбор кандидатов
import build_sprint as bs


def write_candidates_excel(candidates, output_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Кандидаты"

    # Шапка
    headers = ["Приоритет", "В спринт", "Задача", "Наименование", "Консультант",
               "Статус", "Бакет", "Часы",
               "Время аналитика", "Время тестировщика", "Время разработчика",
               "Исходная оценка", "Спринт", "Доска"]
    ws.append(headers)

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="4472C4")
    for col_idx, _ in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    # 1) Считаем приоритет в разрезе каждого аналитика по той же логике,
    #    что в build_sprint.allocate. Formal-only задачи приоритет не получают —
    #    они не идут в спринт, и порядковые номера им не нужны.
    from collections import defaultdict
    by_owner = defaultdict(list)
    for t in candidates:
        by_owner[t["owner_file_name"]].append(t)

    for owner_tasks in by_owner.values():
        # Сортируем для приоритетов только non-formal задачи
        non_formal = [t for t in owner_tasks if not t.get("formal_only")]

        def is_estimated(task):
            if task["bucket"] == "Анализ":
                return bool(task.get("hours_analyst"))
            if task["bucket"] == "Тестирование":
                return bool(task.get("hours_tester"))
            return False

        # Та же сортировка, что в build_sprint.allocate
        non_formal.sort(key=lambda x: (
            0 if x.get("sprint_num") is not None else 1,
            -(x.get("sprint_num") or 0),
            0 if is_estimated(x) else 1,
            bs.STATUS_PRIORITY.get(x["status_name"], 99),
            -x["hours"],
        ))
        for i, t in enumerate(non_formal, start=1):
            t["priority"] = i
        # Formal-only — без приоритета (None)
        for t in owner_tasks:
            if t.get("formal_only"):
                t["priority"] = None

    # 2) Сортировка для отображения файла:
    #    консультант → формальные внизу → приоритет внутри
    file_name_order = {info["file_name"]: i for i, info in enumerate(bs.TEAM.values())}
    candidates.sort(key=lambda t: (
        file_name_order.get(t["owner_file_name"], 99),
        1 if t.get("formal_only") else 0,
        t.get("priority") or 9999,
    ))

    for task in candidates:
        in_sprint = "Формально" if task.get("formal_only") else "Да"
        ws.append([
            task.get("priority") or "",               # Приоритет (пусто для formal_only)
            in_sprint,                                # В спринт
            task["url"],                              # Задача (ссылка)
            task["summary"],                          # Наименование
            task["owner_file_name"],                  # Консультант
            task["status_name"],                      # Статус (как в Jira)
            task["bucket"],                           # Бакет (Анализ/Тестирование)
            task["hours"],                            # Часы (которые попадут в спринт)
            task.get("hours_analyst"),                # Время аналитика (из Jira)
            task.get("hours_tester"),                 # Время тестировщика (из Jira)
            task.get("hours_developer"),              # Время разработчика (из Jira)
            task.get("hours_original"),               # Исходная оценка (timeoriginalestimate, ч)
            task.get("sprint_name") or "",            # Имя спринта
            task["board"],                            # Доска
        ])

    # Ширины колонок
    widths = {1: 11, 2: 12, 3: 50, 4: 70, 5: 18, 6: 22, 7: 14, 8: 8,
              9: 16, 10: 18, 11: 18, 12: 16, 13: 20, 14: 28}
    for col_idx, w in widths.items():
        ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = w

    ws.freeze_panes = "A2"
    wb.save(output_path)


def main():
    print("→ Поиск поля Story Points…")
    bs.SP_FIELD = bs.find_story_points_field()
    print(f"  Story Points field: {bs.SP_FIELD or 'не найдено'}")

    print("\n→ Сбор задач с досок:")
    candidates = bs.collect_candidates()
    print(f"\n  Всего подходящих задач (после дедупа): {len(candidates)}")

    if not candidates:
        sys.exit("Нет задач для выгрузки.")

    # Имя файла — с максимальным номером спринта
    with_sprint = [c for c in candidates if c.get("sprint_num") is not None]
    if with_sprint:
        max_n = max(c["sprint_num"] for c in with_sprint)
        output_path = f"candidates_{max_n}.xlsx"
    else:
        output_path = "candidates.xlsx"

    print(f"\n→ Запись в {output_path}…")
    write_candidates_excel(candidates, output_path)
    print(f"  Готово: {output_path} ({len(candidates)} задач)")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        print("\n[НЕОБРАБОТАННАЯ ОШИБКА]")
        traceback.print_exc()
        sys.exit(1)