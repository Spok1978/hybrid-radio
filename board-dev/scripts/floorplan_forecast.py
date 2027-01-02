"""Прогноз компоновки до расстановки (фаза 7б) и сверка прогноза с фактом.

Плату и нетлист только читает.

    <KPY> floorplan_forecast.py плата.kicad_pcb --net "Hybryd Radio.net"
          [--size 210x70] [--zones zones.json] [--gnd-regex "^/?GND$"]
          [--sensitive "tuner|mixer"] [--noisy "supply|power"]
          [--json out.json] [--svg out.svg]

Режимы:
  - zones.json задан  -> ПРОГНОЗ по эскизу блоков: {"блок": [x, y, w, h], ...} в мм
                         от левого верхнего угла платы. Детали могут быть ещё не расставлены.
  - zones.json нет    -> «как расставлено»: зоны блоков = рамки их деталей на плате.
                         Так сверяется прогноз с разведённой платой (калибровка).

Метрики:
  F1 площадь: сумма courtyard (нет - рамка Fab) против площади платы; по блокам - против зоны.
  F2 связи между блоками: цепи (кроме заливаемых), которые идут больше чем в один блок.
  F3 уровень блоков: по каждой цепи - дерево (MST) по центрам её блоков, пересечения
     отрезков разных цепей, суммарная длина. Пересечение на 2 слоях - кандидат в переход/крюк.
  F4 уровень выводов (если детали расставлены): MST по площадкам, пересечения и длина.
  F5 соседство: расстояние между зонами «чувствительных» и «шумных» блоков.
  F6 факт (если разведено): переходы по цепям - сигнальные / GND, длина дорожек.

Чисел-норм нет: пороги - в профиле платы, коэффициент «пересечение -> переход»
берётся из истории прогнозов (reference/forecast-history.md).
"""
import argparse
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import pcbnew

NM = 1e6


def mm(v):
    return v / NM


# ---------- нетлист KiCad (s-выражения) ----------

def parse_sexp(text):
    tok = re.findall(r'\(|\)|"(?:\\.|[^"\\])*"|[^\s()]+', text)
    stack, cur = [], []
    for t in tok:
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            done, cur = cur, stack.pop()
            cur.append(done)
        else:
            cur.append(t[1:-1] if t.startswith('"') else t)
    return cur[0]


def field(node, name):
    for x in node:
        if isinstance(x, list) and x and x[0] == name:
            return x[1] if len(x) > 1 else ""
    return None


def read_net(path):
    root = parse_sexp(Path(path).read_text(encoding="utf-8"))
    block, nets = {}, defaultdict(list)
    for sec in root:
        if not isinstance(sec, list):
            continue
        if sec[0] == "components":
            for c in sec[1:]:
                sp = next((x for x in c if isinstance(x, list) and x[0] == "sheetpath"), None)
                names = field(sp, "names") if sp else "/"
                block[field(c, "ref")] = (names or "/").strip("/").split("/")[-1] or "root"
        elif sec[0] == "nets":
            for n in sec[1:]:
                name = field(n, "name")
                for node in n:
                    if isinstance(node, list) and node[0] == "node":
                        nets[name].append((field(node, "ref"), field(node, "pin")))
    return block, nets


# ---------- геометрия ----------

