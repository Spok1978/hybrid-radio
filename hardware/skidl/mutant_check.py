"""Гейт Г4: проверка самих проверок мутантами.

Берёт текущий нетлист, вносит в его копию одну заведомую ошибку (мутант)
и убеждается, что pinout_parity.py или check_carrier.py её ловят. Мутант,
который проверки пропустили, означает дыру в манифесте или в гейте:
чинить гейт, а не плату.

Работает на уровне нетлиста, без трассировки - секунды.

    .venv/Scripts/python hardware/skidl/mutant_check.py [power|signal|all]
Выход 0 - исходный нетлист зелёный и все мутанты пойманы; 1 - иначе.

Списки мутантов - после решений оператора 2026-11-13 (профили
board-power.md и board-signal.md, раздел "Мутанты"). Меняются вместе с
манифестом gates/pin_manifest.csv.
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


def move_pin(ref, a, b):
    """Перенести цепь с вывода a на свободный (отсутствующий в нетлисте) вывод b."""
    def mutate(text):
        pat = re.compile(r'(\(ref "%s"\)\s*\(pin ")%s(")' % (re.escape(ref), re.escape(a)))
        assert not re.search(r'\(ref "%s"\)\s*\(pin "%s"' % (re.escape(ref), re.escape(b)), text), \
            f"мутант не применился: вывод {ref}.{b} занят"
        out, n = pat.subn(lambda m: m.group(1) + b + m.group(2), text)
        assert n == 1, f"мутант не применился: {ref} {a}->{b} ({n} замен)"
        return out
    return mutate


def renet_pin(ref, pin, net):
    """Пересадить вывод детали на другую цепь."""
    def mutate(text):
        node = re.compile(r'\s*\(node\s*\(ref "%s"\)\s*\(pin "%s"\)\s*\(pintype "[^"]*"\)\)'
                          % (re.escape(ref), re.escape(pin)))
        text, n = node.subn("", text)
        assert n == 1, f"мутант не применился: узлов {ref}.{pin} - {n}"
        head = re.search(r'\(name "%s"\)\s*\(class "[^"]*"\)' % re.escape(net), text)
        assert head, f"мутант не применился: нет цепи {net}"
        new = f'\n      (node (ref "{ref}") (pin "{pin}") (pintype "PASSIVE"))'
        return text[:head.end()] + new + text[head.end():]
    return mutate


def add_node(ref, pin, net):
    """Подключить к цепи net вывод pin детали ref, которого в нетлисте нет (был не подключен)."""
    def mutate(text):
        busy = re.search(r'\(ref "%s"\)\s*\(pin "%s"' % (re.escape(ref), re.escape(pin)), text)
        assert not busy, f"мутант не применился: вывод {ref}.{pin} уже подключен"
        head = re.search(r'\(name "%s"\)\s*\(class "[^"]*"\)' % re.escape(net), text)
        assert head, f"мутант не применился: нет цепи {net}"
        new = f'\n      (node (ref "{ref}") (pin "{pin}") (pintype "PASSIVE"))'
        return text[:head.end()] + new + text[head.end():]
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


def set_footprint(ref, fp):
    """Заменить посадочное место детали (в нетлисте - поле footprint)."""
    def mutate(text):
        pat = r'(\(comp\s*\(ref "%s"\).*?\(footprint ")([^"]*)(")' % re.escape(ref)
        out, n = re.subn(pat, lambda m: m.group(1) + fp + m.group(3), text, count=1, flags=re.S)
        assert n == 1, f"мутант не применился: у {ref} нет поля footprint"
        return out
    return mutate


MUTANTS = {
    "presets": [
        # (a) контакты J21 - ответная часть J7, база промптов п. 3А
        ("(a) контакты 1 и 2 разъёма J21 переставлены (GND и кнопка 1)", swap_pins("J21", "1", "2")),
        ("(a) контакты 5 и 6 разъёма J21 переставлены", swap_pins("J21", "5", "6")),
        ("(a) контакты 8 и 9 разъёма J21 переставлены", swap_pins("J21", "8", "9")),
        # (b) кнопка «повёрнута»: посадочное место KiCad с нумерацией через 12,5 мм
        ("(b) у SW3 посадочное место KiCad SW_PUSH-12mm (кнопка всегда нажата)",
         set_footprint("SW3", "Button_Switch_THT:SW_PUSH-12mm")),
        ("(b) выводы кнопки SW5 переставлены", swap_pins("SW5", "1", "2")),
        # (c) кнопки 1 и 2 переставлены
        ("(c) кнопка SW1 на линии BTN_P2", renet_pin("SW1", "1", "BTN_P2")),
        ("(c) кнопка SW2 на линии BTN_P1", renet_pin("SW2", "1", "BTN_P1")),
    ],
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
        # (a) контакты разъёмов базы промптов, п. 3А
        ("контакты 1 и 2 клеммника J15 переставлены", swap_pins("J15", "1", "2")),
        ("контакты 2 и 3 клеммника J15 переставлены", swap_pins("J15", "2", "3")),
        ("(f) контакты 3 и 4 клеммника J15 переставлены", swap_pins("J15", "3", "4")),
        ("контакты 1 и 3 клеммника J16 переставлены (L и R)", swap_pins("J16", "1", "3")),
        ("контакты 1 и 2 клеммника J16 переставлены", swap_pins("J16", "1", "2")),
        ("(h) контакты 1 и 2 разъёма J7 переставлены (GND и кнопка 1)", swap_pins("J7", "1", "2")),
        ("(h) контакты 5 и 6 разъёма J7 переставлены", swap_pins("J7", "5", "6")),
        ("(h) контакты 8 и 9 разъёма J7 переставлены", swap_pins("J7", "8", "9")),
        ("контакты 1 и 2 клеммника антенны J4 переставлены", swap_pins("J4", "1", "2")),
        ("контакты 1 и 3 площадок энкодера J9 переставлены (A и B)", swap_pins("J9", "1", "3")),
        ("контакты 3 и 4 площадок энкодера J10 переставлены", swap_pins("J10", "3", "4")),
        ("контакты 1 и 2 площадок кнопки MODE J12 переставлены", swap_pins("J12", "1", "2")),
        ("контакты 4 и 5 разъёма резерва J8 переставлены", swap_pins("J8", "4", "5")),
        # (b) поляризованные детали
        ("(d) электролит C10 перевёрнут", swap_pins("C10", "1", "2")),
        ("электролит C11 перевёрнут", swap_pins("C11", "1", "2")),
        ("(i) электролит C28 перевёрнут", swap_pins("C28", "1", "2")),
        ("(k) диод D6 перевёрнут", swap_pins("D6", "1", "2")),
        ("коллектор и эмиттер Q2 переставлены", swap_pins("Q2", "1", "3")),
        # мутанты профиля
        ("(c) DIN и BCK на ЦАП U4 переставлены", swap_pins("U4", "4", "5")),
        ("(e) SDA и SCL на гребёнке J3 переставлены", swap_pins("J3", "4", "6")),
        ("(g) выводы 1 и 2 подстроечника RV1 переставлены", swap_pins("RV1", "1", "2")),
        # реле G6K-2F-Y: катушка 1 (+) / 8 (-); группа 1: общий 3, NC 2, NO 4; группа 2: общий 6, NC 7, NO 5
        ("(j) выводы 2 и 4 реле K1 переставлены (NC и NO, группа L)", swap_pins("K1", "2", "4")),
        ("выводы 5 и 7 реле K1 переставлены (NO и NC, группа R)", swap_pins("K1", "5", "7")),
        ("выводы 2 и 3 реле K1 переставлены (NC и общий, группа L)", swap_pins("K1", "2", "3")),
        ("катушка K1 перевёрнута (выводы 1 и 8)", swap_pins("K1", "1", "8")),
        ("(l) катушка K2 перевёрнута (выводы 1 и 8)", swap_pins("K2", "1", "8")),
        ("выводы 3 и 4 реле K2 переставлены (общий и NO, группа L)", swap_pins("K2", "3", "4")),
        ("вывод 2 реле K2 (NC, должен быть не подключен) посажен на GND", add_node("K2", "2", "GND")),
        ("(m) диод D7 перевёрнут", swap_pins("D7", "1", "2")),
        ("коллектор и эмиттер Q3 переставлены", swap_pins("Q3", "1", "3")),
        ("(n) выводы 1 (RESET) и 5 (SENSE) супервизора U6 переставлены", swap_pins("U6", "1", "5")),
        ("выводы 2 (GND) и 6 (VDD) супервизора U6 переставлены", swap_pins("U6", "2", "6")),
        ("вывод 3 (MR) супервизора U6 посажен на GND", add_node("U6", "3", "GND")),
        ("(o) PWR_OK уведён с J3-12 на свободный J3-11 (GPIO5)", move_pin("J3", "12", "11")),
        ("MUTE_DRV перенесён с GPA7 на GPA6 расширителя U5 (пресет 7 и MUTE)", swap_pins("U5", "29", "30")),
        ("номиналы R25 и R26 (база Q2) поменяны", swap_values("R25", "R26")),
        ("номиналы R27 и R28 делителя ЦАП поменяны", swap_values("R27", "R28")),
        ("LOUT и ROUT тюнера U3 переставлены", swap_pins("U3", "7", "8")),
        ("BCK перенесён на соседний контакт J3", swap_pins("J3", "35", "33")),
        ("XSMT перенесён на свободный J3-11 (GPIO5)", move_pin("J3", "32", "11")),
        ("rev 6: I2S DIN и LRCK на J3 переставлены обратно (37 и 39)", swap_pins("J3", "37", "39")),
        ("rev 6: SPARE_GPIO50 уведён с J3-34 на свободный J3-11 (GPIO5)", move_pin("J3", "34", "11")),
        ("rev 6: контакты 1 и 2 разъёма резерва J8 переставлены", swap_pins("J8", "1", "2")),
        ("rev 6: номиналы R8 (22k) и R14 (10k) поменяны", swap_values("R8", "R14")),
        ("пресет 8 и MODE на расширителе U5 переставлены", swap_pins("U5", "13", "14")),
        ("XSMT и A3V3 модуля ЦАП U4 переставлены", move_pin("U4", "13", "11")),
        ("выход реле с GPB7 перенесён на GPB6 расширителя U5", move_pin("U5", "20", "19")),
        ("выводы резистора фильтра R23 переставлены", swap_pins("R23", "1", "2")),
        ("выводы бусины FB2 переставлены", swap_pins("FB2", "1", "2")),
        ("питание тюнера взято до фильтра: U3.5 на +3V3_FM", renet_pin("U3", "5", "+3V3_FM")),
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
