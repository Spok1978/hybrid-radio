"""Гейт Г1: отчёт DRC KiCad должен быть пуст сверх поимённого списка.

Отчёт делает kicad-cli 10 (ключи отчёта: violations, unconnected_items,
schematic_parity, ignored_checks):

    kicad-cli pcb drc --schematic-parity --severity-all --refill-zones \
        --format json -o drc.json hardware/kicad/<плата>/<плата>.kicad_pcb
    .venv/Scripts/python hardware/skidl/assert_drc.py <плата> drc.json

Третьим аргументом можно назвать файл платы, по умолчанию -
hardware/kicad/<плата>/<плата>.kicad_pcb рядом со скриптом.

Отчёт принимается к разбору, только если он настоящий и про эту плату
(аудит 2027-01-02, F02): есть все разделы, источник - <плата>.kicad_pcb,
проверены ошибки и предупреждения, отчёт не старше файла платы.

Список принятых замечаний - hardware/skidl/gates/drc_allowed_<плата>.json:
    {"ignored_checks": ["missing_courtyard", ...],
     "allowed": [{"type": "silk_edge_clearance", "contains": "J2",
                  "reason": "фланец USB-A выходит за край платы, принято заказчиком"}]}
Замечание принято, если совпал type и строка contains есть в описании
самого замечания или любого из его объектов целым именем («J10» не
подходит к «J100»). Правило принимает одно замечание; если их больше -
поле "count". Исключение, которое не понадобилось, печатается, но не
мешает: его убирают из списка. Несоединённые цепи (unconnected_items) списком не принимаются.
Файла списка нет - красный результат: плата не заведена.
Набор отключённых проверок (ignored_checks) обязан совпасть по именам.
Ключ --schematic-parity по отчёту не виден (раздел есть и без него), его
ставит run_board.py.
Выход 0 - чисто, 1 - есть непринятые замечания, 2 - неверный вызов.
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATES = HERE / "gates"
SECTIONS = ("violations", "unconnected_items", "schematic_parity")
NO_WAIVER = {"unconnected_items"}


def text_of(item):
    return " | ".join([item.get("description", "")] + [o.get("description", "") for o in item.get("items", [])])


def matches(rule, item):
    """rule: type, contains (целое имя в тексте замечания) и, если есть, layer -
    слой из описания KiCad «(layer B.Cu; ...)»: исключение для одного слоя на
    другой не действует (проверка 2027-01-02, п. 4)."""
    want = rule.get("contains", "")
    layer = rule.get("layer")
    if layer and not re.search(rf"\blayer {re.escape(layer)}\b", item.get("description", "")):
        return False
    return (rule.get("type") == item.get("type") and want
            and re.search(rf"(?<!\w){re.escape(want)}(?!\w)", text_of(item)) is not None)


def check_report(report, board, pcb):
    """Отчёт целый, про эту плату и не старше её файла."""
    if not isinstance(report, dict):
        return ["это не отчёт DRC: в файле не объект JSON"]
    errors = [f"это не полный отчёт DRC: нет раздела {s}"
              for s in (*SECTIONS, "ignored_checks") if not isinstance(report.get(s), list)]
    source = Path(str(report.get("source", "")).replace("\\", "/")).name
    if source != f"{board}.kicad_pcb":
        errors.append(f"отчёт другой платы: источник {source or 'не указан'}, ждали {board}.kicad_pcb")
    missing = {"error", "warning"} - set(report.get("included_severities") or [])
    if missing:
        errors.append(f"отчёт сделан без --severity-all: нет {', '.join(sorted(missing))}")
    if not pcb.is_file():
        errors.append(f"нет файла платы {pcb}")
        return errors
    try:
        made = datetime.fromisoformat(str(report.get("date"))).replace(tzinfo=None)
    except ValueError:
        errors.append("в отчёте нет даты")
    else:
        # Дата отчёта - до секунды, время файла точнее
        changed = datetime.fromtimestamp(pcb.stat().st_mtime).replace(microsecond=0)
        if made < changed:
            errors.append(f"отчёт устарел: сделан {made}, плата изменена {changed}")
    return errors


def check(report, allow):
    rules = allow.get("allowed", [])
    used = [0] * len(rules)
    errors = []
    for section in SECTIONS:
        for item in report.get(section) or []:
            i = next((i for i, rule in enumerate(rules) if matches(rule, item)), None)
            if i is None or section in NO_WAIVER:
                errors.append(f"{section}: {item.get('type')}: {text_of(item)}")
            else:
                used[i] += 1
    want = allow.get("ignored_checks")
    got = {c.get("key") for c in report.get("ignored_checks") or []}
    if not isinstance(want, list):
        errors.append("список принятых: ignored_checks должен быть перечнем имён проверок")
    elif got != set(want):
        errors.append(f"отключённые проверки не те: лишние {sorted(got - set(want))}, "
                      f"не хватает {sorted(set(want) - got)}")
    for rule, n in zip(rules, used):
        limit = rule.get("count", 1)
        if n == 0:
            # Не ошибка: плата стала лучше списка. Раньше это было красным, и ни один
            # вариант расстановки без старого замечания пройти не мог (signal, J10-2,
            # 2027-01-02). Описка в правиле поймается сама: замечание останется непринятым.
            print(f"исключение больше не нужно, убрать из списка: {rule.get('type')} / {rule.get('contains')}")
        elif n > limit:
            errors.append(f"правило списка сработало {n} раз при разрешённых {limit}: {rule}")
    return errors, sum(used)


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    board, report_path = argv[:2]
    pcb = Path(argv[2]) if len(argv) == 3 else HERE.parent / "kicad" / board / f"{board}.kicad_pcb"
    try:
        report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"НЕ ПРИНЯТО: отчёт не читается: {e}")
        return 1
    errors = check_report(report, board, pcb)
    accepted = 0
    allow = {}
    allow_path = GATES / f"drc_allowed_{board}.json"
    if not allow_path.exists():
        errors.append(f"нет списка принятых {allow_path.name}: плата не заведена, образец - drc_allowed_power.json")
    elif isinstance(report, dict):
        allow = json.loads(allow_path.read_text(encoding="utf-8"))
        more, accepted = check(report, allow)
        errors += more
    if isinstance(report, dict):
        counts = ", ".join(f"{s} {len(report.get(s) or [])}" for s in SECTIONS)
        print(f"плата: {board}; {counts}; принято по списку: {accepted}")
    for rule in allow.get("allowed", []):
        print(f"  разрешено списком: {rule.get('type')} / {rule.get('contains')} - {rule.get('reason')}")
    if errors:
        print("НЕ ПРИНЯТО:")
        for e in errors:
            print("  -", e)
        return 1
    print("чисто")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