def ccw(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def cross(s, t):
    a, b = s
    c, d = t
    if a in (c, d) or b in (c, d):
        return False
    return (ccw(a, b, c) * ccw(a, b, d) < 0) and (ccw(c, d, a) * ccw(c, d, b) < 0)


def mst(points):
    pts = list(dict.fromkeys(points))
    if len(pts) < 2:
        return []
    used, edges = {pts[0]}, []
    rest = set(pts[1:])
    while rest:
        best = min(((math.dist(u, v), u, v) for u in used for v in rest))
        edges.append((best[1], best[2]))
        used.add(best[2])
        rest.discard(best[2])
    return edges


def count_crossings(segs_by_net):
    items = [(n, s) for n, ss in segs_by_net.items() for s in ss]
    x = 0
    worst = defaultdict(int)
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if items[i][0] != items[j][0] and cross(items[i][1], items[j][1]):
                x += 1
                worst[items[i][0]] += 1
                worst[items[j][0]] += 1
    return x, sorted(worst.items(), key=lambda kv: -kv[1])[:8]


def rect_dist(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    dx = max(0.0, max(ax, bx) - min(ax + aw, bx + bw))
    dy = max(0.0, max(ay, by) - min(ay + ah, by + bh))
    return math.hypot(dx, dy)


# ---------- плата ----------

def outline(b):
    bb = b.GetBoardEdgesBoundingBox()
    return mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetWidth()), mm(bb.GetHeight())


def fp_area_box(fp):
    layer = pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd
    cy = fp.GetCourtyard(layer)
    if cy.OutlineCount():
        bb = cy.BBox()
        return mm(bb.GetWidth()) * mm(bb.GetHeight()), (mm(bb.GetLeft()), mm(bb.GetTop()),
                                                          mm(bb.GetWidth()), mm(bb.GetHeight()))
    bb = fp.GetBoundingBox(False)
    return mm(bb.GetWidth()) * mm(bb.GetHeight()), (mm(bb.GetLeft()), mm(bb.GetTop()),
                                                      mm(bb.GetWidth()), mm(bb.GetHeight()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pcb")
    ap.add_argument("--net", required=True)
    ap.add_argument("--size", help="габарит платы WxH, мм (по умолчанию - контур Edge.Cuts)")
    ap.add_argument("--zones", help="JSON эскиза: {блок: [x, y, w, h]} от левого верхнего угла")
    ap.add_argument("--gnd-regex", default=r"^/?GND$", help="заливаемые цепи - не учитываются")
    ap.add_argument("--sensitive", default="", help="regex чувствительных блоков")
    ap.add_argument("--noisy", default="", help="regex шумных блоков")
    ap.add_argument("--with-placed", action="store_true", help="в режиме прогноза всё равно считать F4 по текущей расстановке в файле")
    ap.add_argument("--json")
    ap.add_argument("--svg")
    a = ap.parse_args()

    b = pcbnew.LoadBoard(a.pcb)
    block_of, nets = read_net(a.net)
    ox, oy, bw, bh = outline(b)
    if a.size:
        bw, bh = (float(v) for v in a.size.lower().split("x"))
    R = {"board": Path(a.pcb).stem, "size_mm": [round(bw, 1), round(bh, 1)]}

    fps = {fp.GetReference(): fp for fp in b.GetFootprints()}
    refs = [r for r in fps if not r.startswith("#")]
    gnd = re.compile(a.gnd_regex)

    # F1
    area_blk, box_blk = defaultdict(float), defaultdict(list)
    for r in refs:
        ar, box = fp_area_box(fps[r])
        blk = block_of.get(r, "?")
        area_blk[blk] += ar
        box_blk[blk].append(box)
    total = sum(area_blk.values())
    R["F1_fill"] = round(total / (bw * bh), 3)
    R["F1_parts"] = len(refs)

    # зоны
    if a.zones:
        zones = {k: tuple(v) for k, v in json.loads(Path(a.zones).read_text(encoding="utf-8")).items()}
        R["mode"] = "forecast"
        missing = sorted(set(area_blk) - set(zones))
        if missing:
            print(f"ВНИМАНИЕ: блоки без зоны в эскизе (их связи не учтены в F3): {missing}")
        R["blocks_without_zone"] = missing
    else:
        zones = {}
        for blk, boxes in box_blk.items():
            x0 = min(x for x, y, w, h in boxes) - ox
            y0 = min(y for x, y, w, h in boxes) - oy
            x1 = max(x + w for x, y, w, h in boxes) - ox
            y1 = max(y + h for x, y, w, h in boxes) - oy
            zones[blk] = (x0, y0, x1 - x0, y1 - y0)
        R["mode"] = "as-placed"
    R["F1_blocks"] = {k: {"parts_mm2": round(area_blk[k]), "zone_mm2": round(zones[k][2] * zones[k][3]) if k in zones else None,
                          "zone_fill": round(area_blk[k] / (zones[k][2] * zones[k][3]), 2) if k in zones and zones[k][2] * zones[k][3] else None}
                      for k in sorted(area_blk)}

    # F2 / F3
    center = {k: (x + w / 2, y + h / 2) for k, (x, y, w, h) in zones.items()}
    inter, segs_blk, matrix = 0, {}, defaultdict(int)
    for name, nodes in nets.items():
        if gnd.search(name or ""):
            continue
        blks = sorted({block_of.get(r, "?") for r, p in nodes if r in fps})
        if len(blks) < 2:
            continue
        inter += 1
        for i in range(len(blks)):
            for j in range(i + 1, len(blks)):
                matrix[f"{blks[i]} - {blks[j]}"] += 1
        pts = [center[k] for k in blks if k in center]
        segs_blk[name] = mst(pts)
    xb, worst_b = count_crossings(segs_blk)
    R["F2_inter_block_nets"] = inter
    R["F2_matrix"] = dict(sorted(matrix.items(), key=lambda kv: -kv[1]))
    R["F3_block_crossings"] = xb
    R["F3_block_wire_mm"] = round(sum(math.dist(*s) for ss in segs_blk.values() for s in ss))
    R["F3_worst_nets"] = worst_b

    # F4 - если детали расставлены внутри контура
    placed = sum(1 for r in refs if 0 <= mm(fps[r].GetPosition().x) - ox <= bw and 0 <= mm(fps[r].GetPosition().y) - oy <= bh)
    if placed == len(refs) and refs and (R["mode"] == "as-placed" or a.with_placed):
        segs_pin = {}
        pads_by_net = defaultdict(list)
        for fp in fps.values():
            for pad in fp.Pads():
                n = pad.GetNetname()
                if n and not gnd.search(n):
                    pads_by_net[n].append((round(mm(pad.GetPosition().x), 3), round(mm(pad.GetPosition().y), 3)))
        for n, pts in pads_by_net.items():
            segs_pin[n] = mst(pts)
        xp, worst_p = count_crossings(segs_pin)
        R["F4_pin_crossings"] = xp
        R["F4_pin_wire_mm"] = round(sum(math.dist(*s) for ss in segs_pin.values() for s in ss))
        R["F4_worst_nets"] = worst_p

    # F5
    if a.sensitive and a.noisy:
        sr, nr = re.compile(a.sensitive), re.compile(a.noisy)
        R["F5_adjacency_mm"] = sorted(
            [(s, n, round(rect_dist(zones[s], zones[n]), 1)) for s in zones for n in zones
             if sr.search(s) and nr.search(n) and s != n], key=lambda t: t[2])

    # F6 факт
    vias = [t for t in b.GetTracks() if t.GetClass() == "PCB_VIA"]
    tracks = [t for t in b.GetTracks() if t.GetClass() == "PCB_TRACK"]
    if vias or tracks:
        R["F6_vias_signal"] = sum(1 for v in vias if not gnd.search(v.GetNetname()))
        R["F6_vias_gnd"] = sum(1 for v in vias if gnd.search(v.GetNetname()))
        R["F6_track_mm"] = round(sum(mm(t.GetLength()) for t in tracks))

    # вывод
    print(f"## Прогноз компоновки: {R['board']} ({R['mode']}), {bw:.0f} x {bh:.0f} мм, деталей {R['F1_parts']}")
    print(f"F1 заполнение платы деталями: {R['F1_fill']:.0%}")
    for k, v in R["F1_blocks"].items():
        print(f"   {k}: детали {v['parts_mm2']} мм², зона {v['zone_mm2']} мм², заполнение зоны {v['zone_fill']}")
    print(f"F2 межблочных цепей: {inter}; самые связанные пары: {list(R['F2_matrix'].items())[:5]}")
    print(f"F3 пересечений связей между блоками: {xb}; длина связей {R['F3_block_wire_mm']} мм; цепи: {worst_b}")
    if "F4_pin_crossings" in R:
        print(f"F4 пересечений воздушных связей (выводы): {R['F4_pin_crossings']}; длина {R['F4_pin_wire_mm']} мм; цепи: {R['F4_worst_nets']}")
    if "F5_adjacency_mm" in R:
        print(f"F5 чувствительный - шумный, мм: {R['F5_adjacency_mm']}")
    if "F6_vias_signal" in R:
        print(f"F6 факт: переходов сигнальных {R['F6_vias_signal']}, GND {R['F6_vias_gnd']}, дорожек {R['F6_track_mm']} мм")

    if a.json:
        Path(a.json).write_text(json.dumps(R, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.svg:
        s = 4.0
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{bw * s + 20}" height="{bh * s + 20}" font-family="sans-serif" font-size="11">',
               f'<rect x="10" y="10" width="{bw * s}" height="{bh * s}" fill="white" stroke="black"/>']
        for k, (x, y, w, h) in zones.items():
            out.append(f'<rect x="{10 + x * s}" y="{10 + y * s}" width="{w * s}" height="{h * s}" fill="#dde8ff" fill-opacity="0.6" stroke="#36c"/>')
            out.append(f'<text x="{12 + x * s}" y="{24 + y * s}">{k}</text>')
        for ss in segs_blk.values():
            for (p, q) in ss:
                out.append(f'<line x1="{10 + p[0] * s}" y1="{10 + p[1] * s}" x2="{10 + q[0] * s}" y2="{10 + q[1] * s}" stroke="#c33" stroke-opacity="0.5"/>')
        out.append("</svg>")
        Path(a.svg).write_text("\n".join(out), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
