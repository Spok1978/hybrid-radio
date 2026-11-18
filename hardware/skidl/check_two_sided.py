"""Проверка двусторонней платы без металлизации отверстий.

DRC KiCad считает, что выводная площадка соединяет оба слоя. На самодельной
плате слои соединяют только переходы-проволочки и выводы, пропаянные с двух
сторон (boards.top_solderable, решение оператора 2026-11-14). Скрипт проверяет
то, чего DRC не видит:
  1) ни одна дорожка F.Cu не кончается на выводе, который нельзя паять сверху;
  2) все площадки GND соединены между собой заливкой и дорожками GND, если слои
     связывают только переходы GND и выводы GND, которые паяются с двух сторон.

Запускать питоном KiCad после add_gnd_zone.py:
    "%LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe" hardware/skidl/check_two_sided.py signal [--fix]
Выход 0 - чисто, 1 - есть замечания. Без --fix плату не меняет.

--fix: каждой отрезанной площадке GND добавляет на B.Cu дорожку 0,6 мм до
ближайшей точки общей земли: до заливки B.Cu либо, если по низу не пройти, до
нового перехода в заливку F.Cu. Точка ищется перебором по сетке; зазоры до
чужой меди считаются здесь же и потом проверяются DRC. После --fix снова
запустить DRC с --refill-zones и этот скрипт без --fix.
"""

import math
import sys
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
from boards import layers_of, top_solderable  # noqa: E402

