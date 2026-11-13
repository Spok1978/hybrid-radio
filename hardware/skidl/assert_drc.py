"""Гейт Г1: отчёт DRC KiCad должен быть пуст сверх поимённого списка.

Отчёт делает kicad-cli 10 (ключи отчёта: violations, unconnected_items,
schematic_parity, ignored_checks):

    kicad-cli pcb drc --schematic-parity --severity-all --refill-zones \
        --format json -o drc.json hardware/kicad/<плата>/<плата>.kicad_pcb
    .venv/Scripts/python hardware/skidl/assert_drc.py <плата> drc.json

Список принятых замечаний - hardware/skidl/gates/drc_allowed_<плата>.json:
    {"ignored_checks": 5,
     "allowed": [{"type": "silk_edge_clearance", "contains": "J2",
                  "reason": "фланец USB-A выходит за край платы, принято заказчиком"}]}
Замечание принято, если совпал type и строка contains есть в описании
самого замечания или любого из его объектов. Файла нет - не принято ничего.
Число отключённых проверок (ignored_checks) обязано совпасть с записанным.
Выход 0 - чисто, 1 - есть непринятые замечания.
"""

import json
import sys
from pathlib import Path

GATES = Path(__file__).resolve().parent / "gates"
SECTIONS = ("violations", "unconnected_items", "schematic_parity")


def text_of(item):
    return " | ".join([item.get("description", "")] + [o.get("description", "") for o in item.get("items", [])])


def check(report, allow):
    rules = allow.get("allowed", [])
    used = [0] * len(rules)
    errors = []
    for section in SECTIONS:
        for item in report.get(section, []):
            text = text_of(item)
            for i, rule in enumerate(rules):
                if rule.get("type") == item.get("type") and rule.get("contains", "") in text:
                    used[i] += 1
                    break
            else:
                errors.append(f"{section}: {item.get('type')}: {text}")
    want = allow.get("ignored_checks", 0)
    got = report.get("ignored_checks", 0)
    got = len(got) if isinstance(got, list) else got
    if got != want:
        errors.append(f"ignored_checks: в отчёте {got}, в списке разрешено {want}")
    for rule, n in zip(rules, used):
        if n == 0:
            errors.append(f"правило списка не сработало ни разу, убрать: {rule}")
    return errors, sum(used)


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) != 2:
        print(__doc__)
        return 2
    board, report_path = argv
    report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    allow_path = GATES / f"drc_allowed_{board}.json"
    allow = json.loads(allow_path.read_text(encoding="utf-8")) if allow_path.exists() else {}
    errors, accepted = check(report, allow)
    counts = ", ".join(f"{s} {len(report.get(s, []))}" for s in SECTIONS)
    print(f"плата: {board}; {counts}; принято по списку: {accepted}"
          f"{'' if allow_path.exists() else '; списка принятых нет'}")
    for rule in allow.get("allowed", []):
        print(f"  принято: {rule.get('type')} / {rule.get('contains')} - {rule.get('reason')}")
    if errors:
        print("НЕ ПРИНЯТО:")
        for e in errors:
            print("  -", e)
        return 1
    print("чисто")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
