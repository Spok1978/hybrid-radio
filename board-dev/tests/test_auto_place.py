"""Проверка правил перестановки без трассировки: python board-dev/tests/test_auto_place.py <временная папка>"""
import re, sys, random, math
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(ROOT / "hardware/skidl"))
import auto_place as ap
W = Path(sys.argv[1]); (W / "logs").mkdir(parents=True, exist_ok=True); bad = 0
def ok(name, cond, info=""):
    global bad
    bad += not cond; print(("верно    " if cond else "НЕВЕРНО  ") + name, "" if cond else info)
def load(b): return ap.Layout(ap.dump(ROOT / f"hardware/kicad/{b}/{b}.kicad_pcb", W, b), b)
for b in ("signal", "power", "presets"):
    l = load(b)
    ok(f"{b}: разъёмы, кнопки, крепёж, подстроечники, точки закреплены", not [r for r in l.free if re.match(r"(J|SW|H|RV|TP)\d", r)])
    ok(f"{b}: место каждой свободной детали законно само", not (x := [r for r in l.free if not l.legal({r: l.pose[r]}) and min(l.boxes[r][0] - l.edge[0], l.edge[2] - l.boxes[r][2]) > 9 and not any(ap.gap(l.boxes[r], y) < 0 for o, y in l.boxes.items() if o != r)]), x)
    ok(f"{b}: габариты совпали с платой", all(max(abs(u - v) for u, v in zip(l.box(r), p["box"])) < 0.01 for r, p in l.parts.items()))
    ok(f"{b}: площадки совпали с платой", all(math.hypot(x - q[2], y - q[3]) < 0.01 for r, p in l.parts.items() for (_n, _m, x, y, _r), q in zip(l.pads(r), p["pads"])))
    if not l.free: continue
    r = l.free[0]; o = next(x for x in l.parts if x.startswith("J")); q = l.pose[o]
    ok(f"{b}: на разъём встать нельзя", not l.legal({r: (q[0], q[1], 0)}))
    ok(f"{b}: за край нельзя", not l.legal({r: (l.edge[0] - 5, l.edge[1] + 20, 0)}))
    ok(f"{b}: в угол с отверстием нельзя", not l.legal({r: (l.edge[0] + 4, l.edge[1] + 4, 0)}))
    rnd = random.Random(1); n = near = 0
    for _ in range(4000):           # независимый пересчёт правил на случайных местах
        r = rnd.choice(l.free); mv = {r: (rnd.uniform(l.edge[0], l.edge[2]), rnd.uniform(l.edge[1], l.edge[3]), rnd.choice((0, 90, 180, 270)))}
        if l.legal(mv):
            n += 1; x = l.box(r, mv[r])
            near += any(ap.gap(x, y) < min(1.49, ap.gap(l.boxes[r], y) - 1e-6) for k, y in l.boxes.items() if k != r)
    ok(f"{b}: не ближе 1,5 мм к соседям, а где уже теснее - не теснее нынешнего ({n} законных мест из 4000)", near == 0 and n > 0, near)
    for c, (net, ic, lim) in l.power.items():
        far = {c: (l.pose[c][0] + (40 if l.pose[c][0] < (l.edge[0] + l.edge[2]) / 2 else -40), l.pose[c][1], l.pose[c][2])}
        if l.reach(c, ic, net, far[c]) <= lim or l.legal(far): ok(f"{b}: развязка {c} от {ic} не отходит дальше {lim:.1f} мм", False)
l = load("signal"); x = l.pose["R14"]
ok("signal: R14 дальше 15 мм от U4-13 нельзя", not any(l.legal({"R14": (x[0] - d, x[1], x[2])}) for d in range(12, 30)))
v = ap.variants(l, l.free[:3], [], set()); ok("варианты законны и не трогают закреплённые", v and all(l.legal(m) and not m.keys() & l.pinned.keys() for _c, _k, m in v))
key = frozenset((k, *p) for k, p in v[0][2].items()); ok("отброшенный вариант второй раз не предлагается", all(m != v[0][2] for _c, _k, m in ap.variants(l, l.free[:3], [], {key})))
print("неверно", bad); sys.exit(bool(bad))
