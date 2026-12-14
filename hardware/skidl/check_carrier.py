"""Сверка нетлиста платы-носителя с прошивкой и с распиновкой платы P4.

Три независимых источника должны сойтись:
  1. firmware/main/board_pins.h — какой GPIO прошивка ждёт для сигнала;
  2. таблица 40PIN Waveshare (docs/33, §2) — на каком контакте J3 этот GPIO;
  3. hardware/kicad/Hybryd Radio.net — какая цепь нашей платы на этом контакте.

Плюс проверки, которые ERC не делает: кто на каких шинах питания,
и что запрещённые контакты J3 свободны.

Запуск: .venv/Scripts/python hardware/skidl/check_carrier.py
Выход 0 — всё сошлось, 1 — есть расхождения.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NETLIST = ROOT / "hardware/kicad/Hybryd Radio.net"
BOARD_PINS = ROOT / "firmware/main/board_pins.h"

# Контакт J3 -> сигнал платы P4. docs.waveshare.com/ESP32-P4-WIFI6-Touch-LCD-5,
# таблица 40PIN; совпадает со схемой Waveshare и шелкографией (docs/33, §2).
WAVESHARE_J3 = {
    1: "5V", 2: "3V3", 3: "5V", 4: "GPIO7", 5: "GND", 6: "GPIO8", 7: "GPIO37",
    8: "GPIO2", 9: "GPIO38", 10: "GND", 11: "GPIO5", 12: "GPIO3", 13: "GND",
    14: "GPIO4", 15: "GPIO21", 16: "GPIO28", 17: "GPIO22", 18: "3V3", 19: "GND",
    20: "GPIO29", 21: "GPIO24", 22: "GPIO30", 23: "GPIO25", 24: "GPIO31",
    25: "USBD_N", 26: "GND", 27: "USBD_P", 28: "GPIO34", 29: "GND", 30: "GPIO35",
    31: "GPIO32", 32: "GPIO49", 33: "GND", 34: "GPIO50", 35: "GPIO46",
    36: "GPIO51", 37: "GPIO47", 38: "GPIO52", 39: "GPIO48", 40: "GND",
}

# Макрос прошивки -> цепь нашей платы, которая должна на нём оказаться.
FIRMWARE_TO_NET = {
    "PIN_I2C_SDA": "I2C_SDA", "PIN_I2C_SCL": "I2C_SCL",
    "PIN_I2S_BCK": "I2S_BCK", "PIN_I2S_LRCK": "I2S_LRCK", "PIN_I2S_DIN": "I2S_DIN",
    # GPIO49 с 2026-11-13 - вывод XSMT ЦАП (линии отключения у модуля усилителя
    # нет). Макрос в board_pins.h пока зовётся PIN_AMP_SD - вопрос оператору.
    "PIN_AMP_SD": "DAC_XSMT",
    # Признак 12 В на GPIO3 (J3-12) с rev 5 сигнальной платы (решение оператора
    # 2026-11-28): цепь PWR_OK - PWR_SENSE через R38 0 Ом или RESET супервизора U6.
    "PIN_PWR_SENSE": "PWR_OK",
    "PIN_ENC1_A": "ENC1_A", "PIN_ENC1_B": "ENC1_B", "PIN_ENC1_BTN": "ENC1_SW",
    "PIN_ENC2_A": "ENC2_A", "PIN_ENC2_B": "ENC2_B", "PIN_ENC2_BTN": "ENC2_SW",
}
# Макросы прошивки без своей цепи на плате: (макрос, почему). Проверка печатает
# их строкой SKIP и не падает. Кнопка питания снята с платы решением оператора
# 2026-11-28 (J11 и BTN_PWR убраны, выключатель 12 В - J18 на плате питания);
# макрос в board_pins.h оставлен до переделки прошивки и равен PIN_PWR_SENSE.
NO_NET = {"PIN_POWER_BUTTON": "J11/BTN_PWR сняты 2026-11-28; макрос делит GPIO с PIN_PWR_SENSE"}
# В прошивке этих макросов ещё нет — назначения из docs/30 (вариант 1).
DOC_ONLY = {"GPIO32": "EXP_INT"}

# 11 (GPIO5): с rev 6 не подключается - резерв J8 перенесён на GPIO50 (J3-34),
# решение оператора 2026-12-14. (В rev 5 свободным был 34.)
MUST_BE_FREE = {1, 3, 7, 8, 9, 11, 21, 23, 25, 27, 28, 30}

# Резерв J8 (решение оператора 2026-12-14): GPIO -> (цепь, контакт J8). Контакт
# J3 берётся из таблицы Waveshare, цепь обязана соединять ровно J3 и J8.
SPARE = {"GPIO4": ("SPARE_GPIO4", 1), "GPIO50": ("SPARE_GPIO50", 2),
         "GPIO51": ("SPARE_GPIO51", 3), "GPIO52": ("SPARE_GPIO52", 4)}

# Назначение I2S по решению оператора 2026-12-14, независимо от board_pins.h:
# сверка с прошивкой ловит расхождение схемы и прошивки, эта - перестановку
# в обоих местах сразу. GPIO -> цепь.
I2S_FIXED = {"GPIO46": "I2S_BCK", "GPIO47": "I2S_DIN", "GPIO48": "I2S_LRCK"}

# Цепь питания -> (обозначение, вывод), которые обязаны на ней быть.
POWER = {
    "+3V3_FM": [("U2", "3"), ("J14", "4"), ("J15", "4"), ("FB2", "1")],   # выход LDO, провод между платами
    "+3V3_TUNER": [("U3", "5"), ("C27", "1"), ("C28", "1")],  # тюнер, VCC - после FB2 и R23
    "+3V3_ESP": [("U5", "10"), ("U5", "11"), ("U5", "4")],  # MCP23017 VCC x2, RESET
    "+5V": [("U4", "1"), ("J2", "1")],                # ЦАП VIN, USB VBUS
    "+12V": [("U1", "1"), ("J13", "1")],              # DC-DC, клеммник на модуль усилителя
}


def parse_sexp(text):
    tokens = re.findall(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+', text)
    stack, cur = [], []
    for t in tokens:
        if t == "(":
            stack.append(cur)
            cur = []
        elif t == ")":
            done, cur = cur, stack.pop()
            cur.append(done)
        else:
            cur.append(t.strip('"'))
    return cur[0]


def field(node, key):
    for item in node:
        if isinstance(item, list) and item and item[0] == key:
            return item[1] if len(item) > 1 else None
    return None


def parse_nets(text):
    root = parse_sexp(text)
    nets = {}
    for section in root:
        if isinstance(section, list) and section and section[0] == "nets":
            for net in section[1:]:
                nodes = {(field(n, "ref"), field(n, "pin")) for n in net
                         if isinstance(n, list) and n and n[0] == "node"}
                nets[field(net, "name")] = nodes
    return nets


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # консоль Windows по умолчанию cp1252
    nets = parse_nets(NETLIST.read_text(encoding="utf-8"))
    if not nets:
        print("не разобрал нетлист:", NETLIST)
        return 1
    pin_net = {node: name for name, nodes in nets.items() for node in nodes}
    errors = []

    def j3(p):
        return pin_net.get(("J3", str(p)))

    gpio_to_j3 = {sig: p for p, sig in WAVESHARE_J3.items() if sig.startswith("GPIO")}

    defines = dict(re.findall(r"#define\s+(PIN_\w+)\s+(\d+)", BOARD_PINS.read_text(encoding="utf-8")))
    for macro, net in FIRMWARE_TO_NET.items():
        gpio = f"GPIO{defines[macro]}"
        p = gpio_to_j3.get(gpio)
        got = j3(p) if p else None
        ok = got == net
        print(f"{'OK ' if ok else 'ERR'} {macro:18} = {gpio:7} -> J3.{p} -> {got}")
        if not ok:
            errors.append(f"{macro}: ждали {net}, на J3.{p} {got}")
    for macro, why in NO_NET.items():
        if macro not in defines:
            print(f"SKIP {macro:17} - нет в board_pins.h ({why})")
            continue
        gpio = f"GPIO{defines[macro]}"
        p = gpio_to_j3.get(gpio)
        print(f"SKIP {macro:17} = {gpio:7} -> J3.{p} -> {j3(p) if p else None} (своей цепи нет: {why})")
    for gpio, net in DOC_ONLY.items():
        p = gpio_to_j3[gpio]
        ok = j3(p) == net
        print(f"{'OK ' if ok else 'ERR'} {'(docs) ' + net:18} = {gpio:7} -> J3.{p} -> {j3(p)}")
        if not ok:
            errors.append(f"{gpio}: ждали {net}, на J3.{p} {j3(p)}")
    for gpio, net in I2S_FIXED.items():
        p = gpio_to_j3[gpio]
        ok = j3(p) == net
        print(f"{'OK ' if ok else 'ERR'} {'(rev6) ' + net:18} = {gpio:7} -> J3.{p} -> {j3(p)}")
        if not ok:
            errors.append(f"{gpio}: ждали {net} (решение 2026-12-14), на J3.{p} {j3(p)}")
    for gpio, (net, j8) in SPARE.items():
        p = gpio_to_j3[gpio]
        want = {("J3", str(p)), ("J8", str(j8))}
        got = nets.get(net, set())
        ok = got == want
        print(f"{'OK ' if ok else 'ERR'} {'(J8) ' + net:18} = {gpio:7} -> J3.{p} + J8.{j8}")
        if not ok:
            errors.append(f"{net}: ждали {sorted(want)}, есть {sorted(got)}")

    for p, sig in WAVESHARE_J3.items():
        got = j3(p)
        if sig == "GND" and got != "GND":
            errors.append(f"J3.{p} по Waveshare GND, у нас {got}")
        if sig == "3V3" and got != "+3V3_ESP":
            errors.append(f"J3.{p} по Waveshare 3V3, у нас {got}")
        if p in MUST_BE_FREE and got is not None:
            errors.append(f"J3.{p} ({sig}) должен быть свободен, а на нём {got}")

    for net, nodes in POWER.items():
        for node in nodes:
            if node not in nets.get(net, set()):
                errors.append(f"{node[0]}.{node[1]} не на {net} (на {pin_net.get(node)})")
    # GPA7 (U5.30) и GPB7 (U5.20) у MCP23017 — только выходы (Microchip
    # DS20001952E); к кнопкам их подключать нельзя. GPB7 — выход на ключ реле
    # K1 (решение оператора 2026-11-13), GPA7 — на ключ реле глушения K2
    # (решение оператора 2026-11-28, docs/39 §3): на их цепях разрешён только
    # резистор базы своего ключа.
    for pin, line, want_net, want_r in (("20", "GPB7", "RELAY_DRV", ("R25", "1")),
                                        ("30", "GPA7", "MUTE_DRV", ("R31", "1"))):
        got = pin_net.get(("U5", pin))
        others = nets.get(got, set()) - {("U5", pin)}
        if got != want_net or others != {want_r}:
            errors.append(f"U5.{pin} ({line}, только выход) на цепи {got} с {sorted(others)}; "
                          f"разрешено только {want_net} с {want_r[0]}.{want_r[1]}")
    # PWR_OK (J3-12, GPIO3): перемычка R38 0 Ом с PWR_SENSE, RESET U6, Rh R35,
    # подтяжка Rp R36 (решение оператора 2026-11-28, docs/38 §1).
    want = {("J3", "12"), ("R38", "2"), ("U6", "1"), ("R35", "1"), ("R36", "1")}
    if nets.get("PWR_OK", set()) != want:
        errors.append(f"PWR_OK: ждали {sorted(want)}, есть {sorted(nets.get('PWR_OK', set()))}")
    if ("R38", "1") not in nets.get("PWR_SENSE", set()):
        errors.append(f"R38.1 (перемычка 0 Ом) не на PWR_SENSE (на {pin_net.get(('R38', '1'))})")
    # XSMT ЦАП (U4.13) — на GPIO49 напрямую, без последовательного резистора
    # (TI SLAS859C, с. 16: фронт короче 20 нс), с R14 на землю.
    if nets.get("DAC_XSMT", set()) != {("J3", "32"), ("U4", "13"), ("R14", "1")}:
        errors.append(f"DAC_XSMT: ждали J3.32, U4.13, R14.1, есть {sorted(nets.get('DAC_XSMT', set()))}")
    # Тюнер не должен сидеть на 5 В: даташит RDA5807M — 2,7-3,3 В (docs/02).
    if ("U3", "5") in nets.get("+5V", set()):
        errors.append("тюнер на +5V")

    print()
    print(f"цепей: {len(nets)}, узлов: {len(pin_net)}")
    if errors:
        print("РАСХОЖДЕНИЯ:")
        for e in errors:
            print("  -", e)
        return 1
    print("всё сошлось")
    return 0


if __name__ == "__main__":
    sys.exit(main())
