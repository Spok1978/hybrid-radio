"""Выводимость плотных посадочных мест до трассировки (скилл board-dev, критерий E1 разбора 2026-12-04).

Плату только читает. Для каждого посадочного места с шагом выводов <= --pitch-max
и числом площадок >= --min-pads считает:
  - просвет между соседними площадками в ряду и сколько дорожек в него входит
    при правилах класса (--track/--clear) и, если задано, при сужении (--neck-track/--neck-clear):
        n = floor((просвет - зазор) / (ширина + зазор)), т.е. n*ширина + (n+1)*зазор <= просвет;
  - для двухрядных: какие сигнальные выводы обязаны обходить корпус с торца
    (их прямой выход - наружу от второго ряда, а другие площадки цепи лежат по другую
    сторону оси разъёма, и пройти между выводами нельзя: n = 0);
  - ёмкость торцов: дорожек между крайней площадкой и краем платы на один слой
        m = floor((свободно - край) / (ширина + зазор)), свободно = расстояние до края - полплощадки.
    Чужие детали у торцов не учитываются: это верхняя оценка.

Вердикт по месту: FAIL - обходящих цепей больше, чем ёмкость торцов на всех слоях;
WARN - обходящие есть и между выводами не проходит ни одна дорожка (запас нулевой,
итог трассировки зависит от порядка цепей); OK - иначе.

    <KPY> escape_check.py плата.kicad_pcb [--track 0.6] [--clear 0.4] [--edge 1.0]
          [--neck-track 0.25 --neck-clear 0.2] [--layers 2] [--pitch-max 2.54]
          [--min-pads 6] [--gnd-regex GND] [--refs J3,U5] [--json out.json]

KPY - Python из KiCad: %LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe
Выход: 0 - нет FAIL; 1 - есть FAIL; 2 - ошибка запуска.
"""
import argparse
import json
import math
import re
import sys

try:
    import pcbnew
except ImportError:
    print("нужен Python из KiCad (pcbnew)", file=sys.stderr)
    sys.exit(2)


def mm(v):
    return pcbnew.ToMM(v)


def tracks_in(gap, w, c):
    if gap <= 0:
        return 0
    return max(0, math.floor((gap - c) / (w + c) + 1e-9))


def local(fp, p):
    """Координаты точки в системе посадочного места (мм)."""
    a = math.radians(fp.GetOrientationDegrees())
    dx, dy = mm(p.x) - mm(fp.GetPosition().x), mm(p.y) - mm(fp.GetPosition().y)
    return (dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a))


