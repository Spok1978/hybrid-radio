"""Постобработка разводки после route_krt.py: два детерминированных шага, без
новой трассировки (решение оператора 2026-12-14, сигнальная rev 6, фаза 8в).

1. Висящие отрезки: у отрезка конец, к которому не подходит ничего своей цепи
   на том же слое (конец или середина другого отрезка, переход, площадка,
   залитая зона), - отрезок удаляется; повторяется, пока такие есть. Такой
   отрезок соединения не несёт: удаление связность не меняет.
   Rev 6, попытка 2: выход krt_stubs U3-2 (I2C_SCL, F.Cu, 2,0 мм) роутер
   не использовал - DRC track_dangling, layout_review R3. Заданные отводы
   земли (krt_fans, /GND) не трогаются: их конец - в будущей заливке.
2. Конец на краю своей площадки: конец не внутри площадки (HitTest 0), но
   в пределах EDGE_TOL от неё - добавляется отрезок той же ширины и слоя до
   центра площадки. Rev 6: +3V3_ESP у R16-2 (расстояние до центра = радиус
   площадки 0,8 мм), layout_review R3.
3. Teardrop (boards.py, ключ "teardrops": True; решение оператора 2026-12-14
   «Ставить»): у всех площадок и переходов включается признак teardrop с
   параметрами KiCad по умолчанию. Сами капли KiCad строит при перезаливке
   зон (GUI, kicad-cli ... --check-zones / --refill-zones). Проверено
   2026-12-14 на копии сигнальной rev 6: export gerbers --check-zones, F.Cu -
   областей G36 21 без признака и 221 с ним; DRC --refill-zones без новых
   нарушений.

Запускать питоном KiCad после route_krt.py и до add_gnd_zone.py:
    "%LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe" hardware/skidl/route_fix.py signal
"""

import math
import sys
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
from boards import BOARDS  # noqa: E402
from candidate import require_candidate  # noqa: E402

BOARD = sys.argv[1] if len(sys.argv) > 1 else "signal"
PCB = Path(__file__).resolve().parents[1] / "kicad" / BOARD / f"{BOARD}.kicad_pcb"
X0, Y0 = 50.0, 50.0  # левый верхний угол контура (make_board.py)
EDGE_TOL = 0.02     # мм: конец «на краю» площадки
SAME = 0.001        # мм: совпадение точек

mm, fmm = pcbnew.ToMM, pcbnew.FromMM


def pt(v):
    return (mm(v.x), mm(v.y))


