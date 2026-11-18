"""Линии шелкографии не тоньше минимума фабрики.

У стандартных посадочных мест KiCad и у своих (make_footprints.py) контуры
на шелкографии 0,12 мм, а JLCPCB печатает линии от 0,15 мм
(https://jlcpcb.com/capabilities/pcb-capabilities, прочитано 2026-11-19).
Скрипт поднимает до минимума толщину графики посадочных мест на F.SilkS и
B.SilkS. Детали не двигает, медь не трогает; повторный запуск ничего не меняет.

Только для плат, которые заказываются на фабрике (сигнальная). Плату питания
травят дома (ЛУТ), для неё не нужен.

Запуск питоном KiCad, после расстановки (place_parts.py):
    "%LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe" hardware/skidl/silk_min_width.py signal [--min 0.15] [--check]
--check - только посчитать, файл не сохранять. Выход 1, если остались линии тоньше минимума.
"""

import sys
from collections import Counter
from pathlib import Path

import pcbnew

KICAD = Path(__file__).resolve().parents[1] / "kicad"


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    board = argv[0] if argv and not argv[0].startswith("--") else "signal"
    minimum = float(argv[argv.index("--min") + 1]) if "--min" in argv else 0.15
    check_only = "--check" in argv
    path = KICAD / board / f"{board}.kicad_pcb"
    b = pcbnew.LoadBoard(str(path))
    silk = (pcbnew.F_SilkS, pcbnew.B_SilkS)
    want = pcbnew.FromMM(minimum)
    thin, changed = Counter(), 0
    for fp in b.GetFootprints():
        for item in fp.GraphicalItems():
            if item.GetClass() != "PCB_SHAPE" or item.GetLayer() not in silk:
                continue
            w = item.GetWidth()
            if 0 < w < want:
                thin[round(pcbnew.ToMM(w), 3)] += 1
                if not check_only:
                    item.SetWidth(want)
                    changed += 1
    print(f"{path.name}: линий шелкографии тоньше {minimum} мм: {sum(thin.values())} {dict(thin)}")
    if check_only:
        return 1 if thin else 0
    if changed:
        b.Save(str(path))
        # pcbnew 10.0.6 под Windows сохранил файл с CRLF (проверено 2026-11-19); в git он с LF
        data = path.read_bytes()
        if b"\r\n" in data:
            path.write_bytes(data.replace(b"\r\n", b"\n"))
        print(f"поднято до {minimum} мм: {changed}; файл сохранён")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
