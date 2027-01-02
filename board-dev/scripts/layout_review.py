"""Проверки компоновки и трассировки, которых не делают DRC и board_report.py.

Чек-лист «Критерии оптимальности компоновки и разводки PCB» v1.1
(копия в скилле: reference/pcb-layout-criteria-v1.1.md), разделы 3-11.
Плату только читает.

    <KPY> layout_review.py плата.kicad_pcb [--stage placement|routing|all]
          [--gap 1.5] [--via-pad-gap 0.25] [--return-mm 5.0]
          [--gnd-regex "GND"] [--json out.json]

KPY - Python из KiCad (pcbnew):
    %LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe

Стадия placement (можно до трассировки):
  P1 габарит, площадь контура, отношение сторон, детали, доля courtyard (§3.1, §11)
  P2 зазоры courtyard-courtyard и по корпусу F.Fab/B.Fab; пары < --gap (§5, §2)
  P3 courtyard и медь площадок до края платы (§3.2)
  P4 отверстия крепежа до чужих courtyard (§3.2)
  P5 3D-модели: нет модели / файл не найден (§1 п. 5-6, §2)
  P6 воздушные связи (MST по центрам площадок, приближение ratsnest):
     суммарная длина, пересечения связей разных цепей, худшие цепи (§4.2, §11)
  P7 ориентация однотипных деталей - повороты по посадочным местам (§6)
  P8 контрольные точки: свободное место вокруг площадки для щупа (§10)
Стадия routing:
  R1 переход в площадке или ближе --via-pad-gap медь-медь; переход внутри
     courtyard детали (под корпусом) (§8.3)
  R2 обратный путь при смене слоя: до ближайшего GND-перехода или
     выводной GND-площадки от каждого сигнального перехода (§8.1)
  R3 Т-узлы и висящие концы дорожек: длина самой короткой ветви
     (stub) и концы без площадки/перехода (§8.2)
  R4 смены слоя по цепям (§11)
  R5 медь дорожек до края платы (§3.2)

Пороги --gap, --return-mm - проектные (профиль платы), не нормативы;
--gap 1,5 мм - база §6.3 (ручная пайка), --return-mm 5 мм - эвристика
скрипта, норматива нет. Выход: 0 - нет FAIL; 1 - есть FAIL (перекрытие
courtyard, переход перекрывает чужую площадку или свою SMD-площадку,
висящий конец дорожки); 2 - ошибка запуска.
"""

import argparse
import json
import math
import os
import re
import sys
from collections import defaultdict

import pcbnew

NM = 1e6


def mm(v):
    return v / NM


# ---------- геометрия (мм) ----------

def poly_points(sps):
    """SHAPE_POLY_SET -> список внешних контуров [(x, y), ...] в мм."""
    out = []
    for i in range(sps.OutlineCount()):
        o = sps.Outline(i)
        pts = [(mm(o.CPoint(j).x), mm(o.CPoint(j).y)) for j in range(o.PointCount())]
        if len(pts) >= 2:
            out.append(pts)
    return out


def segs(poly):
    n = len(poly)
    return [(poly[k], poly[(k + 1) % n]) for k in range(n)]


