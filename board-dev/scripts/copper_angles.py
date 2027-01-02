"""Прямые и острые углы меди готовой платы (база промптов §6.3, §6.4 п. 5).

    <python с shapely> copper_angles.py плата.kicad_pcb [--short 0.1]

Python с shapely - окружение KiCadRoutingTools:
    C:/Users/telen/tools/KiCadRoutingTools/.venv/Scripts/python.exe -X utf8 ...
Файл платы читается текстом (pcbnew не нужен), плату не меняет.

Две проверки:
1. По осям дорожек. Отрезки длиной <= --short (по умолчанию 0,1 мм
   ВКЛЮЧИТЕЛЬНО) стягиваются в точку: база §6.3 считает такой срез прямым
   углом, а V-поворот из двух 45° с площадкой ровно 0,100 мм (плата кнопок
   пресетов, 2026-11-20) board_report.py не видит. Узел на площадке не
   считается. Печатаются изломы (2 отрезка) и пары в Т-узлах (3+) с углом
   <= 91°.
2. По контуру меди: для каждой цепи на каждом слое - объединение дорожек
   (с круглыми концами); вогнутые вершины контура с углом < 89° - острый
   клин («кислотная ловушка»), 89...91° - прямой. Клин, вершина которого
   лежит внутри площадки, отбрасывается - его закрывает медь площадки.
   Стык дорожки с краем площадки не проверяется (база §6.3 говорит об
   углах дорожек).
   Ловит прямые углы в Т-узлах, которых не видит board_report.py
   (плата current-loop, Freerouting: 4 таких, 2026-11-19).
Площадки приближаются: circle - круг, oval - отрезок с круглыми концами,
rect/roundrect/trapezoid/custom - прямоугольник по size.

Выход 0 - острых клиньев и изломов нет (прямые только печатаются), 1 - есть острые.
"""

import math
import re
import sys
from collections import defaultdict

from shapely import affinity
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union


def parse(text):
    """S-выражение -> вложенные списки (строки в кавычках - str, остальное - str)."""
    tok = re.findall(r'"(?:\\.|[^"\\])*"|\(|\)|[^\s()"]+', text)
    stack, cur = [], []
    for t in tok:
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            done = cur
            cur = stack.pop()
            cur.append(done)
        else:
            cur.append(t[1:-1] if t.startswith('"') else t)
    return cur[0]


def kids(node, head):
    return [x for x in node if isinstance(x, list) and x and x[0] == head]


def one(node, head):
    k = kids(node, head)
    return k[0] if k else None


def nums(node):
    return [float(v) for v in node[1:] if isinstance(v, str) and re.fullmatch(r"-?[\d.]+", v)]


def rot(x, y, deg):
    """Поворот KiCad (против часовой при оси Y вниз)."""
    a = math.radians(deg)
    return x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)


def pad_shape(pad, fx, fy, fa):
    at = nums(one(pad, "at"))
    px, py = at[0], at[1]
    pa = at[2] if len(at) > 2 else 0.0          # в файле - уже с поворотом посадочного места
    w, h = nums(one(pad, "size"))[:2]
    dx, dy = rot(px, py, fa)
    cx, cy = fx + dx, fy + dy
    shape = pad[3] if len(pad) > 3 else "rect"
    if shape == "circle":
        g = Point(0, 0).buffer(w / 2, quad_segs=16)
    elif shape == "oval":
        r = min(w, h) / 2
        half = (max(w, h) - min(w, h)) / 2
        line = LineString([(-half, 0), (half, 0)]) if w >= h else LineString([(0, -half), (0, half)])
        g = line.buffer(r, quad_segs=16) if half > 0 else Point(0, 0).buffer(r, quad_segs=16)
    else:
        g = box(-w / 2, -h / 2, w / 2, h / 2)
    # поворот KiCad против часовой при оси Y вниз = по часовой в shapely (ось Y вверх)
    g = affinity.rotate(g, -pa, origin=(0, 0))
    return affinity.translate(g, cx, cy)


