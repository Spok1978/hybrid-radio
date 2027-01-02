"""Сводка готовой платы для отчёта (база промптов, п. 8: пункты 7, 8, 10, 11).

Запускать питоном KiCad:
    "%LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe" hardware/skidl/board_report.py power

Печатает: классы цепей и ширины дорожек, сужения силовых цепей (длина каждого),
слои дорожек, углы 90° и острее, куски заливки GND, тексты шелкографии;
пишет hardware/kicad/<плата>/bom.csv (обозначение; номинал; посадочное место).
Плату не меняет.
"""

import collections
import math
import re
import sys
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
from make_boards import rules_of  # noqa: E402

BOARD = sys.argv[1] if len(sys.argv) > 1 else "power"
FOLDER = Path(__file__).resolve().parents[1] / "kicad" / BOARD
PCB = FOLDER / f"{BOARD}.kicad_pcb"
T = pcbnew.ToMM
CLASSES = rules_of(BOARD)["classes"]     # ширины этой платы, а не общие (аудит 2027-01-02, F06)


def ref_key(ref):
    m = re.match(r"([A-Z]+)(\d+)", ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)


NECK_MAX = 3.0      # мм: база §8 п. 7 - «сужений силовых цепей длиннее 3 мм нет»


def long_necks(tracks):
    """Сужения силовых цепей, идущие подряд (концами друг к другу), длиннее NECK_MAX:
    [(цепь, длина, наименьшая ширина, середина самого длинного отрезка)]."""
    left, out = list(tracks), []
    while left:
        group = [left.pop()]
        for g in group:                     # список растёт, пока находятся соседи
            pts = [(q.x, q.y) for q in (g.GetStart(), g.GetEnd())]
            for t in left[:]:
                if (t.GetNetCode() == g.GetNetCode() and t.GetLayer() == g.GetLayer()
                        and any(math.hypot(q.x - x, q.y - y) < 2000 for q in (t.GetStart(), t.GetEnd()) for x, y in pts)):
                    left.remove(t)
                    group.append(t)
        length = sum(T(t.GetLength()) for t in group)
        if length > NECK_MAX:
            m = max(group, key=lambda t: t.GetLength())
            s, e = m.GetStart(), m.GetEnd()
            out.append((m.GetNetname(), length, min(T(t.GetWidth()) for t in group),
                        (T(s.x + e.x) / 2, T(s.y + e.y) / 2)))
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    board = pcbnew.LoadBoard(str(PCB))
    bb = board.GetBoardEdgesBoundingBox()
    ox, oy = T(bb.GetLeft()), T(bb.GetTop())
    tracks = [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK"]
    vias = [t for t in board.GetTracks() if t.GetClass() == "PCB_VIA"]

    print(f"плата {BOARD}: дорожек {len(tracks)}, переходов {len(vias)}, "
          f"слои дорожек: {sorted({t.GetLayerName() for t in tracks})}")

    print("\nКлассы цепей (pcbnew GetNetClassName) и ширины дорожек:")
    per_net = collections.defaultdict(lambda: collections.defaultdict(float))
    cls = {}
    for t in tracks:
        per_net[t.GetNetname()][round(T(t.GetWidth()), 3)] += T(t.GetLength())
        cls[t.GetNetname()] = t.GetNetClassName()
    for f in board.GetFootprints():
        for p in f.Pads():
            if p.GetNetname():
                cls.setdefault(p.GetNetname(), p.GetNetClassName())
    for net in sorted(cls):
        widths = ", ".join(f"{w:g} мм x {l:.1f} мм" for w, l in sorted(per_net[net].items(), reverse=True))
        print(f"  {net:14} {cls[net]:10} {widths or 'только заливка/без дорожек'}")

    print("\nСужения (дорожка уже ширины своего класса):")
    n = 0
    for t in tracks:
        want = CLASSES.get(t.GetNetClassName(), CLASSES["Default"])
        if T(t.GetWidth()) < want - 1e-6:
            n += 1
            s, e = t.GetStart(), t.GetEnd()
            print(f"  {t.GetNetname():12} {T(t.GetWidth()):g} вместо {want:g} мм, длина {T(t.GetLength()):.2f} мм, "
                  f"({T(s.x) - ox:.1f}; {T(s.y) - oy:.1f}) - ({T(e.x) - ox:.1f}; {T(e.y) - oy:.1f})")
    print("  нет" if not n else f"  всего: {n}")
    long = long_necks([t for t in tracks if t.GetNetClassName().startswith("POWER")
                       and T(t.GetWidth()) < CLASSES.get(t.GetNetClassName(), 0) - 1e-6])
    for net, length, w, (x, y) in long:
        print(f"  СУЖЕНИЕ ДЛИННЕЕ {NECK_MAX:g} мм: {net} {length:.1f} мм подряд, до {w:g} мм, у ({x:.1f}; {y:.1f})")

    # Углы: точка, где сходятся ровно два отрезка одной цепи и нет площадки или
    # перехода (там угол закрыт их медью). Огрызки короче 0,05 мм, которые
    # оставляет трассировщик между двумя отрезками, не считаются отрезками:
    # их концы сливаются в одну точку, иначе поворот на 135 град через огрызок
    # 0,002 мм выглядел как два угла 90 град (2026-11-18).
    STUB = pcbnew.FromMM(0.05)
    alias = {}
    for t in tracks:
        if t.GetLength() < STUB:
            s, e = t.GetStart(), t.GetEnd()
            alias[(e.x, e.y, t.GetLayer(), t.GetNetCode())] = (s.x, s.y, t.GetLayer(), t.GetNetCode())

    def node(p, t):
        k = (p.x, p.y, t.GetLayer(), t.GetNetCode())
        for _ in range(10):
            if k not in alias:
                break
            k = alias[k]
        return k

    ends = collections.defaultdict(list)
    for t in tracks:
        if t.GetLength() < STUB:
            continue
        for p, q in ((t.GetStart(), t.GetEnd()), (t.GetEnd(), t.GetStart())):
            k = node(p, t)
            ends[k].append((q.x - k[0], q.y - k[1]))
    pads = {(p.GetPosition().x, p.GetPosition().y) for f in board.GetFootprints() for p in f.Pads()}
    pads |= {(v.GetPosition().x, v.GetPosition().y) for v in vias}
    sharp = 0
    for (x, y, _l, _n), lst in ends.items():
        if len(lst) != 2 or (x, y) in pads:
            continue
        (ax, ay), (bx, by) = lst
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        if la < 1000 or lb < 1000:
            continue
        ang = math.degrees(math.acos(max(-1.0, min(1.0, (ax * bx + ay * by) / la / lb))))
        if ang <= 91:
            sharp += 1
            print(f"  угол {ang:.0f}° у ({T(x) - ox:.1f}; {T(y) - oy:.1f})")
    print(f"\nУглов 90° и острее: {sharp}")

    print("\nЗаливка:")
    for z in board.Zones():
        fill = z.GetFilledPolysList(z.GetLayer())
        areas = sorted((fill.Outline(i).Area() / 1e12 for i in range(fill.OutlineCount())), reverse=True)
        print(f"  {z.GetNetname()} на {board.GetLayerName(z.GetFirstLayer())}: кусков {len(areas)}, площади мм²: "
              + ", ".join(f"{a:.0f}" for a in areas))

    print("\nТексты F.SilkS (кроме обозначений):")
    texts = [d.GetText() for d in board.GetDrawings()
             if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.F_SilkS]
    for t in sorted(texts):
        print(f"  {t}")
    print(f"  всего: {len(texts)}")

    rows = sorted(((f.GetReference(), f.GetValue(), str(f.GetFPID().GetUniStringLibId()))
                   for f in board.GetFootprints() if not f.GetReference().startswith("H")),
                  key=lambda r: ref_key(r[0]))
    bom = FOLDER / "bom.csv"
    bom.write_text("ref;value;footprint\n" + "".join(f"{r};{v};{fp}\n" for r, v, fp in rows),
                   encoding="utf-8", newline="\n")
    print(f"\n{bom}: строк {len(rows)}")
    return 1 if long else 0


if __name__ == "__main__":
    sys.exit(main())
