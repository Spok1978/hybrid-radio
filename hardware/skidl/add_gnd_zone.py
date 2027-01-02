"""Земляные полигоны по всему контуру платы, сшивка слоёв и заливка.

    "%LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe" hardware/skidl/add_gnd_zone.py signal

Односторонняя плата (docs/33, §15): земля — сплошной медью на нижнем слое,
так она соединяет площадки GND, которые не развёл трассировщик, и экономит
травильный раствор. Двусторонняя — полигон GND на обоих слоях (руководство
разводки §7.5). Соединение площадок с полигоном — через тепловые перемычки
(иначе не пропаять, руководство §5.2). Зазор полигона 0,6 мм — для домашнего
травления (ZONE_CLEARANCE); от края платы 1,0 мм.

Сшивка двусторонней платы (руководство §7.5, §8.1) — переходы GND:
- в каждом куске заливки не меньше двух, иначе кусок висит на одной
  площадке, а сторона платы под ним — «мёртвая» для обратного тока;
- сеткой с шагом STITCH_MM по всей плате и вдоль края. Шаг по формуле
  руководства «≤ λ/20 высшей рабочей частоты»: выше всего на плате FM-вход,
  до 108 МГц; в FR-4 (εr ≈ 4,5) λ = 3e8 / 108e6 / √4,5 ≈ 1,31 м, λ/20 ≈ 65 мм.
  Взято 20 мм — запас на гармоники цифровых фронтов (λ/20 при ~350 МГц).
  Сетка 3–5 мм из §8.1 — для плат до ~1 ГГц; при домашнем изготовлении
  каждый переход — отверстие и пропаянная проволочка, так что их число
  держим разумным.
Переход ставится только туда, где круг его площадки целиком лежит в
заливке GND обоих слоёв: заливка и так держит зазор 1,0 мм до чужой меди.
"""

import math
import sys
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
from boards import BOARDS, layers_of, top_joins_layers  # noqa: E402
from candidate import require_candidate  # noqa: E402

BOARD = sys.argv[1] if len(sys.argv) > 1 else "signal"
PCB = Path(__file__).resolve().parents[1] / "kicad" / BOARD / f"{BOARD}.kicad_pcb"

# Зазор заливки до чужой меди. Было 1,0 — заливка отступала от каждой
# дорожки на 1 мм и обрезала спицы термобарьеров (9 starved_thermal на
# сигнальной, 2026-10-08) и рвала полигон на куски. Руководство §8.1:
# зазор зоны ≥ общему зазору (0,4 мм, make_boards.py); 0,6 — с запасом для
# домашнего травления.
ZONE_CLEARANCE = 0.6
STITCH_MM = 20.0        # шаг сетки сшивки, обоснование — в шапке
VIA_D, VIA_DRILL = 2.0, 0.8     # как «виа» классов цепей (make_boards.py): отверстие под проволоку
MIN_THICKNESS = 0.5     # минимальная толщина заливки
THERMAL_GAP, THERMAL_SPOKE = 0.6, 0.8
# Свои числа платы - ключ "rules" в boards.py (сигнальная rev 6, решение
# оператора 2026-12-14 п. 7: зазор 0,30, толщина 0,25, термобарьер 0,30 / 0,40,
# переход сшивки 0,8/0,4, шаг 20); без ключа - числа выше (power, presets).
_R = BOARDS[BOARD].get("rules", {})
ZONE_CLEARANCE = _R.get("zone_clearance", ZONE_CLEARANCE)
MIN_THICKNESS = _R.get("zone_min_thickness", MIN_THICKNESS)
THERMAL_GAP = _R.get("thermal_gap", THERMAL_GAP)
THERMAL_SPOKE = _R.get("thermal_spoke", THERMAL_SPOKE)
VIA_D, VIA_DRILL = _R.get("stitch_via", (VIA_D, VIA_DRILL))
STITCH_MM = _R.get("stitch_mm", STITCH_MM)
# Площадки со сплошным соединением с заливкой вместо термобарьера.
# Сигнальная плата rev 4: J15-2 - земля входа с платы питания: силовая
# площадка, по руководству п. 5.2 ей и положено solid. J3-10, J3-33, J3-40,
# J7-1, J9-2, J9-5, U3-6, U4-6, U5-21 - решение оператора 2026-11-28 («сплошь
# только эти 9»): выводы GND в плотных рядах 2,5 / 2,54 мм (U3-6 - SMD тюнера),
# заливка подходит с одной стороны, второй спице места нет - DRC
# starved_thermal (прогон 2026-11-27, попытка 3).
# Список - по результату трассировки; после перетрассировки сверять с DRC.
# Плата питания: силовые площадки GND (руководство §5.2: solid для силовых,
# где важен минимум сопротивления) — вход J1, выходы J13 (12 В на
# усилители, до ~4 А), J14, J2 (USB), земля DC-DC U1, объёмные C1/C4, TVS D2
# (импульсный ток). Паять — паяльником помощнее: медь заливки тянет тепло.
SOLID_PADS = {"signal": ["J15-2", "J3-10", "J3-33", "J3-40", "J7-1", "J9-2", "J9-5", "U3-6", "U4-6", "U5-21"],
              # J2-SH - четыре лапки экрана USB-A: у одной из них между соседними
              # дорожками помещалась одна спица (starved_thermal, 2026-11-13); лапки
              # механические, паяются сплошь.
              "power": ["J1-2", "J13-2", "J14-2", "J2-4", "J2-SH", "U1-2", "U1-4", "C1-2", "C4-2", "D2-2"]}