def pad_layers(pad, copper):
    lay = one(pad, "layers")
    names = [v for v in lay[1:]] if lay else []
    out = set()
    for n in names:
        if n in ("*.Cu", "F&B.Cu"):
            out |= set(copper)
        elif n.endswith(".Cu"):
            out.add(n)
    return out


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    path = argv[0]
    short = float(argv[argv.index("--short") + 1]) if "--short" in argv else 0.1
    root = parse(open(path, encoding="utf-8").read())
    copper = [l[1] for l in (one(root, "layers") or [])[1:] if isinstance(l, list) and len(l) > 1
              and str(l[1]).endswith(".Cu")]
    segs = []
    for s in kids(root, "segment"):
        (x0, y0), (x1, y1) = nums(one(s, "start")), nums(one(s, "end"))
        segs.append((one(s, "net")[1] if one(s, "net") else "", one(s, "layer")[1], x0, y0, x1, y1,
                     nums(one(s, "width"))[0]))
    if kids(root, "arc"):
        print(f"дуг: {len(kids(root, 'arc'))} - дуги не проверяются")
    pads = defaultdict(list)            # (цепь, слой) -> формы площадок
    pad_pts = []
    for fp in kids(root, "footprint"):
        at = nums(one(fp, "at"))
        fx, fy, fa = at[0], at[1], (at[2] if len(at) > 2 else 0.0)
        for p in kids(fp, "pad"):
            net = one(p, "net")
            g = pad_shape(p, fx, fy, fa)
            for lay in pad_layers(p, copper):
                pad_pts.append((lay, g))
                if net:
                    pads[(net[1], lay)].append(g)

    # 1. Оси дорожек
    key = lambda x, y: (round(x, 3), round(y, 3))      # noqa: E731
    parent = {}

    def find(a):
        while parent.get(a, a) != a:
            a = parent[a]
        return a
    for n, lay, x0, y0, x1, y1, w in segs:
        if math.hypot(x1 - x0, y1 - y0) <= short + 1e-9:
            a, b = find((lay, key(x0, y0))), find((lay, key(x1, y1)))
            if a != b:
                parent[a] = b
    node = defaultdict(list)
    for n, lay, x0, y0, x1, y1, w in segs:
        if math.hypot(x1 - x0, y1 - y0) <= short + 1e-9:
            continue
        for (px, py), (qx, qy) in (((x0, y0), (x1, y1)), ((x1, y1), (x0, y0))):
            node[(find((lay, key(px, py))), n)].append((qx - px, qy - py, px, py))
    bad_axis, right_axis = [], []
    for ((lay, _k), n), dirs in node.items():
        if len(dirs) < 2:
            continue
        x, y = dirs[0][2], dirs[0][3]
        if any(lay == pl and g.covers(Point(x, y)) for pl, g in pad_pts):
            continue
        for i in range(len(dirs)):
            for j in range(i + 1, len(dirs)):
                ax, ay, *_ = dirs[i]
                bx, by, *_ = dirs[j]
                c = (ax * bx + ay * by) / math.hypot(ax, ay) / math.hypot(bx, by)
                ang = math.degrees(math.acos(max(-1.0, min(1.0, c))))
                kind = "излом" if len(dirs) == 2 else f"Т-узел ({len(dirs)})"
                row = (round(ang, 1), n, lay, round(x, 3), round(y, 3), kind)
                if ang < 89:
                    bad_axis.append(row)
                elif ang <= 91:
                    right_axis.append(row)

    # 2. Контур меди
    by = defaultdict(list)
    for n, lay, x0, y0, x1, y1, w in segs:
        by[(n, lay)].append(LineString([(x0, y0), (x1, y1)]).buffer(w / 2, quad_segs=16))
    acute, right = [], []
    for (n, lay), gs in by.items():
        u = unary_union(gs)
        cover = [g.buffer(0.01) for pl, g in pad_pts if pl == lay]
        for poly in ([u] if u.geom_type == "Polygon" else list(u.geoms)):
            for ri, ring in enumerate([poly.exterior] + list(poly.interiors)):
                c = list(ring.coords)[:-1]
                left = ring.is_ccw if ri == 0 else not ring.is_ccw     # медь слева от обхода
                for i in range(len(c)):
                    a, o, b = c[i - 1], c[i], c[(i + 1) % len(c)]
                    v1, v2 = (a[0] - o[0], a[1] - o[1]), (b[0] - o[0], b[1] - o[1])
                    l1, l2 = math.hypot(*v1), math.hypot(*v2)
                    if l1 < 1e-6 or l2 < 1e-6:
                        continue
                    cross = (o[0] - a[0]) * (b[1] - o[1]) - (o[1] - a[1]) * (b[0] - o[0])
                    if not ((cross < 0) if left else (cross > 0)):
                        continue                    # выпуклая вершина
                    ang = math.degrees(math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / l1 / l2))))
                    if any(g.covers(Point(o)) for g in cover):
                        continue                    # внутри площадки
                    row = (round(ang, 1), n, lay, round(o[0], 2), round(o[1], 2))
                    if ang < 89:
                        acute.append(row)
                    elif ang <= 91:
                        right.append(row)

    print(f"{path}: отрезков {len(segs)}, площадок {len(pad_pts)}, срез <= {short} мм стянут в точку")
    print(f"по осям: изломов/пар острее 89° - {len(bad_axis)}, 89...91° - {len(right_axis)}")
    for r in sorted(bad_axis) + sorted(right_axis):
        print(f"  {r[0]}°  {r[1]}  {r[2]}  ({r[3]}; {r[4]})  {r[5]}")
    print(f"по контуру меди дорожек (клинья внутри площадок отброшены): острых клиньев < 89° - {len(acute)}, прямых 89...91° - {len(right)}")
    for r in sorted(acute) + sorted(right):
        print(f"  {r[0]}°  {r[1]}  {r[2]}  ({r[3]}; {r[4]})")
    return 1 if (acute or bad_axis) else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1:]))