BOARD = next((a for a in sys.argv[1:] if not a.startswith("--")), "signal")
FIX = "--fix" in sys.argv
TRACK_W, CLEAR = 0.6, 0.45        # дорожка спасения и зазор до чужой меди (правила: 0,4), мм
VIA_D, VIA_DRILL = 2.0, 0.8       # как переходы сшивки (add_gnd_zone.py)
REACH, STEP = 14.0, 0.5           # радиус и шаг перебора точек, мм
PCB = Path(__file__).resolve().parents[1] / "kicad" / BOARD / f"{BOARD}.kicad_pcb"
T = pcbnew.ToMM


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if layers_of(BOARD) != 2:
        print(f"плата {BOARD} односторонняя - проверять нечего")
        return 0
    board = pcbnew.LoadBoard(str(PCB))
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    bb = board.GetBoardEdgesBoundingBox()
    ox, oy = T(bb.GetLeft()), T(bb.GetTop())
    errors = []

    # --- 1. дорожки F.Cu на выводах, которые не паяются сверху
    no_top = {}
    for f in board.GetFootprints():
        ok = top_solderable(f.GetFPID().GetUniStringLibId())
        for p in f.Pads():
            if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH and not ok:
                no_top[(p.GetPosition().x, p.GetPosition().y)] = f"{f.GetReference()}-{p.GetNumber()}"
    tracks = [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK"]
    vias = [t for t in board.GetTracks() if t.GetClass() == "PCB_VIA"]
    hit = sorted({no_top[(q.x, q.y)] for t in tracks if t.GetLayer() == pcbnew.F_Cu
                  for q in (t.GetStart(), t.GetEnd()) if (q.x, q.y) in no_top})
    for name in hit:
        errors.append(f"дорожка F.Cu подходит к выводу {name}, который сверху не паяется")

    # --- 2. связность GND
    fills = {z.GetLayer(): z.GetFilledPolysList(z.GetLayer()) for z in board.Zones() if z.GetNetname() == "/GND"}
    if set(fills) != {pcbnew.F_Cu, pcbnew.B_Cu}:
        print("нет заливки GND на обоих слоях - сначала add_gnd_zone.py")
        return 1

    def frag(layer, x, y, r):
        """Номер куска заливки слоя, которого касается круг радиуса r (нм) в (x, y)."""
        fill = fills[layer]
        pts = [(x, y)] + [(x + rr * math.cos(a * math.pi / 8), y + rr * math.sin(a * math.pi / 8))
                          for rr in (r, r + pcbnew.FromMM(0.7), r + pcbnew.FromMM(1.3)) for a in range(16)]
        for px, py in pts:
            p = pcbnew.VECTOR2I(int(px), int(py))
            for i in range(fill.OutlineCount()):
                if fill.Contains(p, i):
                    return (layer, i)
        return None

    parent = {}

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        parent[find(a)] = find(b)

    links = 0
    for v in vias:
        if v.GetNetname() != "/GND":
            continue
        x, y = v.GetPosition().x, v.GetPosition().y
        union(("pt", x, y, pcbnew.F_Cu), ("pt", x, y, pcbnew.B_Cu))     # сам переход-проволочка
        links += 1
        for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
            g = frag(layer, x, y, v.GetWidth(layer) // 2)
            if g:
                union(g, ("pt", x, y, layer))
    # Дорожки GND: медь дорожки соединяет свои концы и все куски заливки своего
    # слоя, по которым проходит (заливка той же цепи сливается с дорожкой).
    for t in tracks:
        if t.GetNetname() != "/GND":
            continue
        layer = t.GetLayer()
        a, b = t.GetStart(), t.GetEnd()
        union(("pt", a.x, a.y, layer), ("pt", b.x, b.y, layer))
        steps = max(1, int(T(t.GetLength()) / 0.5))
        for k in range(steps + 1):
            x, y = a.x + (b.x - a.x) * k // steps, a.y + (b.y - a.y) * k // steps
            g = frag(layer, x, y, 0) if fills[layer].Contains(pcbnew.VECTOR2I(x, y)) else None
            if g:
                union(g, ("pt", a.x, a.y, layer))
    pads = []       # (имя, [куски заливки, к которым площадка припаяна])
    for f in board.GetFootprints():
        both = top_solderable(f.GetFPID().GetUniStringLibId())
        for p in f.Pads():
            if p.GetNetname() != "/GND":
                continue
            x, y = p.GetPosition().x, p.GetPosition().y
            r = max(p.GetSize(pcbnew.F_Cu).x, p.GetSize(pcbnew.F_Cu).y) // 2
            name = f"{f.GetReference()}-{p.GetNumber()}"
            if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD:
                layers = [pcbnew.F_Cu]
            elif both:
                layers = [pcbnew.F_Cu, pcbnew.B_Cu]
            else:
                layers = [pcbnew.B_Cu]
            node = ("pad", name)
            parent.setdefault(node, node)
            for layer in layers:
                union(node, ("pt", x, y, layer))        # дорожка, пришедшая в центр площадки
                g = frag(layer, x, y, r)
                if g:
                    union(node, g)
            if len(layers) == 2:
                links += 1
            pads.append((name, node, x, y))
    groups = {}
    for name, g, _x, _y in pads:
        groups.setdefault(find(g), []).append(name)
    main_root = max(groups, key=lambda k: len(groups[k])) if groups else None
    lost = [(name, x, y) for name, g, x, y in pads if find(g) != main_root]
    for root, g in groups.items():
        if root != main_root:
            errors.append(f"площадки GND отрезаны от общей земли (нет перехода на их куске заливки): {' '.join(g)}")
    if FIX and lost:
        return rescue(board, lost, lambda layer, x, y, r: (lambda g: g is not None and find(g) == main_root)(
            frag(layer, x, y, r)), fills, ox, oy)

    print(f"плата {BOARD}: выводов без пайки сверху {len(no_top)}, дорожек F.Cu на них {len(hit)}; "
          f"площадок GND {len(pads)}, соединений слоёв GND {links}, групп земли {len(groups)}")
    if errors:
        print("ЗАМЕЧАНИЯ:")
        for e in errors:
            print("  -", e)
        return 1
    print("чисто")
    return 0


def seg_dist(px, py, ax, ay, bx, by):
    """Расстояние от точки до отрезка."""
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    u = 0.0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    return math.hypot(px - ax - u * dx, py - ay - u * dy)


def seg_seg(a, b, c, d):
    """Расстояние между отрезками ab и cd."""
    def orient(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    if (orient(a, b, c) * orient(a, b, d) < 0) and (orient(c, d, a) * orient(c, d, b) < 0):
        return 0.0
    return min(seg_dist(*a, *c, *d), seg_dist(*b, *c, *d), seg_dist(*c, *a, *b), seg_dist(*d, *a, *b))


def rescue(board, lost, in_main, fills, ox, oy):
    """Дорожки (и при нужде переходы) GND для отрезанных площадок. Сохраняет плату."""
    gnd = board.FindNet("/GND")
    circles, segs, holes = [], [], []       # чужая медь B.Cu: (x, y, r) и ((a), (b), полуширина); отверстия
    for f in board.GetFootprints():
        for p in f.Pads():
            x, y = T(p.GetPosition().x), T(p.GetPosition().y)
            if p.GetDrillSize().x > 0:
                holes.append((x, y, T(max(p.GetDrillSize().x, p.GetDrillSize().y)) / 2))
            if p.GetNetname() == "/GND" or p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD:
                continue
            circles.append((x, y, T(max(p.GetSize(pcbnew.B_Cu).x, p.GetSize(pcbnew.B_Cu).y)) / 2 * 1.42))
    for t in board.GetTracks():
        if t.GetClass() == "PCB_VIA":
            x, y = T(t.GetPosition().x), T(t.GetPosition().y)
            holes.append((x, y, T(t.GetDrill()) / 2))
            if t.GetNetname() != "/GND":
                circles.append((x, y, T(t.GetWidth(pcbnew.B_Cu)) / 2))
        elif t.GetLayer() == pcbnew.B_Cu and t.GetNetname() != "/GND":
            segs.append(((T(t.GetStart().x), T(t.GetStart().y)), (T(t.GetEnd().x), T(t.GetEnd().y)), T(t.GetWidth()) / 2))
    ds = board.GetDesignSettings()
    h2h = T(max(ds.m_HoleToHoleMin, ds.m_HoleClearance)) + 0.1

    def track_ok(a, b):
        half = TRACK_W / 2 + CLEAR
        return (all(seg_dist(cx, cy, *a, *b) >= r + half for cx, cy, r in circles)
                and all(seg_seg(a, b, s0, s1) >= w + half for s0, s1, w in segs))

    def via_ok(x, y):
        r = VIA_D / 2
        return (all(math.hypot(x - cx, y - cy) >= r + cr + CLEAR for cx, cy, cr in circles)
                and all(seg_dist(x, y, *s0, *s1) >= r + w + CLEAR for s0, s1, w in segs)
                and all(math.hypot(x - hx, y - hy) >= r + hr + h2h for hx, hy, hr in holes)
                and all(fills[pcbnew.F_Cu].Contains(pcbnew.VECTOR2I(pcbnew.FromMM(x + r * math.cos(k * math.pi / 8)),
                                                                    pcbnew.FromMM(y + r * math.sin(k * math.pi / 8))))
                        for k in range(16))
                and in_main(pcbnew.F_Cu, pcbnew.FromMM(x), pcbnew.FromMM(y), 0))

    n = int(REACH / STEP)
    ring = sorted(((i * STEP, j * STEP) for i in range(-n, n + 1) for j in range(-n, n + 1)
                   if 1.5 <= math.hypot(i, j) * STEP <= REACH), key=lambda d: math.hypot(*d))
    jobs, failed = [], []
    for name, px, py in lost:
        a = (T(px), T(py))
        found = None
        for want_via in (False, True):
            for dx, dy in ring:
                b = (a[0] + dx, a[1] + dy)
                if want_via:
                    if not via_ok(*b):
                        continue
                elif not in_main(pcbnew.B_Cu, pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1]), 0):
                    continue
                if track_ok(a, b):
                    found = (b, want_via)
                    break
            if found:
                break
        if not found:
            failed.append(name)
            continue
        b, want_via = found
        jobs.append((a, b, want_via))
        segs.append((a, b, -TRACK_W / 2 - CLEAR))      # своя цепь: следующим дорожкам не мешает
        if want_via:
            holes.append((b[0], b[1], VIA_DRILL / 2))
        print(f"  {name}: дорожка GND {math.hypot(b[0] - a[0], b[1] - a[1]):.1f} мм до ({b[0] - ox:.1f}; {b[1] - oy:.1f})"
              + (", переход в заливку F.Cu" if want_via else ", в заливку B.Cu"))
    for a, b, want_via in jobs:
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(a[0]), pcbnew.FromMM(a[1])))
        t.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
        t.SetLayer(pcbnew.B_Cu)
        t.SetWidth(pcbnew.FromMM(TRACK_W))
        t.SetNet(gnd)
        board.Add(t)
        if want_via:
            v = pcbnew.PCB_VIA(board)
            v.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(b[0]), pcbnew.FromMM(b[1])))
            v.SetViaType(pcbnew.VIATYPE_THROUGH)
            v.SetWidth(pcbnew.FromMM(VIA_D))
            v.SetDrill(pcbnew.FromMM(VIA_DRILL))
            v.SetNet(gnd)
            board.Add(v)
    board.Save(str(PCB))
    print(f"--fix: добавлено дорожек GND {len(jobs)}, из них с переходом {sum(1 for j in jobs if j[2])}; "
          f"не удалось: {' '.join(failed) or 'нет'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