GRID = 1.0              # шаг перебора точек-кандидатов, мм


def mm(v):
    return pcbnew.FromMM(v)


def add_zones(board, gnd, layers):
    bb = board.GetBoardEdgesBoundingBox()
    x0, y0, x1, y1 = bb.GetLeft(), bb.GetTop(), bb.GetRight(), bb.GetBottom()
    for layer in layers:
        zone = pcbnew.ZONE(board)
        zone.SetLayer(layer)
        zone.SetNet(gnd)
        zone.SetLocalClearance(mm(ZONE_CLEARANCE))
        zone.SetMinThickness(mm(MIN_THICKNESS))
        zone.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
        zone.SetThermalReliefGap(mm(THERMAL_GAP))
        zone.SetThermalReliefSpokeWidth(mm(THERMAL_SPOKE))
        outline = zone.Outline()
        outline.NewOutline()
        for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
            outline.Append(x, y)
        board.Add(zone)


def stitch_points(board):
    """Точки переходов GND по заливке обоих слоёв (после первой заливки)."""
    fills = {}
    for z in board.Zones():
        fills[z.GetLayer()] = z.GetFilledPolysList(z.GetLayer())
    f_fill, b_fill = fills[pcbnew.F_Cu], fills[pcbnew.B_Cu]
    r = VIA_D / 2
    # Отверстия площадок и переходов: не ближе большего из hole_clearance и
    # min_hole_to_hole правил платы (0,5 мм, make_boards.py) плюс 0,1 мм.
    ds = board.GetDesignSettings()
    h2h = pcbnew.ToMM(max(ds.m_HoleToHoleMin, ds.m_HoleClearance)) + 0.1
    holes = [(pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y),
              pcbnew.ToMM(max(p.GetDrillSize().x, p.GetDrillSize().y)) / 2)
             for f in board.GetFootprints() for p in f.Pads() if p.GetDrillSize().x > 0]
    holes += [(pcbnew.ToMM(v.GetPosition().x), pcbnew.ToMM(v.GetPosition().y), pcbnew.ToMM(v.GetDrill()) / 2)
              for v in board.GetTracks() if v.GetClass() == "PCB_VIA"]

    def ok(x, y):
        # медь перехода (VIA_D) до края чужого отверстия — по hole_clearance,
        # это строже, чем сверло до сверла (DRC 2026-10-08: 0,4992 у H2)
        if any(math.hypot(x - hx, y - hy) < VIA_D / 2 + hr + h2h for hx, hy, hr in holes):
            return False
        pts = [(x, y)] + [(x + r * math.cos(a * math.pi / 6), y + r * math.sin(a * math.pi / 6))
                          for a in range(12)]
        return all(f.Contains(pcbnew.VECTOR2I(mm(px), mm(py))) for f in (f_fill, b_fill) for px, py in pts)

    bb = board.GetBoardEdgesBoundingBox()
    X0, Y0 = pcbnew.ToMM(bb.GetLeft()), pcbnew.ToMM(bb.GetTop())
    W, H = pcbnew.ToMM(bb.GetWidth()), pcbnew.ToMM(bb.GetHeight())
    cand = [(X0 + i * GRID, Y0 + j * GRID) for j in range(1, int(H / GRID)) for i in range(1, int(W / GRID))]
    cand = [c for c in cand if ok(*c)]

    def frag(fill, x, y):
        pr = probe.get((x, y), 0.0)
        pts = [(x, y)] + [(x + pr * math.cos(a * math.pi / 4), y + pr * math.sin(a * math.pi / 4))
                          for a in range(8)] if pr else [(x, y)]
        for px, py in pts:
            p = pcbnew.VECTOR2I(mm(px), mm(py))
            i = next((i for i in range(fill.OutlineCount()) if fill.Contains(p, i)), None)
            if i is not None:
                return i
        return None

    # Уже стоящие соединения слоёв GND: переходы трассировки и выводные
    # площадки GND деталей, которые паяются с двух сторон (boards.top_solderable,
    # решение оператора 2026-11-14): такой вывод сшивает слои, как переход.
    # Выводы под корпусами разъёмов, гнёзд, реле сверху не паяются и сшивкой
    # не считаются. На металлизированной плате (boards.plated, сигнальная с
    # rev 4) слои сшивает любой выводной контакт GND.
    existing = [(pcbnew.ToMM(v.GetPosition().x), pcbnew.ToMM(v.GetPosition().y))
                for v in board.GetTracks() if v.GetClass() == "PCB_VIA" and v.GetNetname() == "/GND"]
    # У площадки центр — в вырезе термобарьера, не в заливке: к куску
    # заливки её относим по кольцу точек сразу за тепловым зазором.
    probe = {}
    for f in board.GetFootprints():
        for p in f.Pads():
            if (p.GetNetname() == "/GND" and p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH
                    and top_joins_layers(BOARD, f.GetFPID().GetUniStringLibId())):
                xy = (pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y))
                existing.append(xy)
                probe[xy] = pcbnew.ToMM(max(p.GetSize().x, p.GetSize().y)) / 2 + THERMAL_GAP + 0.4
    chosen = []

    def far_enough(x, y, d):
        return all(math.hypot(x - a, y - b) >= d for a, b in chosen + existing)

    # 0) переходы у заданных площадок GND (boards.py, ключ "gnd_vias_near":
    # (обозначение, площадка, сколько, предел мм от края площадки до центра
    # перехода)). Сигнальная rev 4, ревью L-1/L-3/L-8: у U3-6 (SMD, только
    # F.Cu) - не меньше двух в 3 мм, у развязки C27, C13, C22 - в 2 мм.
    # Кандидаты - сеткой 0,25 мм вокруг площадки, с теми же проверками ok().
    X0b, Y0b = pcbnew.ToMM(board.GetBoardEdgesBoundingBox().GetLeft()), pcbnew.ToMM(board.GetBoardEdgesBoundingBox().GetTop())
    pad_of = {f"{f.GetReference()}-{p.GetNumber()}": p for f in board.GetFootprints() for p in f.Pads()}
    for ref, num, count, lim in BOARDS[BOARD].get("gnd_vias_near", []):
        p = pad_of[f"{ref}-{num}"]
        px, py = pcbnew.ToMM(p.GetPosition().x), pcbnew.ToMM(p.GetPosition().y)
        hx, hy = pcbnew.ToMM(p.GetSize().x) / 2, pcbnew.ToMM(p.GetSize().y) / 2
        if p.GetShape() == pcbnew.PAD_SHAPE_CIRCLE:
            def edge(x, y, px=px, py=py, hx=hx):
                return max(math.hypot(x - px, y - py) - hx, 0.0)
        else:
            def edge(x, y, px=px, py=py, hx=hx, hy=hy):
                return math.hypot(max(abs(x - px) - hx, 0.0), max(abs(y - py) - hy, 0.0))
        local = sorted((edge(px + i * 0.25, py + j * 0.25), (px + i * 0.25, py + j * 0.25))
                       for i in range(-40, 41) for j in range(-40, 41))
        # Переход - вне площадки (медь-медь не меньше 0,25 мм) и вне корпуса
        # своей детали по слою F.Fab: 2026-11-28 переход у U3-6 стоял центром на
        # кромке SMD-площадки, под корпусом модуля (ok() это пропускает: заливка
        # GND покрывает сплошную площадку).
        fp = next(f for f in board.GetFootprints() if f.GetReference() == ref)
        fab = [g.GetBoundingBox() for g in fp.GraphicalItems()
               if g.GetLayer() == pcbnew.F_Fab and g.GetClass() not in ("PCB_TEXT", "PCB_FIELD")]
        if fab:
            fx0 = min(pcbnew.ToMM(r.GetLeft()) for r in fab); fx1 = max(pcbnew.ToMM(r.GetRight()) for r in fab)
            fy0 = min(pcbnew.ToMM(r.GetTop()) for r in fab); fy1 = max(pcbnew.ToMM(r.GetBottom()) for r in fab)

        def outside(x, y):
            if edge(x, y) < VIA_D / 2 + 0.25:
                return False
            if not fab or p.GetAttribute() != pcbnew.PAD_ATTRIB_SMD:
                return True             # корпус - только у SMD-модуля (U3), под дисковым C переход допустим
            dx = max(fx0 - x, 0.0, x - fx1)
            dy = max(fy0 - y, 0.0, y - fy1)
            return math.hypot(dx, dy) >= VIA_D / 2
        got = []
        for d, c in local:
            if d > lim or len(got) >= count:
                break
            if outside(*c) and ok(*c) and all(math.hypot(c[0] - a, c[1] - b) >= VIA_D + 0.5
                              for a, b in chosen + [g[1] for g in got]):
                got.append((d, c))
        chosen.extend(c for _d, c in got)
        print(f"переходы у {ref}-{num}: {len(got)} из {count} в пределах {lim} мм от края площадки"
              + (": " + ", ".join(f"{d:.2f} мм ({c[0] - X0b:.2f}; {c[1] - Y0b:.2f})" for d, c in got) if got else ""))

    # 0б) переход GND не дальше lim мм (центр-центр) от каждого сигнального
    # перехода - путь возвратного тока при смене слоя (boards.py, ключ
    # "gnd_near_signal_vias": lim; сигнальная rev 6, решение оператора
    # 2026-12-14 по layout_review R2). Уже есть GND-переход или выводная
    # площадка GND ближе lim - пропуск. Кандидаты - сеткой 0,25 мм, проверка ok().
    lim = BOARDS[BOARD].get("gnd_near_signal_vias")
    if lim:
        sig = [(pcbnew.ToMM(v.GetPosition().x), pcbnew.ToMM(v.GetPosition().y), v.GetNetname())
               for v in board.GetTracks() if v.GetClass() == "PCB_VIA" and v.GetNetname() != "/GND"]
        n_ok = n_add = 0
        miss = []
        for sx, sy, net in sig:
            if any(math.hypot(sx - a, sy - b) <= lim for a, b in chosen + existing):
                n_ok += 1
                continue
            steps = int(lim / 0.25)
            local = sorted((math.hypot(i * 0.25, j * 0.25), (sx + i * 0.25, sy + j * 0.25))
                           for i in range(-steps, steps + 1) for j in range(-steps, steps + 1))
            pick = next((c for d, c in local if d <= lim and ok(*c)
                         and all(math.hypot(c[0] - a, c[1] - b) >= VIA_D + 0.5 for a, b in chosen + existing)),
                        None)
            if pick:
                chosen.append(pick)
                n_add += 1
            else:
                miss.append(f"{net} ({sx - X0b:.2f}; {sy - Y0b:.2f})")
        print(f"сигнальных переходов: {len(sig)}; GND ближе {lim} мм уже было у {n_ok}, добавлено {n_add}"
              + (f"; места нет: {', '.join(miss)}" if miss else ""))

    # 1) каждый кусок заливки на каждом слое — не меньше двух переходов
    for fill in (f_fill, b_fill):
        for i in range(fill.OutlineCount()):
            inside = [c for c in cand if fill.Contains(pcbnew.VECTOR2I(mm(c[0]), mm(c[1])), i)]
            have = [p for p in chosen + existing if frag(fill, *p) == i]
            for c in inside:
                if len(have) >= 2:
                    break
                if all(math.hypot(c[0] - a, c[1] - b) >= 5.0 for a, b in have) and far_enough(*c, 3.0):
                    chosen.append(c)
                    have.append(c)

    # 2) сетка STITCH_MM по всей плате (и вдоль края — первый ряд в 3 мм от него)
    n_x, n_y = int(W // STITCH_MM) + 1, int(H // STITCH_MM) + 1
    for j in range(n_y + 1):
        for i in range(n_x + 1):
            gx = min(X0 + 3 + i * (W - 6) / n_x, X0 + W - 3)
            gy = min(Y0 + 3 + j * (H - 6) / n_y, Y0 + H - 3)
            near = sorted((math.hypot(c[0] - gx, c[1] - gy), c) for c in cand)
            for d, c in near:
                if d > STITCH_MM / 3:
                    break
                if far_enough(*c, STITCH_MM * 0.6):
                    chosen.append(c)
                    break
    # 3) Куски заливки, не связанные с основной землёй ни выводом, ни
    # переходом: переход туда, где под куском на другом слое - заливка,
    # уже связанная с основной. Сигнальная rev 4 (2026-11-27): выводы GND
    # вилки J3, зажатые между выводами без цепи и дорожками вдоль рядов,
    # оставались на кусках-островах обоих слоёв (DRC unconnected_items);
    # шаги 1-2 ставили переходы в такой остров, но под ним был другой остров.
    layers = (("F", f_fill), ("B", b_fill))

    def frags_at(fill, x, y, r):
        pts = [(x, y)] + [(x + r * math.cos(a * math.pi / 8), y + r * math.sin(a * math.pi / 8)) for a in range(16)]
        return {i for px, py in pts for i in range(fill.OutlineCount())
                if fill.Contains(pcbnew.VECTOR2I(mm(px), mm(py)), i)}

    joints = [(x, y, probe.get((x, y), VIA_D / 2 + 0.3)) for x, y in existing] + \
             [(x, y, VIA_D / 2 + 0.3) for x, y in chosen]

    def main_part():
        par = {}

        def find(a):
            par.setdefault(a, a)
            while par[a] != a:
                par[a] = par[par[a]]
                a = par[a]
            return a
        for x, y, r in joints:
            ks = [(n, i) for n, fill in layers for i in frags_at(fill, x, y, r)]
            for k in ks[1:]:
                par[find(ks[0])] = find(k)
        big = max(((n, i) for n, fill in layers for i in range(fill.OutlineCount())),
                  key=lambda k: dict(layers)[k[0]].Outline(k[1]).Area())
        return {(n, i) for n, fill in layers for i in range(fill.OutlineCount()) if find((n, i)) == find(big)}

    added = 0
    for _ in range(20):
        main = main_part()
        lone = [(n, i) for n, fill in layers for i in range(fill.OutlineCount()) if (n, i) not in main]
        progress = False
        for n, i in lone:
            fill, other = dict(layers)[n], dict(layers)["B" if n == "F" else "F"]
            box = fill.Outline(i).BBox()
            x0, y0 = pcbnew.ToMM(box.GetLeft()), pcbnew.ToMM(box.GetTop())
            pts = [(x0 + a * 0.5, y0 + c * 0.5) for a in range(int(pcbnew.ToMM(box.GetWidth()) / 0.5) + 1)
                   for c in range(int(pcbnew.ToMM(box.GetHeight()) / 0.5) + 1)]
            for x, y in pts:
                if not fill.Contains(pcbnew.VECTOR2I(mm(x), mm(y)), i) or not ok(x, y):
                    continue
                if not any(("B" if n == "F" else "F", j) in main for j in frags_at(other, x, y, 0.0)):
                    continue
                if not all(math.hypot(x - a, y - c) >= VIA_D + 0.5 for a, c in chosen + existing):
                    continue
                chosen.append((x, y))
                joints.append((x, y, VIA_D / 2 + 0.3))
                added += 1
                progress = True
                break
            if progress:
                break
        if not progress:
            break
    lone = [f"{n}.Cu#{i} {dict(layers)[n].Outline(i).Area() / 1e12:.0f} мм²"
            for n, i in sorted(set((n, i) for n, fill in layers for i in range(fill.OutlineCount())) - main_part())]
    print(f"переходов к островам заливки: {added}; не связаны с основной землёй: {', '.join(lone) or 'нет'}")

    # Отчёт: куски заливки, где переходов меньше двух (мелкие — некуда поставить)
    short = []
    for name, fill in (("F.Cu", f_fill), ("B.Cu", b_fill)):
        for i in range(fill.OutlineCount()):
            k = sum(1 for p in chosen + existing if frag(fill, *p) == i)
            if k < 2:
                area = fill.Outline(i).Area() / 1e12
                short.append(f"{name}#{i} {area:.0f} мм²: {k}")
    print("кусков заливки с < 2 переходами:", ", ".join(short) or "нет")
    return chosen


def main():
    # Прежние полигоны и переходы сшивки — текстом до загрузки: после
    # board.Remove следующий вызов pcbnew в этой сборке отдаёт SwigPyObject
    # (2026-10-08). Переход сшивки = переход GND, к которому не подходит ни
    # одна дорожка; переходы трассировки (с дорожками) остаются.
    import re
    from route_board import strip_top
    text = PCB.read_text(encoding="utf-8")
    ends = set(re.findall(r"\((?:start|end) ([-\d.]+ [-\d.]+)\)", text))

    def old(block):
        if block.startswith("(zone"):
            return True
        if block.startswith("(via") and '(net "/GND")' in block:
            at = re.search(r"\(at ([-\d.]+ [-\d.]+)\)", block)
            return at is not None and at.group(1) not in ends
        return False
    strip_top(PCB, old)
    board = pcbnew.LoadBoard(str(PCB))
    # До board.Add — после него объекты pcbnew в этой сборке «пустеют».
    solid = set(SOLID_PADS.get(BOARD, []))
    found = set()
    for f in board.GetFootprints():
        for p in f.Pads():
            if f"{f.GetReference()}-{p.GetNumber()}" in solid:
                p.SetLocalZoneConnection(pcbnew.ZONE_CONNECTION_FULL)
                found.add(f"{f.GetReference()}-{p.GetNumber()}")     # номер может повторяться (J2-SH x4)
    if solid - found:
        sys.exit(f"SOLID_PADS: нет таких площадок {sorted(solid - found)}")
    gnd = board.FindNet("/GND")
    # Односторонняя — полигон только на B.Cu; двусторонняя — на обоих слоях.
    layers = [pcbnew.B_Cu] if layers_of(BOARD) == 1 else [pcbnew.F_Cu, pcbnew.B_Cu]
    add_zones(board, gnd, layers)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())

    n = 0
    if len(layers) == 2:
        pts = stitch_points(board)
        for x, y in pts:
            v = pcbnew.PCB_VIA(board)
            v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
            v.SetViaType(pcbnew.VIATYPE_THROUGH)
            v.SetWidth(mm(VIA_D))
            v.SetDrill(mm(VIA_DRILL))
            v.SetNet(gnd)
            board.Add(v)
        n = len(pts)
    board.Save(str(PCB))
    print(f"{PCB}: полигоны GND, слоёв: {len(layers)}; переходов сшивки: {n} "
          f"(заливку перезаливает DRC с --refill-zones)")


if __name__ == "__main__":
    require_candidate()
    main()