def pad_extent(fp, pad):
    """Размер площадки (вдоль локальной x, вдоль локальной y) с учётом её поворота."""
    sx, sy = mm(pad.GetSize().x), mm(pad.GetSize().y)
    rel = (pad.GetOrientationDegrees() - fp.GetOrientationDegrees()) % 180
    return (sy, sx) if 45 < rel < 135 else (sx, sy)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("board")
    ap.add_argument("--track", type=float, default=0.6)
    ap.add_argument("--clear", type=float, default=0.4)
    ap.add_argument("--edge", type=float, default=1.0)
    ap.add_argument("--neck-track", type=float)
    ap.add_argument("--neck-clear", type=float)
    ap.add_argument("--layers", type=int, default=2)
    ap.add_argument("--pitch-max", type=float, default=2.54)
    ap.add_argument("--min-pads", type=int, default=6)
    ap.add_argument("--gnd-regex", default="GND")
    ap.add_argument("--refs")
    ap.add_argument("--json")
    a = ap.parse_args()

    b = pcbnew.LoadBoard(a.board)
    bb = b.GetBoardEdgesBoundingBox()
    ex0, ey0 = mm(bb.GetX()), mm(bb.GetY())
    ex1, ey1 = ex0 + mm(bb.GetWidth()), ey0 + mm(bb.GetHeight())
    gnd = re.compile(a.gnd_regex)
    zone_nets = {z.GetNetname() for z in b.Zones() if z.GetNetCode() > 0}
    want = set(a.refs.split(",")) if a.refs else None

    pads_by_net = {}
    for f in b.GetFootprints():
        for p in f.Pads():
            if p.GetNetCode() > 0:
                pads_by_net.setdefault(p.GetNetname(), []).append((f.GetReference(), p))

    results, fails = [], 0
    for fp in b.GetFootprints():
        ref = fp.GetReference()
        if want and ref not in want:
            continue
        pads = [p for p in fp.Pads() if p.GetAttribute() in (pcbnew.PAD_ATTRIB_PTH, pcbnew.PAD_ATTRIB_SMD)]
        if len(pads) < a.min_pads:
            continue
        loc = [(p, local(fp, p.GetPosition()), pad_extent(fp, p)) for p in pads]
        xs = [l[0] for _, l, _ in loc]
        ys = [l[1] for _, l, _ in loc]
        along = 0 if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else 1  # ось рядов
        across = 1 - along
        rows = {}
        for p, l, e in loc:
            rows.setdefault(round(l[across], 1), []).append((p, l, e))
        gaps, pitch = [], None
        for r in rows.values():
            r.sort(key=lambda t: t[1][along])
            for (p1, l1, e1), (p2, l2, e2) in zip(r, r[1:]):
                d = l2[along] - l1[along]
                pitch = d if pitch is None else min(pitch, d)
                gaps.append(d - (e1[along] + e2[along]) / 2)
        if pitch is None or pitch > a.pitch_max + 1e-6 or not gaps:
            continue
        gap = min(gaps)
        n_rule = tracks_in(gap, a.track, a.clear)
        n_neck = tracks_in(gap, a.neck_track, a.neck_clear) if a.neck_track and a.neck_clear else None

        wraps = []
        rv = sorted(rows)
        if len(rv) == 2:
            mid = sum(rv) / 2
            for p, l, e in loc:
                net = p.GetNetname()
                if p.GetNetCode() <= 0 or net.startswith("unconnected-") or gnd.search(net) or net in zone_nets:
                    continue
                others = [q for r2, q in pads_by_net.get(net, []) if not (r2 == ref)]
                if not others:
                    continue
                cv = sum(local(fp, q.GetPosition())[across] for q in others) / len(others)
                exit_side = 1 if l[across] > mid else -1
                dest_side = 1 if cv > mid else -1
                if exit_side != dest_side:
                    wraps.append(f"{ref}-{p.GetNumber()} {net}")

        # ёмкость торцов: расстояние от крайних площадок до края платы вдоль оси рядов
        a_rad = math.radians(fp.GetOrientationDegrees())
        ux, uy = (math.cos(a_rad), -math.sin(a_rad)) if along == 0 else (math.sin(a_rad), math.cos(a_rad))
        cap = 0
        for sign, pick in ((1, max), (-1, min)):
            p, l, e = pick(loc, key=lambda t: t[1][along])
            px, py = mm(p.GetPosition().x), mm(p.GetPosition().y)
            dx, dy = sign * ux, sign * uy
            ts = []
            if abs(dx) > 1e-9:
                ts.append(((ex1 if dx > 0 else ex0) - px) / dx)
            if abs(dy) > 1e-9:
                ts.append(((ey1 if dy > 0 else ey0) - py) / dy)
            free = min(t for t in ts if t >= 0) - e[along] / 2 if ts else 0
            cap += max(0, math.floor((free - a.edge) / (a.track + a.clear) + 1e-9))
        cap *= a.layers

        if wraps and len(wraps) > cap:
            verdict = "FAIL"
            fails += 1
        elif wraps and n_rule == 0:
            verdict = "WARN"
        else:
            verdict = "OK"
        res = {"ref": ref, "pads": len(pads), "pitch_mm": round(pitch, 3), "min_gap_mm": round(gap, 3),
               "tracks_between_rule": n_rule, "tracks_between_neck": n_neck, "rows": len(rv),
               "wrap_needed": len(wraps), "wrap_nets": wraps, "end_capacity_all_layers": cap, "verdict": verdict}
        results.append(res)
        neck = f", при сужении {a.neck_track}/{a.neck_clear}: {n_neck}" if n_neck is not None else ""
        print(f"{verdict:4} {ref}: площадок {len(pads)}, шаг {pitch:.2f}, просвет {gap:.2f} мм; "
              f"дорожек между выводами при {a.track}/{a.clear}: {n_rule}{neck}; рядов {len(rv)}; "
              f"обходят торец: {len(wraps)} при ёмкости торцов {cap} (все слои, без учёта соседних деталей)")
        for w in wraps:
            print(f"       обход: {w}")

    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"rules": vars(a), "results": results}, fh, ensure_ascii=False, indent=1)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