def pt_seg(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def seg_cross(a, b, c, d):
    def o(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(v) < 1e-12 else (1 if v > 0 else -1)
    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def seg_seg(a, b, c, d):
    if seg_cross(a, b, c, d):
        return 0.0
    return min(pt_seg(a, c, d), pt_seg(b, c, d), pt_seg(c, a, b), pt_seg(d, a, b))


def inside(p, poly):
    x, y = p
    c = False
    n = len(poly)
    for k in range(n):
        x1, y1 = poly[k]
        x2, y2 = poly[(k + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


def poly_dist(P, Q):
    """Минимальное расстояние между многоугольниками; -1, если пересекаются/вложены."""
    if inside(P[0], Q) or inside(Q[0], P):
        return -1.0
    d = min(seg_seg(a, b, c, e) for a, b in segs(P) for c, e in segs(Q))
    return -1.0 if d == 0.0 else d


def polys_dist(A, B):
    return min(poly_dist(p, q) for p in A for q in B)


def pt_poly(p, polys):
    """Расстояние от точки до многоугольников; 0, если внутри."""
    best = 1e9
    for poly in polys:
        if inside(p, poly):
            return 0.0
        best = min(best, min(pt_seg(p, a, b) for a, b in segs(poly)))
    return best


def area(poly):
    return abs(sum(poly[k][0] * poly[(k + 1) % len(poly)][1] - poly[(k + 1) % len(poly)][0] * poly[k][1]
                   for k in range(len(poly)))) / 2


def bbox_poly(bb):
    x0, y0, x1, y1 = mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


# ---------- сбор данных платы ----------

def pad_polys(pad, layer):
    s = pcbnew.SHAPE_POLY_SET()
    pad.TransformShapeToPolygon(s, layer, 0, pcbnew.FromMM(0.005), pcbnew.ERROR_INSIDE)
    return poly_points(s)


def fp_courtyard(fp):
    layer = pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd
    return poly_points(fp.GetCourtyard(layer))


def fp_body(fp):
    """Корпус - рамка графики слоя Fab стороны детали (приближение)."""
    layer = pcbnew.B_Fab if fp.IsFlipped() else pcbnew.F_Fab
    bb = None
    for g in fp.GraphicalItems():
        if g.GetLayer() == layer and g.GetClass() != "PCB_TEXT":
            x = g.GetBoundingBox()
            if bb is None:
                bb = pcbnew.BOX2I(x.GetOrigin(), x.GetSize())
            else:
                bb.Merge(x)
    return [bbox_poly(bb)] if bb is not None else []


def is_hole(fp):
    return "MountingHole" in fp.GetFPIDAsString()


MODEL_VARS = ("KICAD10_3DMODEL_DIR", "KICAD9_3DMODEL_DIR", "KICAD8_3DMODEL_DIR",
              "KICAD7_3DMODEL_DIR", "KICAD6_3DMODEL_DIR", "KISYS3DMOD")


def resolve_model(path, board_dir):
    share = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "KiCad", "10.0",
                         "share", "kicad", "3dmodels")
    p = path
    for v in MODEL_VARS:
        p = p.replace("${%s}" % v, os.environ.get(v, share))
    p = p.replace("${KIPRJMOD}", board_dir)
    if "${" in p:
        return p, False
    if not os.path.isabs(p):
        p = os.path.join(board_dir, p)
    if os.path.exists(p):
        return p, True
    alt = os.path.splitext(p)[0]
    return p, any(os.path.exists(alt + e) for e in (".step", ".stp", ".wrl"))


def board_outline(b):
    s = pcbnew.SHAPE_POLY_SET()
    b.GetBoardPolygonOutlines(s, True)
    return poly_points(s)


# ---------- проверки ----------

def p_checks(b, a, R, fails):
    fps = [f for f in b.GetFootprints()]
    parts = [f for f in fps if not is_hole(f)]
    outline = board_outline(b)
    bb = b.GetBoardEdgesBoundingBox()
    W, H = mm(bb.GetWidth()), mm(bb.GetHeight())
    A = sum(area(p) for p in outline)
    cy = {f.GetReference(): fp_courtyard(f) for f in fps}
    body = {f.GetReference(): fp_body(f) for f in parts}
    cy_area = sum(area(p) for f in parts for p in cy[f.GetReference()])
    R["P1"] = {"габарит_мм": [round(W, 2), round(H, 2)], "площадь_контура_мм2": round(A, 1),
               "отношение_сторон": round(max(W, H) / min(W, H), 2), "деталей": len(parts),
               "деталей_на_см2": round(len(parts) / (A / 100), 3),
               "доля_courtyard_%": round(100 * cy_area / A, 1),
               "без_courtyard": sorted(f.GetReference() for f in parts if not cy[f.GetReference()])}

    pairs = []
    refs = [f.GetReference() for f in parts]
    side = {f.GetReference(): f.IsFlipped() for f in parts}
    for i, r1 in enumerate(refs):
        for r2 in refs[i + 1:]:
            if not cy[r1] or not cy[r2] or side[r1] != side[r2]:
                continue
            d = polys_dist(cy[r1], cy[r2])
            if d < a.gap:
                db = polys_dist(body[r1], body[r2]) if body[r1] and body[r2] else None
                pairs.append((r1, r2, round(d, 2), None if db is None else round(db, 2)))
    pairs.sort(key=lambda t: t[2])
    over = [p for p in pairs if p[2] < 0]
    for p in over:
        fails.append(f"P2 перекрытие courtyard {p[0]}-{p[1]}")
    # двусторонний монтаж: выводы THT одной стороны под courtyard детали другой (§5)
    tht_under = []
    for f in parts:
        for pad in f.Pads():
            if pad.GetAttribute() != pcbnew.PAD_ATTRIB_PTH:
                continue
            c = (mm(pad.GetPosition().x), mm(pad.GetPosition().y))
            for g in parts:
                if g is not f and side[g.GetReference()] != side[f.GetReference()] and cy[g.GetReference()]                         and pt_poly(c, cy[g.GetReference()]) == 0.0:
                    tht_under.append((f"{f.GetReference()}-{pad.GetNumber()}", g.GetReference()))
    R["P2"] = {"порог_мм": a.gap, "сравниваются": "детали одной стороны",
               "пар_ниже_порога": len(pairs), "перекрытий": len(over),
               "пары(courtyard, корпус Fab; -1 = пересечение)": pairs,
               "вывод_THT_под_деталью_другой_стороны": tht_under}

    edge_segs = [s for poly in outline for s in segs(poly)]

    def to_edge(polys):
        return min(seg_seg(p, q, c, d) for poly in polys for p, q in segs(poly) for c, d in edge_segs)
    cy_edge = sorted(((round(to_edge(cy[r]), 2), r) for r in refs if cy[r]))[:8]
    pad_edge = []
    for f in parts:
        for pad in f.Pads():
            for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
                if pad.IsOnLayer(layer):
                    pp = pad_polys(pad, layer)
                    if pp:
                        pad_edge.append((round(to_edge(pp), 2), f"{f.GetReference()}-{pad.GetNumber()}"))
                    break
    pad_edge.sort()
    R["P3"] = {"courtyard_до_края_мин(8)": cy_edge, "медь_площадок_до_края_мин(5)": pad_edge[:5]}

    holes = [f for f in fps if is_hole(f)]
    hd = []
    for h in holes:
        hp = cy[h.GetReference()] or bbox_poly(h.GetBoundingBox()) and [bbox_poly(h.GetBoundingBox())]
        best = min(((polys_dist(hp, cy[r]), r) for r in refs if cy[r]), default=(None, None))
        hd.append((h.GetReference() or "hole", round(best[0], 2) if best[0] is not None else None, best[1]))
    R["P4"] = {"крепёж: ближайший courtyard (мм, деталь)": hd}

    bdir = os.path.dirname(os.path.abspath(a.pcb))
    none, missing = [], []
    for f in parts:
        ms = list(f.Models())
        if not ms:
            none.append(f.GetReference())
            continue
        for m in ms:
            p, ok = resolve_model(m.m_Filename, bdir)
            if not ok:
                missing.append(f"{f.GetReference()}: {m.m_Filename}")
    R["P5"] = {"без_3D_модели": sorted(none), "модель_не_найдена": missing,
               "примечание": "высоту из STEP скрипт не читает; коллизии - kicad-cli pcb export step / render"}

    # воздушные связи: MST по центрам площадок каждой цепи
    zone_nets = {z.GetNetname() for z in b.Zones() if z.GetNetCode() > 0}
    skip = set() if a.ratsnest_all else zone_nets
    pads_by_net = defaultdict(list)
    for f in parts:
        for pad in f.Pads():
            if pad.GetNetCode() > 0 and pad.GetNetname() not in skip:
                p = pad.GetPosition()
                pads_by_net[pad.GetNetname()].append((mm(p.x), mm(p.y)))
    edges = []
    for net, pts in pads_by_net.items():
        pts = list(dict.fromkeys(pts))
        if len(pts) < 2:
            continue
        used, dist, par = {0}, {k: math.dist(pts[0], pts[k]) for k in range(1, len(pts))}, {k: 0 for k in range(1, len(pts))}
        while dist:
            k = min(dist, key=dist.get)
            edges.append((net, pts[par[k]], pts[k]))
            used.add(k)
            del dist[k]
            for j in dist:
                dj = math.dist(pts[k], pts[j])
                if dj < dist[j]:
                    dist[j], par[j] = dj, k
    cross = defaultdict(int)
    total = 0
    for i, (n1, a1, b1) in enumerate(edges):
        for n2, a2, b2 in edges[i + 1:]:
            if n1 != n2 and seg_cross(a1, b1, a2, b2):
                total += 1
                cross[n1] += 1
                cross[n2] += 1
    R["P6"] = {"не_учтены(заливка)": sorted(skip), "связей": len(edges),
               "длина_связей_мм": round(sum(math.dist(e[1], e[2]) for e in edges), 1),
               "пересечений": total,
               "цепи_с_наибольшим_числом_пересечений(10)": sorted(cross.items(), key=lambda t: -t[1])[:10],
               "примечание": "MST по центрам площадок - приближение ratsnest KiCad; индикатор, не оценка"}

    rot = defaultdict(lambda: defaultdict(list))
    for f in parts:
        rot[f.GetFPIDAsString()][int(round(f.GetOrientationDegrees())) % 360].append(f.GetReference())
    R["P7"] = {fp: {str(k): v for k, v in sorted(d.items())} for fp, d in sorted(rot.items())
               if sum(len(v) for v in d.values()) >= 2 and len(d) > 1}

    tps = [f for f in parts if f.GetReference().startswith("TP")]
    tpd = []
    for t in tps:
        pts = [pd for pd in t.Pads()]
        if not pts:
            continue
        pp = pad_polys(pts[0], pcbnew.F_Cu if pts[0].IsOnLayer(pcbnew.F_Cu) else pcbnew.B_Cu)
        best = min(((polys_dist(pp, cy[r]), r) for r in refs if r != t.GetReference() and cy[r]),
                   default=(None, None))
        tpd.append((t.GetReference(), round(best[0], 2) if best[0] is not None else None, best[1]))
    R["P8"] = {"площадка TP -> ближайший чужой courtyard (мм, деталь)": tpd}


def r_checks(b, a, R, fails):
    gre = re.compile(a.gnd_regex)
    parts = [f for f in b.GetFootprints() if not is_hole(f)]
    cy = {f.GetReference(): fp_courtyard(f) for f in parts}
    pads = []
    for f in parts:
        for pad in f.Pads():
            for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
                if pad.IsOnLayer(layer):
                    pads.append((f, pad, layer, pad_polys(pad, layer)))
    vias = [t for t in b.GetTracks() if t.Type() == pcbnew.PCB_VIA_T]

    r1, under = [], []
    for v in vias:
        c = (mm(v.GetPosition().x), mm(v.GetPosition().y))
        rad = mm(v.GetWidth(pcbnew.F_Cu)) / 2
        for f, pad, layer, pp in pads:
            if not pp:
                continue
            d = pt_poly(c, pp) - rad
            if d < a.via_pad_gap:
                same = pad.GetNetname() == v.GetNetname()
                smd = pad.GetAttribute() == pcbnew.PAD_ATTRIB_SMD
                kind = "перекрытие" if d < 0 else "ближе порога"
                r1.append((v.GetNetname(), [round(c[0], 2), round(c[1], 2)],
                           f"{f.GetReference()}-{pad.GetNumber()}", round(d, 2), kind,
                           "своя цепь" if same else "чужая цепь", "SMD" if smd else "выводная"))
                if d < 0 and (not same or smd):
                    fails.append(f"R1 переход {v.GetNetname()} в площадке {f.GetReference()}-{pad.GetNumber()}")
        for f in parts:
            body = fp_body(f)
            if body and inside(c, body[0]):
                under.append((v.GetNetname(), [round(c[0], 2), round(c[1], 2)], f.GetReference()))
    R["R1"] = {"порог_медь_медь_мм": a.via_pad_gap,
               "переход_у_площадки": sorted(set(tuple(map(str, x)) for x in r1)),
               "переход_под_корпусом(Fab)": under}

    gnd_pts = [(mm(v.GetPosition().x), mm(v.GetPosition().y)) for v in vias if gre.search(v.GetNetname())]
    gnd_pts += [(mm(pad.GetPosition().x), mm(pad.GetPosition().y)) for f, pad, layer, pp in pads
                if gre.search(pad.GetNetname()) and pad.GetAttribute() == pcbnew.PAD_ATTRIB_PTH]
    rv = []
    for v in vias:
        if gre.search(v.GetNetname()):
            continue
        c = (mm(v.GetPosition().x), mm(v.GetPosition().y))
        d = min((math.dist(c, g) for g in gnd_pts), default=None)
        rv.append((v.GetNetname(), [round(c[0], 2), round(c[1], 2)], None if d is None else round(d, 2)))
    far = [x for x in rv if x[2] is None or x[2] > a.return_mm]
    R["R2"] = {"порог_центр_центр_мм": a.return_mm, "сигнальных_переходов": len(rv),
               "дальше_порога": len(far), "все(цепь, место, до GND)": sorted(rv, key=lambda t: -(t[2] or 1e9))}

    # граф дорожек по цепям
    tracks = [t for t in b.GetTracks() if t.Type() in (pcbnew.PCB_TRACE_T, pcbnew.PCB_ARC_T)]
    key = lambda p: (round(mm(p.x), 3), round(mm(p.y), 3))
    pads_by_net_layer = defaultdict(list)
    for f, pad, layer, pp in pads:
        pads_by_net_layer[(pad.GetNetname(), layer)].append(pp)
    via_pts = defaultdict(list)
    for v in vias:
        via_pts[v.GetNetname()].append(((mm(v.GetPosition().x), mm(v.GetPosition().y)), mm(v.GetWidth(pcbnew.F_Cu)) / 2))
    adj = defaultdict(list)
    nodes = {}
    for t in tracks:
        n, L = t.GetNetname(), t.GetLayer()
        s, e = key(t.GetStart()), key(t.GetEnd())
        ln = mm(t.GetLength())
        adj[(n, L, s)].append(((n, L, e), ln))
        adj[(n, L, e)].append(((n, L, s), ln))
        nodes[(n, L, s)] = nodes[(n, L, e)] = True

    zones = [z for z in b.Zones() if z.GetNetCode() > 0]
    seg_by_net_layer = defaultdict(list)
    for t in tracks:
        if t.Type() == pcbnew.PCB_TRACE_T:
            seg_by_net_layer[(t.GetNetname(), t.GetLayer())].append(
                ((mm(t.GetStart().x), mm(t.GetStart().y)), (mm(t.GetEnd().x), mm(t.GetEnd().y)), mm(t.GetWidth()) / 2))

    def term(node):
        """Конец соединён: площадка, переход, заливка своей цепи или середина
        другой дорожки своей цепи (Т-стык на отрезке)."""
        n, L, p = node
        if any(pt_poly(p, pp) == 0.0 for pp in pads_by_net_layer.get((n, L), [])):
            return "pad"
        if any(math.dist(p, c) <= r + 1e-3 for c, r in via_pts.get(n, [])):
            return "via"
        for s0, s1, hw in seg_by_net_layer.get((n, L), []):
            if math.dist(p, s0) > 1e-3 and math.dist(p, s1) > 1e-3 and pt_seg(p, s0, s1) <= hw:
                return "tee"
        pos = pcbnew.VECTOR2I(pcbnew.FromMM(p[0]), pcbnew.FromMM(p[1]))
        if any(z.GetNetname() == n and z.IsOnLayer(L) and z.HitTestFilledArea(L, pos) for z in zones):
            return "zone"
        return ""
    kind = {nd: term(nd) for nd in nodes}
    is_term = {nd: kind[nd] in ("pad", "via", "zone") for nd in nodes}
    dangling = [(nd[0], b.GetLayerName(nd[1]), list(nd[2]))
                for nd in nodes if len(adj[nd]) == 1 and not kind[nd]]
    for d in dangling:
        fails.append(f"R3 висящий конец {d[0]} {d[2]}")
    stubs = []

    def walk(prev, cur, tot):
        while len(adj[cur]) == 2 and not is_term[cur]:
            a2 = [x for x in adj[cur] if x[0] != prev]
            if not a2:
                break
            prev, (cur, l2) = cur, a2[0]
            tot += l2
        return round(tot, 2)
    for nd in nodes:
        if len(adj[nd]) == 1 and kind[nd] == "tee":
            nxt, ln = adj[nd][0]
            stubs.append((nd[0], list(nd[2]), walk(nd, nxt, ln), "Т-стык на середине отрезка"))
    for nd in nodes:
        if len(adj[nd]) >= 3 and not is_term[nd]:
            branches = []
            for nxt, ln in adj[nd]:
                prev, cur, tot = nd, nxt, ln
                while len(adj[cur]) == 2 and not is_term[cur]:
                    a2 = [x for x in adj[cur] if x[0] != prev]
                    if not a2:
                        break
                    prev, (cur, l2) = cur, a2[0]
                    tot += l2
                branches.append(round(tot, 2))
            stubs.append((nd[0], list(nd[2]), min(branches), sorted(branches)))
    stubs.sort(key=lambda t: t[2])
    R["R3"] = {"висящих_концов": dangling, "Т-узлов": len(stubs),
               "Т-узлы(цепь, место, кратчайшая ветвь, ветви)": stubs}

    per = defaultdict(int)
    for v in vias:
        if not gre.search(v.GetNetname()):
            per[v.GetNetname()] += 1
    R["R4"] = {"смен_слоя_по_цепям": sorted(per.items(), key=lambda t: -t[1])}

    outline = board_outline(b)
    es = [s for poly in outline for s in segs(poly)]
    te = []
    for t in tracks:
        if t.Type() != pcbnew.PCB_TRACE_T:
            continue
        p, q = (mm(t.GetStart().x), mm(t.GetStart().y)), (mm(t.GetEnd().x), mm(t.GetEnd().y))
        d = min(seg_seg(p, q, c, e) for c, e in es) - mm(t.GetWidth()) / 2
        te.append((round(d, 2), t.GetNetname()))
    te.sort()
    R["R5"] = {"медь_дорожек_до_края_мин(3)": te[:3]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pcb")
    ap.add_argument("--stage", choices=("placement", "routing", "all"), default="all")
    ap.add_argument("--gap", type=float, default=1.5)
    ap.add_argument("--via-pad-gap", type=float, default=0.25)
    ap.add_argument("--return-mm", type=float, default=5.0)
    ap.add_argument("--gnd-regex", default="GND")
    ap.add_argument("--ratsnest-all", action="store_true", help="учитывать и цепи с заливкой")
    ap.add_argument("--json")
    a = ap.parse_args()
    try:
        b = pcbnew.LoadBoard(a.pcb)
    except Exception as e:
        print("не открыть плату:", e)
        return 2
    R, fails = {}, []
    if a.stage in ("placement", "all"):
        p_checks(b, a, R, fails)
    if a.stage in ("routing", "all"):
        r_checks(b, a, R, fails)
    for k, v in R.items():
        print(f"== {k}")
        if isinstance(v, dict):
            for kk, vv in v.items():
                if isinstance(vv, list) and len(vv) > 25:
                    print(f"  {kk}: ({len(vv)}, первые 25)")
                    for x in vv[:25]:
                        print("    ", x)
                elif isinstance(vv, list) and vv and isinstance(vv[0], (list, tuple)):
                    print(f"  {kk}:")
                    for x in vv:
                        print("    ", x)
                else:
                    print(f"  {kk}: {vv}")
    print(f"== FAIL: {len(fails)}")
    for f in fails:
        print("  ", f)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"results": R, "fail": fails}, fh, ensure_ascii=False, indent=1, default=str)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
