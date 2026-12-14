"""Гейт Г2: сверка нетлиста с манифестом выводов.

Манифест hardware/skidl/gates/pin_manifest.csv говорит, какая цепь должна
быть на каком выводе детали (источник каждой строки - даташит или замер).
Скрипт проверяет по нетлисту SKiDL:
  - деталь из манифеста есть в схеме;
  - номинал и посадочное место совпадают (если заданы в строке);
  - на выводе именно та цепь;
  - площадка с таким номером есть в посадочном месте (.kicad_mod);
  - PWR_FLAG стоят только на цепях из gates/exceptions.txt (гейт Г1).

Запуск:
    .venv/Scripts/python hardware/skidl/pinout_parity.py [power|signal|amp|all] [--netlist ФАЙЛ]
Выход 0 - всё сошлось, 1 - есть расхождения.
"""

import csv
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from boards import BOARDS  # noqa: E402
from check_carrier import NETLIST, field, parse_sexp  # noqa: E402

HERE = Path(__file__).resolve().parent
GATES = HERE / "gates"
OWN_FP = HERE.parent / "kicad" / "hybrid-radio.pretty"
STD_FP = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/KiCad/10.0/share/kicad/footprints"


def load_netlist(path):
    """-> ({ref: (номинал, посадочное, плата)}, {(ref, вывод): цепь})"""
    root = parse_sexp(Path(path).read_text(encoding="utf-8"))
    block_board = {b: name for name, d in BOARDS.items() for b in d["blocks"]}
    comps, pin_net = {}, {}
    for section in root:
        if not (isinstance(section, list) and section):
            continue
        if section[0] == "components":
            for comp in section[1:]:
                sheet = next((x for x in comp if isinstance(x, list) and x and x[0] == "sheetpath"), None)
                block = (field(sheet, "names") or "").strip("/") if sheet else ""
                comps[field(comp, "ref")] = (field(comp, "value"), field(comp, "footprint"),
                                              block_board.get(block, "?"))
        elif section[0] == "nets":
            for net in section[1:]:
                for n in net:
                    if isinstance(n, list) and n and n[0] == "node":
                        pin_net[(field(n, "ref"), field(n, "pin"))] = field(net, "name")
    return comps, pin_net


def footprint_pads(fp):
    """Номера площадок посадочного места 'библиотека:имя' или None, если файл не найден."""
    if not fp or ":" not in fp:
        return None
    lib, name = fp.split(":", 1)
    path = (OWN_FP if lib == "hybrid-radio" else STD_FP / f"{lib}.pretty") / f"{name}.kicad_mod"
    if not path.exists():
        return None
    return set(re.findall(r'\(pad "([^"]*)"', path.read_text(encoding="utf-8")))


def load_manifest():
    rows = []
    with open(GATES / "pin_manifest.csv", encoding="utf-8", newline="") as f:
        for i, row in enumerate(csv.reader(f, delimiter=";"), 1):
            if not row or row[0].startswith("#") or row[0] == "ref":
                continue
            row = (row + [""] * 7)[:7]
            rows.append((i, *[x.strip() for x in row]))
    return rows


def allowed_flags():
    out = set()
    for line in (GATES / "exceptions.txt").read_text(encoding="utf-8").splitlines():
        parts = line.split(";")
        if len(parts) >= 2 and parts[0].strip() == "PWR_FLAG":
            out.add(parts[1].strip())
    return out


def check(netlist, board="all"):
    comps, pin_net = load_netlist(netlist)
    errors, checked = [], 0
    for line, ref, pin, pname, net, value, fp, _src in load_manifest():
        if ref not in comps:
            errors.append(f"манифест:{line}: {ref} нет в схеме")
            continue
        got_value, got_fp, got_board = comps[ref]
        if board != "all" and got_board != board:
            continue
        checked += 1
        label = f"{ref}.{pin}" + (f" ({pname})" if pname else "")
        if value and value != got_value:
            errors.append(f"манифест:{line}: {ref} номинал {got_value!r}, ждали {value!r}")
        if fp and fp != got_fp:
            errors.append(f"манифест:{line}: {ref} посадочное {got_fp!r}, ждали {fp!r}")
        got_net = pin_net.get((ref, pin))
        want_net = None if net == "-" else net  # "-" = вывод не подключен
        if got_net != want_net:
            errors.append(f"манифест:{line}: {label} на цепи {got_net}, ждали {net}")
        pads = footprint_pads(got_fp)
        if pads is None:
            errors.append(f"манифест:{line}: {ref} не найдено посадочное место {got_fp!r}")
        elif pin not in pads:
            errors.append(f"манифест:{line}: {label} - площадки {pin} нет в {got_fp}")
    allowed = allowed_flags()
    flagged = {net for (ref, _p), net in pin_net.items() if ref.startswith("#FLG")}
    for net in sorted(flagged - allowed):
        errors.append(f"PWR_FLAG на цепи {net} не разрешён в gates/exceptions.txt")
    return checked, errors


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in argv if not a.startswith("--")]
    board = args[0] if args else "all"
    netlist = argv[argv.index("--netlist") + 1] if "--netlist" in argv else NETLIST
    if board != "all" and board not in BOARDS:
        print(f"неизвестная плата {board!r}; есть: {', '.join(BOARDS)}, all")
        return 2
    checked, errors = check(netlist, board)
    print(f"плата: {board}; проверено строк манифеста: {checked}")
    if checked == 0:
        errors.append("ни одной строки манифеста для этой платы - проверять нечего")
    if errors:
        print("РАСХОЖДЕНИЯ:")
        for e in errors:
            print("  -", e)
        return 1
    print("всё сошлось")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