def main():
    # Сначала всё считается по снимку в питоне, потом одно board.Add на
    # каждый новый отрезок и сохранение, удаление - текстом (strip_top по uuid):
    # после board.Remove / board.Add объекты pcbnew в этой сборке «пустеют»
    # (add_gnd_zone.py, 2026-10-08; здесь - 2026-12-14).
    from route_board import strip_top
    board = pcbnew.LoadBoard(str(PCB))
    pads = [(f.GetReference(), p) for f in board.GetFootprints() for p in f.Pads()]
    zones = [z for z in board.Zones() if not z.GetIsRuleArea()]
    segs = [dict(obj=t, uuid=t.m_Uuid.AsString(), net=t.GetNetCode(), name=t.GetNetname(),
                 lay=t.GetLayer(), lname=t.GetLayerName(), a=pt(t.GetStart()), b=pt(t.GetEnd()),
                 w=t.GetWidth(), arc=t.GetClass() == "PCB_ARC", ln=mm(t.GetLength()))
            for t in board.GetTracks() if t.GetClass() in ("PCB_TRACK", "PCB_ARC")]
    vias = [(t.GetNetCode(), mm(t.GetPosition().x), mm(t.GetPosition().y), mm(t.GetWidth(pcbnew.F_Cu)) / 2)
            for t in board.GetTracks() if t.GetClass() == "PCB_VIA"]

    def vec(x, y):
        return pcbnew.VECTOR2I(fmm(x), fmm(y))

    fixed = {}      # (слой, цепь, точка) -> касание вне отрезков (площадка, переход, зона)

    def other(s, x, y):
        k = (s["lay"], s["net"], round(x, 4), round(y, 4))
        if k not in fixed:
            v = vec(x, y)
            # Допуск EDGE_TOL: route.py кладёт концы ровно на край площадки или
            # перехода (2026-12-14: +3V3_ESP у R16-2, ENC2_SW у перехода (77,9; 68,5)) -
            # KiCad считает их соединёнными; без допуска первый прогон снял 7
            # рабочих отрезков цепочкой.
            fixed[k] = (any(n == s["net"] and math.hypot(x - vx, y - vy) <= r + EDGE_TOL
                            for n, vx, vy, r in vias)
                        or any(p.GetNetCode() == s["net"] and p.IsOnLayer(s["lay"])
                               and p.HitTest(v, fmm(EDGE_TOL))
                               for _r, p in pads)
                        or any(z.GetNetCode() == s["net"] and z.IsOnLayer(s["lay"])
                               and z.GetFilledPolysList(s["lay"]).Contains(v) for z in zones))
        return fixed[k]

    def touched(s, x, y, alive):
        for o in alive:
            if o is s or o["net"] != s["net"] or o["lay"] != s["lay"]:
                continue
            if any(math.hypot(x - a, y - b) < SAME for a, b in (o["a"], o["b"])):
                return True
            if o["obj"].HitTest(vec(x, y), 0):
                return True
        return other(s, x, y)

    # Отводы земли из krt_fans кончаются в будущей заливке, её на этом шаге ещё нет:
    # раньше шаг снимал их как висящие (15 отрезков сигнальной платы, 2027-01-02),
    # и J3-13, J3-19, J10-2 оставались без спиц - DRC starved_thermal
    planned = {(net, lay, frozenset(((round(X0 + xa, 2), round(Y0 + ya, 2)), (round(X0 + xb, 2), round(Y0 + yb, 2)))))
               for net, lay, pts, *_w in BOARDS[BOARD].get("krt_fans", []) if net == "/GND"
               for (xa, ya), (xb, yb) in zip(pts, pts[1:])}

    def keep(s):
        return (s["name"], s["lname"], frozenset((round(x, 2), round(y, 2)) for x, y in (s["a"], s["b"]))) in planned

    alive, removed = list(segs), []
    while True:
        dead = [s for s in alive if not keep(s)
                and (not touched(s, *s["a"], alive) or not touched(s, *s["b"], alive))]
        if not dead:
            break
        removed += dead
        alive = [s for s in alive if s not in dead]

    new = []
    for s in alive:
        if s["arc"]:
            continue
        for x, y in (s["a"], s["b"]):
            v = vec(x, y)
            for ref, p in pads:
                if (p.GetNetCode() == s["net"] and p.IsOnLayer(s["lay"])
                        and not p.HitTest(v, 0) and p.HitTest(v, fmm(EDGE_TOL))):
                    new.append((s, (x, y), f"{ref}-{p.GetNumber()}", pt(p.GetPosition()), p.GetNet()))

    print(f"висящих отрезков удалено: {len(removed)}")
    for s in removed:
        print(f"  - {s['name']} {s['lname']} {s['a']}->{s['b']} {s['ln']:.2f} мм")
    print(f"концов на краю площадки дотянуто до центра: {len(new)}")
    for s, (x, y), pad, c, _n in new:
        print(f"  + {s['name']} {s['lname']} {(x, y)} -> центр {pad} {c}")
    td = 0
    if BOARDS[BOARD].get("teardrops"):
        for _r, p in pads:
            p.SetTeardropsEnabled(True)
            td += 1
        for t in board.GetTracks():
            if t.GetClass() == "PCB_VIA":
                t.SetTeardropsEnabled(True)
                td += 1
    print(f"признак teardrop включён у площадок и переходов: {td}")
    plan = [(vec(x, y), vec(*c), s["w"], s["lay"], net) for s, (x, y), _p, c, net in new]
    for a, b, w, lay, net in plan:
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(a)
        t.SetEnd(b)
        t.SetWidth(w)
        t.SetLayer(lay)
        t.SetNet(net)
        board.Add(t)
    board.Save(str(PCB))
    raw = PCB.read_bytes()
    if b"\r\n" in raw:
        PCB.write_bytes(raw.replace(b"\r\n", b"\n"))
    gone = {s["uuid"] for s in removed}
    if gone:
        strip_top(PCB, lambda block: block.startswith(("(segment", "(arc"))
                  and any(f'(uuid "{u}")' in block for u in gone))
        raw = PCB.read_bytes()      # strip_top пишет write_text - на Windows CRLF
        if b"\r\n" in raw:
            PCB.write_bytes(raw.replace(b"\r\n", b"\n"))


if __name__ == "__main__":
    require_candidate()
    main()
