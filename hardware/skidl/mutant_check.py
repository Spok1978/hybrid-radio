"""Гейт Г4: проверка самих проверок мутантами.

Берёт текущий нетлист, вносит в его копию одну заведомую ошибку (мутант)
и убеждается, что pinout_parity.py или check_carrier.py её ловят. Мутант,
который проверки пропустили, означает дыру в манифесте или в гейте:
чинить гейт, а не плату.

Работает на уровне нетлиста, без трассировки - секунды.

    .venv/Scripts/python hardware/skidl/mutant_check.py [power|signal|all]
Выход 0 - исходный нетлист зелёный и все мутанты пойманы; 1 - иначе.

Список мутантов платы питания - после решений оператора 2026-11-13
(профиль board-power.md, раздел "Мутанты"); сигнальной - до них. Меняется
вместе с манифестом gates/pin_manifest.csv.
"""

import contextlib
import io
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import check_carrier  # noqa: E402
import pinout_parity  # noqa: E402


def swap_pins(ref, a, b):
    """Переставить цепи на выводах a и b детали ref."""
    def mutate(text):
        pat = re.compile(r'(\(ref "%s"\)\s*\(pin ")(%s|%s)(")' % (re.escape(ref), re.escape(a), re.escape(b)))
        out, n = pat.subn(lambda m: m.group(1) + (b if m.group(2) == a else a) + m.group(3), text)
        assert n >= 2, f"мутант не применился: {ref} {a}<->{b} ({n} замен)"
        return out
    return mutate


def swap_values(ref1, ref2):
    """Поменять номиналы двух деталей."""
    def mutate(text):
        pat = r'(\(ref "%s"\)\s*\(value ")([^"]*)(")'
        v1 = re.search(pat % re.escape(ref1), text).group(2)
        v2 = re.search(pat % re.escape(ref2), text).group(2)
        assert v1 != v2, f"мутант пустой: у {ref1} и {ref2} один номинал"
        text = re.sub(pat % re.escape(ref1), lambda m: m.group(1) + v2 + m.group(3), text, count=1)
        return re.sub(pat % re.escape(ref2), lambda m: m.group(1) + v1 + m.group(3), text, count=1)
    return mutate


MUTANTS = {
    "power": [
        ("контакты 1 и 2 клеммника J14 переставлены", swap_pins("J14", "1", "2")),
        ("контакты 2 и 3 клеммника J14 переставлены", swap_pins("J14", "2", "3")),
        ("контакты 3 и 4 клеммника J14 переставлены", swap_pins("J14", "3", "4")),
        ("контакты 1 и 2 клеммника J13 переставлены", swap_pins("J13", "1", "2")),
        ("контакты 1 и 2 клеммника J1 переставлены", swap_pins("J1", "1", "2")),
        ("контакты 1 и 2 клеммника J18 переставлены", swap_pins("J18", "1", "2")),
        ("контакты 1 и 2 клеммника J19 переставлены", swap_pins("J19", "1", "2")),
        ("контакты 1 и 2 клеммника J20 переставлены", swap_pins("J20", "1", "2")),
        ("электролит C1 перевёрнут", swap_pins("C1", "1", "2")),
        ("электролит C4 перевёрнут", swap_pins("C4", "1", "2")),
        ("электролит C6 перевёрнут", swap_pins("C6", "1", "2")),
        ("электролит C8 перевёрнут", swap_pins("C8", "1", "2")),
        ("VIN и VOUT стабилизатора U2 переставлены", swap_pins("U2", "2", "3")),
        ("светодиод D5 перевёрнут", swap_pins("D5", "1", "2")),
        ("TVS D2 перевёрнут", swap_pins("D2", "1", "2")),
        ("стабилитрон D1 перевёрнут", swap_pins("D1", "1", "2")),
        ("сток и исток Q1 переставлены", swap_pins("Q1", "2", "3")),
        ("номиналы R2 и R3 делителя PWR_SENSE поменяны", swap_values("R2", "R3")),
        ("вход и выход модуля U1 переставлены", swap_pins("U1", "1", "3")),
        ("светодиод D3 перевёрнут", swap_pins("D3", "1", "2")),
    ],
    "signal": [
        ("контакты 1 и 3 клеммника J15 переставлены", swap_pins("J15", "1", "3")),
        ("электролит C10 перевёрнут", swap_pins("C10", "1", "2")),
        ("DIN и BCK на ЦАП U4 переставлены", swap_pins("U4", "4", "5")),
        ("LOUT и ROUT тюнера U3 переставлены", swap_pins("U3", "7", "8")),
        ("SDA и SCL на гребёнке J3 переставлены", swap_pins("J3", "4", "6")),
        ("BCK перенесён на соседний контакт J3", swap_pins("J3", "35", "33")),
        ("выводы 1 и 2 подстроечника RV1 переставлены", swap_pins("RV1", "1", "2")),
        ("пресет 8 и MODE на расширителе U5 переставлены", swap_pins("U5", "13", "14")),
    ],
}


def gates_red(netlist, board):
    """Имена гейтов, которые покраснели на этом нетлисте."""
    red = []
    _checked, errors = pinout_parity.check(netlist, board)
    if errors:
        red.append("pinout_parity")
    check_carrier.NETLIST = Path(netlist)
    # check_carrier.main() вызывает sys.stdout.reconfigure - нужен настоящий текстовый поток
    with contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
        if check_carrier.main() != 0:
            red.append("check_carrier")
    return red


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    board = argv[0] if argv else "all"
    boards = list(MUTANTS) if board == "all" else [board]
    if any(b not in MUTANTS for b in boards):
        print(f"для платы {board!r} мутантов нет; есть: {', '.join(MUTANTS)}, all")
        return 2
    source = Path(check_carrier.NETLIST)
    original = source.read_text(encoding="utf-8")
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "mutant.net"
        for b in boards:
            base = gates_red(source, b)
            print(f"плата {b}: исходный нетлист - {'КРАСНЫЙ: ' + ', '.join(base) if base else 'зелёный'}")
            if base:
                failed += 1
                continue
            for name, mutate in MUTANTS[b]:
                work.write_text(mutate(original), encoding="utf-8")
                red = gates_red(work, b)
                print(f"  {'пойман ' if red else 'ПРОПУЩЕН'} {name}" + (f" -> {', '.join(red)}" if red else ""))
                failed += not red
    check_carrier.NETLIST = source
    total = sum(len(MUTANTS[b]) for b in boards)
    print(f"мутантов: {total}, не поймано или красный исходник: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
