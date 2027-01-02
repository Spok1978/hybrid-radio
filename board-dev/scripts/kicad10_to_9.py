"""Плата KiCad 10 (формат 20260206) -> формат KiCad 9 (20241229) для импорта
туда, где KiCad 10 не читают (EasyEDA Pro: «supports importing files from
KiCad versions below 10.0», prodocs.easyeda.com/en/import-export/import-kicad/).

    python -X utf8 kicad10_to_9.py вход.kicad_pcb выход.kicad_pcb

KiCad «сохранить в старой версии» не умеет (kicad-cli pcb: только upgrade).
Что меняется - по истории формата pcb_io_kicad_sexpr.h (gitlab.com/kicad/code/
kicad, master, прочитано 2026-11-22) и по образцам формата 20241229 из
демо-проектов KiCad 10.0.6 (share/kicad/demos, 15 плат):
- 20251028 «Stop writing netcodes»: возвращается таблица (net N "имя") после
  (setup ...); площадка - (net N "имя"), дорожка/дуга/переход - (net N),
  зона - (net N) + (net_name "имя");
- 20250228 «ipc-4761 via protection»: (tenting (front yes) (back yes)) ->
  (tenting front back); (covering/plugging/capping/filling) удаляются, если в
  них только «no» (иначе - остановка: в KiCad 9 такой защиты нет);
- 20250324 «Jumper pads»: (duplicate_pad_numbers_are_jumpers no) удаляется;
  «yes» - остановка (в KiCad 9 площадки-дубли не замкнуты внутри детали);
- остальные элементы, которых нет ни в одной плате KiCad 9 из образца, -
  остановка с их списком (проверка tokdiff ниже), а не молчаливый пропуск.
Проверка результата: открыть выход kicad-cli 10 (читает старые форматы) и
сравнить DRC и цепи площадок с исходной платой - см. отчёт сессии.
"""

import glob
import os
import re
import sys
from collections import Counter

V10, V9 = "20260206", "20241229"


def pairs(text):
    out, stack = Counter(), []
    for m in re.finditer(r'"(?:\\.|[^"\\])*"|\(([^\s()"]+)|\)', text):
        t = m.group(0)
        if t.startswith("("):
            out[(stack[-1] if stack else "-", m.group(1))] += 1
            stack.append(m.group(1))
        elif t == ")":
            stack.pop()
    return out


def v9_sample():
    demos = os.path.join(os.environ["LOCALAPPDATA"], "Programs/KiCad/10.0/share/kicad/demos")
    seen = Counter()
    for f in glob.glob(demos + "/**/*.kicad_pcb", recursive=True):
        with open(f, encoding="utf-8") as fh:
            t = fh.read()
        if f"(version {V9})" in t[:200]:
            seen.update(pairs(t))
    return seen


def main(src, dst):
    sys.stdout.reconfigure(encoding="utf-8")
    t = open(src, encoding="utf-8").read().replace("\r\n", "\n")
    if f"(version {V10})" not in t[:200]:
        sys.exit(f"ожидался формат {V10}")
    t = t.replace(f"(version {V10})", f"(version {V9})", 1)
    t = t.replace('(generator_version "10.0")', '(generator_version "9.0")', 1)

    # tenting / защита переходов
    m = re.search(r"\n\t\t\(tenting\n\t\t\t\(front (yes|no)\)\n\t\t\t\(back (yes|no)\)\n\t\t\)", t)
    if m:
        sides = " ".join(s for s, v in (("front", m.group(1)), ("back", m.group(2))) if v == "yes")
        t = t[:m.start()] + f"\n\t\t(tenting {sides})".rstrip() + t[m.end():]
    for key in ("covering", "plugging"):
        m = re.search(r"\n\t\t\(%s\n\t\t\t\(front (yes|no)\)\n\t\t\t\(back (yes|no)\)\n\t\t\)" % key, t)
        if m:
            if "yes" in m.groups():
                sys.exit(f"setup: {key} включён - в KiCad 9 этого нет")
            t = t[:m.start()] + t[m.end():]
    for key in ("capping", "filling"):
        if re.search(r"\n\t\t\(%s yes\)" % key, t):
            sys.exit(f"setup: {key} включён - в KiCad 9 этого нет")
        t = re.sub(r"\n\t\t\(%s no\)" % key, "", t)

    # перемычки площадок
    if "(duplicate_pad_numbers_are_jumpers yes)" in t:
        sys.exit("есть посадочные места с duplicate_pad_numbers_are_jumpers yes - в KiCad 9 их нет")
    t = re.sub(r"\n\t+\(duplicate_pad_numbers_are_jumpers no\)", "", t)

    # номера цепей
    names = []
    for n in re.findall(r'\(net "((?:\\.|[^"\\])*)"\)', t):
        if n not in names:
            names.append(n)
    code = {n: i + 1 for i, n in enumerate(sorted(names))}
    lines = t.split("\n")
    out, ctx = [], []                  # ctx - стек заголовков блоков по отступу
    for ln in lines:
        m = re.match(r"^(\t*)\((\S+)", ln)
        if m:
            depth = len(m.group(1))
            ctx = ctx[:depth] + [m.group(2)]
        nm = re.match(r'^(\t*)\(net "((?:\\.|[^"\\])*)"\)$', ln)
        if nm:
            ind, name = nm.group(1), nm.group(2)
            parent = ctx[len(ind) - 1] if len(ind) >= 1 else ""
            k = code[name]
            if parent == "pad":
                ln = f'{ind}(net {k} "{name}")'
            elif parent == "zone":
                ln = f'{ind}(net {k})\n{ind}(net_name "{name}")'
            elif parent in ("segment", "arc", "via"):
                ln = f"{ind}(net {k})"
            else:
                sys.exit(f"(net \"{name}\") в неизвестном блоке {parent!r}")
        out.append(ln)
    t = "\n".join(out)
    if re.search(r'\(net "', t):
        sys.exit("остались (net \"...\") не на отдельной строке - разобрать вручную")
    table = '\t(net 0 "")\n' + "".join(f'\t(net {code[n]} "{n}")\n' for n in sorted(names))
    m = re.search(r"\n\t\(setup\n", t)
    end = t.index("\n\t)\n", m.end()) + len("\n\t)\n")
    t = t[:end] + table + t[end:]

    # всё ли теперь есть в KiCad 9
    extra = sorted(set(pairs(t)) - set(v9_sample()))
    if extra:
        sys.exit("элементы, которых нет в платах KiCad 9 из образца: " + ", ".join(f"{p}/{h}" for p, h in extra))
    open(dst, "w", encoding="utf-8", newline="\n").write(t)
    print(f"{dst}: формат {V9}, цепей {len(names)} (+ net 0)")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
