"""Плата-носитель модулей IP-Radio — принципиальная схема на SKiDL.

Этот файл — источник истины для схемы платы. Схема KiCad, нетлист и
проверки генерируются из него; правится он, а не .kicad_sch.

Решения и обоснования — docs/33-carrier-board.md. Номера контактов
гребёнки J3 платы P4 сверены по четырём источникам (docs/33, §2).

Запуск (из корня репозитория):
    .venv/Scripts/python hardware/skidl/make_symbols.py
    .venv/Scripts/python hardware/skidl/carrier.py
"""

import builtins
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)   # служебные .erc/.log/_sklib.py SKiDL пишет в текущий каталог
KICAD_DIR = HERE.parent / "kicad"
KICAD_SHARE = Path(os.environ["LOCALAPPDATA"]) / "Programs/KiCad/10.0/share/kicad"
os.environ.setdefault("KICAD10_SYMBOL_DIR", str(KICAD_SHARE / "symbols"))
os.environ.setdefault("KICAD10_FOOTPRINT_DIR", str(KICAD_SHARE / "footprints"))

import skidl  # noqa: E402
from skidl import (KICAD10, ERC, Net, Part, generate_netlist, generate_schematic,  # noqa: E402
                   lib_search_paths, set_default_tool, subcircuit)

set_default_tool(KICAD10)
_default_fp_handler = skidl.empty_footprint_handler


def _fp_handler(part):
    # У флагов питания (#FLG) посадочного места нет и быть не должно.
    if not part.ref.startswith("#"):
        _default_fp_handler(part)


skidl.empty_footprint_handler = _fp_handler
NC = builtins.NC   # SKiDL кладёт сеть «не подключено» в builtins
lib_search_paths[KICAD10].append(str(KICAD_DIR))

# ---------------------------------------------------------------- посадочные места
FP_R = "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal"
FP_C = "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm"
FP_CP_10U = "Capacitor_THT:CP_Radial_D5.0mm_P2.00mm"
FP_CP_470U_16 = "Capacitor_THT:CP_Radial_D8.0mm_P3.50mm"
FP_CP_470U_25 = "Capacitor_THT:CP_Radial_D10.0mm_P5.00mm"
# Плёночный К73-17 3,3 мкФ 63 В (C14, C18): своё место по замеру оператора
# 2026-11-27 - корпус 21 x 7 x 16,5 мм, выводы радиальные 0,7 мм, шаг центров
# 21 - 0,7 = 20,3 мм (make_footprints.py, c_film_k73_17).
FP_C_FILM = "hybrid-radio:C_Film_K73-17_L21.0mm_W7.0mm_P20.30mm"
FP_BEAD = "Inductor_THT:L_Axial_L5.3mm_D2.2mm_P10.16mm_Horizontal_Vishay_IM-1"
FP_CHOKE = "Inductor_THT:L_Radial_D10.0mm_P5.00mm_Fastron_07P"
# Клеммники обеих плат (2026-11-13): куплены WJ103-5.0 с шагом 5,0 мм, не 5,08
# (радиодетали_радио.xlsx, строка 14) - посадочное место по купленному шагу.
# Контур - от Phoenix MKDS с тем же шагом; сверить с купленным печатью 1:1.
FP_TERM2_P5 = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2_1x02_P5.00mm_Horizontal"
FP_TERM3_P5 = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-3_1x03_P5.00mm_Horizontal"
FP_TERM4_P5 = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-4_1x04_P5.00mm_Horizontal"
# R1: куплены CF-100 1 Вт (xlsx, строка 24), корпус не измерен. Шаг 15,24 мм
# подходит и под обычный (11,9 x 4,5), и под уменьшенный корпус 1 Вт.
FP_R_1W = "Resistor_THT:R_Axial_DIN0414_L11.9mm_D4.5mm_P15.24mm_Horizontal"
FP_TRIM = "Potentiometer_THT:Potentiometer_Bourns_3296W_Vertical"
# K1, K2 - Omron G6K-2F-Y DC5, SMD (решение оператора 2026-11-28, куплены;
# вместо G5V-2). Площадки 1-8 посадочного места KiCad совпадают с выводами
# "Terminal Arrangement/Internal Connections (TOP VIEW)" даташита Omron G6K,
# Cat. No. K106-E1-11, с. 6 (сверено в выписке фазы 3).
FP_RELAY = "Relay_SMD:Relay_DPDT_Omron_G6K-2F-Y"
# U6 - TPS3808G01DBVR, корпус DBV (SOT-23-6): TI SBVS050N, Table 5-1, с. 4.
FP_SOT23_6 = "Package_TO_SOT_SMD:SOT-23-6"
# TO-92 с разведёнными выводами, шаг 2,54: у обычного TO-92_Inline (шаг 1,27,
# площадки 1,05) между площадками 0,22 мм - меньше минимального зазора платы 0,3.
FP_TO92 = "Package_TO_SOT_THT:TO-92_Inline_Wide"
FP_D_DO35 = "Diode_THT:D_DO-35_SOD27_P7.62mm_Horizontal"
# Детали, под которые на плате есть место, но которые не устанавливаются:
# пометка в номинале, так она попадает в схему, на F.Fab и в bom.csv.
DNP = " DNP"


def xh(n):
    return f"Connector_JST:JST_XH_B{n}B-XH-A_1x{n:02d}_P2.50mm_Vertical"


def solder(n):
    """Отверстия под пайку провода 0,25 мм² (AWG 24), шаг 4,2 мм — для
    органов на корпусе: провода паяются в плату (решение 2026-10-07).
    В библиотеке KiCad эта серия есть на 1-6 контактов."""
    return f"Connector_Wire:SolderWire-0.25sqmm_1x{n:02d}_P4.2mm_D0.65mm_OD1.7mm"


def _ref(ref):
    """Аргументы Part для явного обозначения. ref_prefix свой: SKiDL сначала
    выдаёт детали автономер по префиксу и только потом ставит явный ref, и
    счётчик настоящего префикса сдвигался бы на 1 (skidl/part.py, Part.__init__;
    проверено 2026-10-08 на C27)."""
    return {"ref_prefix": ref.rstrip("0123456789") + "X", "ref": ref} if ref else {}


def skip_refs(prefix, n):
    """Пропустить n номеров автонумерации. Обозначения снятых деталей повторно
    не выдаются (база промптов, п. 5.4), а нумерация остальных не должна
    съехать: от неё зависят манифест выводов, расстановка и плата питания.
    Счётчик - skidl/utilities.py, get_unique_name (prefix_counts)."""
    skidl.utilities.prefix_counts[f"{id(builtins.default_circuit.parts)}:{prefix}"] += n


def R(value, a, b, ref=None):
    r = Part("Device", "R", value=value, footprint=FP_R, **_ref(ref))
    r[1] += a
    r[2] += b
    return r


def C(value, a, b, footprint=FP_C, ref=None):
    c = Part("Device", "C", value=value, footprint=footprint, **_ref(ref))
    c[1] += a
    c[2] += b
    return c


def CP(value, plus, minus, footprint, ref=None):
    c = Part("Device", "C_Polarized", value=value, footprint=footprint, **_ref(ref))
    c[1] += plus
    c[2] += minus
    return c


def module(name):
    return Part("hybrid-radio", name, footprint=f"hybrid-radio:{name}")


# ---------------------------------------------------------------- цепи
gnd = Net("GND")
v12 = Net("+12V")
v5 = Net("+5V")
v3_esp = Net("+3V3_ESP")      # шина ESP_3V3 платы P4, приходит по шлейфу
v3_fm = Net("+3V3_FM")        # 3,3 В тюнера: выход LDO на плате питания, J14-4 -> J15-4
v3_tuner = Net("+3V3_TUNER")  # то же после FB2 и R23 - узел у вывода VCC тюнера

i2c_sda, i2c_scl = Net("I2C_SDA"), Net("I2C_SCL")
i2s_bck, i2s_lrck, i2s_din = Net("I2S_BCK"), Net("I2S_LRCK"), Net("I2S_DIN")
dac_xsmt = Net("DAC_XSMT")    # GPIO49 -> XSMT ЦАП (решение оператора 2026-11-13)
relay_drv = Net("RELAY_DRV")  # GPB7 расширителя -> ключ K1 (переключатель тюнер/ЦАП)
mute_drv = Net("MUTE_DRV")    # GPA7 расширителя -> ключ K2 (глушение), docs/39 §3
pwr_sense = Net("PWR_SENSE")  # делитель 39k/12k платы питания, J15-3 (контракт §3А)
# J3-12 (GPIO3): признак питания для прошивки - PWR_SENSE через R38
# 10 кОм (по умолчанию; было 0 Ом, решение оператора 2026-11-29) или RESET супервизора U6 (решение оператора 2026-11-28).
pwr_ok = Net("PWR_OK")
exp_int = Net("EXP_INT")
# BTN_PWR и J11 сняты (решение оператора 2026-11-28): кнопка питания -
# механический выключатель 12 В J18 на плате питания.
enc1_a, enc1_b, enc1_sw = Net("ENC1_A"), Net("ENC1_B"), Net("ENC1_SW")
enc2_a, enc2_b, enc2_sw = Net("ENC2_A"), Net("ENC2_B"), Net("ENC2_SW")
spare = {g: Net(f"SPARE_GPIO{g}") for g in (4, 50, 51, 52)}   # rev 6: GPIO5 -> GPIO50 (оператор 2026-12-14)

tuner_l, tuner_r = Net("TUNER_L"), Net("TUNER_R")              # после разделительных C10/C11
dac_l, dac_r = Net("DAC_L"), Net("DAC_R")
amp_l, amp_r = Net("AMP_L"), Net("AMP_R")                      # выход на модуль усилителя, J16


# ---------------------------------------------------------------- блоки
@subcircuit
def power_input():
    """Вход 12 В: клеммники под гнездо, выключатель и держатель предохранителя
    (все три стоят на корпусе - решение оператора 2026-11-13), защита от
    переполюсовки, TVS, накопительные конденсаторы, делитель признака питания.
    Номиналы - docs/33 (прошли три внешних разбора)."""
    v12_in, v12_sw, v12_fused, gate = Net("+12V_IN"), Net("12V_SW"), Net("12V_FUSED"), Net("Q1_GATE")

    # J1 - провода от гнезда 5,5 x 2,1 на корпусе; J18 - клавишный выключатель
    # 36-2110 на панели, в разрыв плюса; J19 - держатель предохранителя на
    # корпусе (вставка F1 на плате не стоит). Порядок контактов - профиль
    # board-power.md, раздел "Межплатные контракты".
    j = Part("Connector", "Screw_Terminal_01x02", ref="J1", value="IN 12V DC", footprint=FP_TERM2_P5)
    j[1] += v12_in
    j[2] += gnd
    j = Part("Connector", "Screw_Terminal_01x02", ref="J18", value="SWITCH 12V", footprint=FP_TERM2_P5)
    j[1] += v12_in
    j[2] += v12_sw
    j = Part("Connector", "Screw_Terminal_01x02", ref="J19", value="FUSE", footprint=FP_TERM2_P5)
    j[1] += v12_sw
    j[2] += v12_fused

    # P-канальный MOSFET в плюсовом проводе, сток к входу. При верной
    # полярности сначала проводит его собственный диод, затем затвор
    # уходит на землю через 100 кОм и канал открывается. При обратной
    # полярности затвор выше истока — транзистор закрыт.
    q = Part("Transistor_FET", "IRF4905", ref="Q1", footprint="Package_TO_SOT_THT:TO-220-3_Vertical")
    q["D"] += v12_fused
    q["S"] += v12
    q["G"] += gate
    R("100k", gate, gnd).footprint = FP_R_1W
    dz = Part("Device", "D_Zener", value="1N4744A 15V", footprint="Diode_THT:D_DO-41_SOD81_P10.16mm_Horizontal")
    dz["K"] += v12      # ограничивает Uзи: катод на истоке, анод на затворе
    dz["A"] += gate

    tvs = Part("Device", "D_Zener", value="P6KE16A TVS", footprint="Diode_THT:D_DO-15_P12.70mm_Horizontal")
    tvs["K"] += v12
    tvs["A"] += gnd

    CP("470u 25V", v12, gnd, FP_CP_470U_25)
    C("100n", v12, gnd)

    # Признак внешнего питания (PWR_SENSE): 12 В -> 2,82 В, на сигнальной плате -> R38 -> PWR_OK -> GPIO3 (rev 5).
    R("39k", v12, pwr_sense)
    R("12k", pwr_sense, gnd)
    C("100n", pwr_sense, gnd)


@subcircuit
def supply_5v():
    """5 В от синхронного DC-DC WeAct SY8205; отдаются в USB-A, оттуда
    кабелем в USB-C платы P4 — так заряжается её батарея (docs/33, §3)."""
    u = module("WeAct-SY8205")
    u["IN+"] += v12
    u["IN-"] += gnd
    u["OUT+"] += v5
    u["OUT-"] += gnd
    u["EN"] += NC   # поведение по умолчанию — включён (сверить на модуле)

    CP("470u 16V", v5, gnd, FP_CP_470U_16)
    C("100n", v5, gnd)

    usb = Part("Connector", "USB_A", ref="J2", value="5V to P4 USB-C",
               footprint="Connector_USB:USB_A_Wuerth_614004134726_Horizontal")
    usb["VBUS"] += v5
    usb["GND"] += gnd
    usb["Shield"] += gnd
    usb["D-", "D+"] += NC

    # Питание приходит с выводов модуля, а они пассивные; флаги говорят
    # проверке ERC, что +5V и GND действительно чем-то питаются.
    for net in (v5, gnd):
        Part("power", "PWR_FLAG")[1] += net


@subcircuit
def supply_3v3_tuner():
    """Отдельные 3,3 В тюнеру - на плате питания (перенос 2026-11-13):
    +5V -> бусина FB1 -> LDO HT7333 в SOT-89 -> +3V3_FM -> J14-4.
    Дроссель L1 и бусина FB2 сняты (решение оператора 2026-11-13)."""
    ldo_in = Net("LDO_IN")
    fb_in = Part("Device", "FerriteBead", value="bead", footprint=FP_BEAD)
    fb_in[1] += v5
    fb_in[2] += ldo_in
    CP("10u", ldo_in, gnd, FP_CP_10U)
    C("100n", ldo_in, gnd)

    # SOT-89: 1 GND, 2 VIN (и теплоотводный лепесток - та же площадка 2),
    # 3 VOUT - Holtek HT73xx Rev 1.80, с. 2. Лепесток - цепь LDO_IN.
    ldo = module("HT7333-A")
    ldo["VIN"] += ldo_in
    ldo["VOUT"] += v3_fm
    ldo["GND"] += gnd
    ldo.footprint = "Package_TO_SOT_SMD:SOT-89-3"

    CP("10u", v3_fm, gnd, FP_CP_10U)
    C("100n", v3_fm, gnd)


@subcircuit
def tuner():
    """FM-тюнер RRD-102 и вход антенны.

    Выходы LOUT/ROUT у RDA5807M сидят на постоянном напряжении 1,0-1,1 В
    (даташит RDA5807M V1.1, с. 7, «Audio Output Common Mode Voltage»), и в
    типовой схеме производителя (рис. 8-1) стоят разделительные C3/C4
    4,7 мкФ. На модуле RRD-102 их по фото нет — ставим свои. Плюс
    электролита — к тюнеру: с той стороны +1,05 В, с другой — 0 В через
    резисторы микшера. Без них постоянка тюнера уходила в узел микшера
    и через 10 кОм в выход ЦАП (ошибка найдена 2026-10-05).

    На антенне — последовательный 100 пФ, как C7 в той же типовой схеме.
    Если такой же уже стоит на модуле, два последовательно дадут 50 пФ —
    на 100 МГц это 32 Ом, не помеха."""
    ant, ant_in = Net("ANT"), Net("ANT_IN")
    u = module("RRD-102")
    u["VCC"] += v3_tuner
    u["GND"] += gnd
    u["SDA"] += i2c_sda
    u["SCL"] += i2c_scl
    u["ANT"] += ant
    # Развязка у вывода VCC модуля. В типовой схеме производителя — C2 22 нФ
    # «Place C2 Close to 5807M pin7» (даташит V1.1, рис. 8-1); есть ли он на
    # модуле RRD-102, не подтверждено. Без своего конденсатора бусина FB2
    # стоит между развязкой LDO и нагрузкой и фильтром не работает
    # (проверка по руководству разводки §4.5, 2026-10-08). Ref задан явно,
    # чтобы не сдвинуть нумерацию остальных C (см. _ref()).
    C("100n", v3_tuner, gnd, ref="C27")

    # Питание приходит с платы питания по проводу (J15-4, цепь +3V3_FM).
    # Местный фильтр - решение оператора 2026-11-13, "бусина" и "резистор"
    # вместе: J15-4 -> FB2 -> R23 10 Ом -> узел +3V3_TUNER: C28 10 мкФ + C27.
    # На R23 при 21 мА (ток тюнера, профиль board-signal.md) падает 0,21 В.
    fb_out = Net("FB2_OUT")
    fb = Part("Device", "FerriteBead", value="bead", footprint=FP_BEAD)
    fb[1] += v3_fm
    fb[2] += fb_out
    R("10", fb_out, v3_tuner, ref="R23")
    CP("10u", v3_tuner, gnd, FP_CP_10U, ref="C28")
    for pin, out in (("LOUT", tuner_l), ("ROUT", tuner_r)):
        raw = Net(f"RDA_{pin}")
        raw += u[pin]
        CP("4u7 25V", raw, out, FP_CP_10U)

    C("100p C0G", ant_in, ant)
    j = Part("Connector", "Screw_Terminal_01x02", ref="J4", value="ANT", footprint=FP_TERM2_P5)
    j[1] += ant_in
    j[2] += gnd


@subcircuit
def dac():
    """ЦАП GY-PCM5102A. Настройка выводами, как в docs/16: SCK, FLT, DEMP,
    FMT — на землю. Перемычки H1L-H4L на обороте модуля должны быть разомкнуты.

    XSMT (LOW - выход заглушён) — на GPIO49 (J3-32) напрямую, без
    последовательного резистора: фронт на XSMT должен быть короче 20 нс
    (TI SLAS859C, с. 16). R14 на землю держит ЦАП заглушённым, пока
    прошивка не подняла GPIO49. Вывод A3V3 модуля больше никуда не идёт
    (решение оператора 2026-11-13: линии отключения у модуля усилителя нет,
    GPIO49 отдан XSMT).

    Rev 6 (решение оператора 2026-12-14): R14 100 кОм -> 10 кОм. Худший
    случай, GPIO49 не задан (сброс, сон): вход XSMT отдаёт до 10 мкА
    (PCM5102A, TI SLAS859C May 2015, с. 7: IIL при VIN = 0 -10 мкА, IIH 10 мкА),
    вывод GPIO49 без подтяжек (ESP32-P4 v0.7, с. 16, вывод 92: At Reset и
    After Reset "-") с утечкой до 50 нА (там же, табл. 5-4, с. 89).
      U(XSMT) = (10 мкА + 0,05 мкА) * R14
      R14 = 100 кОм: 1,005 В - выше VIL = 0,3*DVDD = 0,99 В при DVDD 3,3 В
                     (SLAS859C, с. 7): «заглушён» не гарантирован;
      R14 = 10 кОм:  0,1005 В < 0,3*DVDD при любом DVDD > 0,335 В.
    GPIO49 в единице: ток в R14 = 3,3 В / 10 кОм = 0,33 мА, рассеяние
    3,3^2 / 10 кОм = 1,09 мВт (3,3 В - номинал шины +3V3_ESP; её допуск и
    VIH XSMT против VOH GPIO49 при 0,34 мА в выписку фазы 3 не входили -
    не проверено)."""
    u = module("GY-PCM5102A")
    u["VIN"] += v5
    u["GND"] += gnd
    u["AGND"] += gnd
    for name in ("SCK", "FLT", "DEMP", "FMT"):
        u[name] += gnd
    u["XSMT"] += dac_xsmt
    u["A3V3"] += NC
    R("10k", dac_xsmt, gnd, ref="R14")   # rev 6, решение оператора 2026-12-14 (было 100k)
    u["L"] += dac_l
    u["R"] += dac_r

    # 47 Ом в I2S: по умолчанию впаять перемычки, резисторы — если на
    # осциллографе виден звон (docs/33, ответ от 2026-10-01).
    for net, pin in ((i2s_bck, "BCK"), (i2s_lrck, "LCK"), (i2s_din, "DIN")):
        R("47", net, Net(f"DAC_{pin}").connect(u[pin]))
    C("100n", v5, gnd)


@subcircuit
def mixer_channel(tuner_in, dac_out, amp_out, ch):
    """Пассивный сумматор одного канала (docs/04): тюнер через 1 кОм (R7/R10),
    ЦАП через 22 кОм (R8/R11), узел 100 кОм на землю (R9/R12), подстроечник
    10 кОм (RV1/RV2), с движка плёночный разделительный конденсатор на вход
    модуля усилителя.

    Rev 6 (решение оператора 2026-12-14): R8/R11 10 кОм -> 22 кОм, остальные
    номиналы без изменений. Расчёт (CALCULATED, нагрузка движка входом модуля
    усилителя не учтена):
      интернет (тюнер Hi-Z: RDA5807M V1.1, рег. 02H DHIZ = 0 и VOLUME = 0000;
      прошивка ipradio_audio.c:69-70): R9||RV1 = 100k||10k = 9,091 кОм,
      K_D = 9,091 / (22 + 9,091) = 0,2924; 2,1 В * 0,2924 = 0,614 В на SUM
      (2,1 В RMS - полная шкала ЦАП, TI SLAS859C с. 4 и 9);
      FM (выход ЦАП в mute низкоомный - ASSUMED):
      Rq = 1 / (1/22k + 1/100k + 1/10k) = 6,433 кОм, K_FM = 6,433 / 7,433 =
      0,8655; при размахе тюнера 0,74 В (ASSUMED предел) -> 0,640 В на SUM.
    Окончательно номинал R8/R11 - по замеру уровня тюнера на стенде
    (OPERATOR 2026-12-14).

    Вход стерео-модуля TPA3116 несимметричный (INL, GND, INR), поэтому второго
    конденсатора на канал (был C15/C19 на вход "минус" HW-327) нет. Номинал
    3,3 мкФ - из перечня docs/35 (под вход 30 кОм TPA3118 при 26 дБ); куплена
    пара 1 мкФ, усиление модуля неизвестно - уточняется замером.

    Rev 5 (решение оператора 2026-11-28, docs/39 §2, §6): сумматор - вариант S,
    по умолчанию, устанавливается; тюнер приходит прямо с C10/C11 (TUNER_L/R),
    без контактов реле. Вариант R (переключатель на K1) и глушение K2 на движке
    (цепь MIX_L/MIX_R) - в tuner_relay(), места, не устанавливаются."""
    s, mix = Net(f"SUM_{ch}"), Net(f"MIX_{ch}")
    R("1k", tuner_in, s)
    R("22k", dac_out, s)   # R8/R11, rev 6 (решение оператора 2026-12-14; было 10k)
    R("100k", s, gnd)
    rv = Part("Device", "R_Potentiometer_Trim", value="10k 3296W", footprint=FP_TRIM)
    rv[1] += s
    rv[3] += gnd
    rv[2] += mix
    C("3u3 film 63V", mix, amp_out, FP_C_FILM)


@subcircuit
def tuner_relay():
    """Релейный вариант R микшера и глушение - МЕСТА НА ПЛАТЕ, НЕ УСТАНАВЛИВАТЬ
    (решение оператора 2026-11-28, docs/39: резерв на случай, если пассивный
    сумматор не пройдёт замер; по Muffsy Relay Input Selector). Все детали
    этой подсхемы - DNP. По умолчанию работает сумматор mixer_channel()
    (вариант S: R7, R8, R10, R11 стоят); вариант R - R7, R8, R10, R11 снять,
    поставить K1, Q2, D6, R25-R30 (docs/39 §6).

    K1, K2 - Omron G6K-2F-Y DC5 (SMD, куплены; решение оператора 2026-11-28).
    Даташит Omron G6K, Cat. No. K106-E1-11: катушка 237 Ом +-10 %, 21,1 мА,
    срабатывание <= 80 % (4,0 В), отпускание >= 10 % (0,5 В) - с. 3; выводы
    (TOP VIEW, с. 6): катушка 1 (+) и 8 (-) - катушка полярная; группа 1:
    общий 3, NC 2, NO 4; группа 2: общий 6, NC 7, NO 5. Символ Relay:G6K-2
    KiCad 10: выводы 1-8 без имён, 1 и 8 - катушка, 3 и 6 - общие (по
    положению выводов символа), поэтому подключение по номеру.

    K1 - переключатель источника (docs/39 §2 с переводом номеров на G6K, §0):
    обесточен - тюнер (NC), под током - ЦАП через делитель (NO); общий - на
    узел SUM. Делитель ЦАП 11k / 3k3 даёт в SUM около 0,35 В - как у тюнера
    (расчёт docs/39 §4).
    K2 - глушение на движке подстроечника (до C14/C18, там нет постоянки):
    обесточен - звук проходит (NC не подключён), под током - движок на земле
    (NO); под током только кратко (Omron, предупреждение о длительном
    включении, docs/39 §2).

    Ключи (docs/39 §3): K1 - GPB7 (RELAY_DRV), K2 - GPA7 (MUTE_DRV); у
    MCP23017 эти выводы только выходы (Microchip DS20001952E). База через
    680 Ом (R25, R31; решение оператора 2026-11-28, docs/39 §3-§4): при 1 кОм
    вынужденный бета в худшем случае ~15, VCE(sat) 2N3904 в таблице дан при
    бета 10; при 680 Ом - ~10. 100 кОм база-земля держит ключ закрытым, пока выводы расширителя после
    сброса - входы. 1N4148 катодом к +5V (выводу 1 катушки) гасит выброс."""
    # --- K1: переключатель источника, вариант R
    div = {"L": Net("DAC_L_DIV"), "R": Net("DAC_R_DIV")}
    R("11k" + DNP, dac_l, div["L"], ref="R27")
    R("3k3" + DNP, div["L"], gnd, ref="R28")
    R("11k" + DNP, dac_r, div["R"], ref="R29")
    R("3k3" + DNP, div["R"], gnd, ref="R30")

    k1_coil, q2_base = Net("K1_COIL"), Net("Q2_BASE")
    k = Part("Relay", "G6K-2", value="G6K-2F-Y DC5" + DNP, footprint=FP_RELAY, **_ref("K1"))
    k[2] += tuner_l          # NC L
    k[4] += div["L"]         # NO L
    k[3] += Net.get("SUM_L")  # COM L
    k[7] += tuner_r          # NC R
    k[5] += div["R"]         # NO R
    k[6] += Net.get("SUM_R")  # COM R
    k[1] += v5               # катушка +
    k[8] += k1_coil          # катушка -

    # 2N3904: 1 E, 2 B, 3 C (символ Q_NPN_EBC). У BC547 порядок обратный
    # (C-B-E) - при замене типа сменить символ, не только номинал.
    q = Part("Transistor_BJT", "2N3904", value="2N3904" + DNP, footprint=FP_TO92, **_ref("Q2"))
    q["C"] += k1_coil
    q["B"] += q2_base
    q["E"] += gnd
    d = Part("Diode", "1N4148", value="1N4148" + DNP, footprint=FP_D_DO35, **_ref("D6"))
    d["K"] += v5
    d["A"] += k1_coil
    R("680" + DNP, relay_drv, q2_base, ref="R25")
    R("100k" + DNP, q2_base, gnd, ref="R26")

    # --- K2: глушение на движках RV1/RV2
    k2_coil, q3_base = Net("K2_COIL"), Net("Q3_BASE")
    k = Part("Relay", "G6K-2", value="G6K-2F-Y DC5" + DNP, footprint=FP_RELAY, **_ref("K2"))
    k[3] += Net.get("MIX_L")  # COM L - движок RV1
    k[4] += gnd              # NO L
    k[2] += NC               # NC L - не подключать
    k[6] += Net.get("MIX_R")  # COM R - движок RV2
    k[5] += gnd              # NO R
    k[7] += NC               # NC R - не подключать
    k[1] += v5
    k[8] += k2_coil

    q = Part("Transistor_BJT", "2N3904", value="2N3904" + DNP, footprint=FP_TO92, **_ref("Q3"))
    q["C"] += k2_coil
    q["B"] += q3_base
    q["E"] += gnd
    d = Part("Diode", "1N4148", value="1N4148" + DNP, footprint=FP_D_DO35, **_ref("D7"))
    d["K"] += v5
    d["A"] += k2_coil
    R("680" + DNP, mute_drv, q3_base, ref="R31")
    R("100k" + DNP, q3_base, gnd, ref="R32")


@subcircuit
def supervisor():
    """Супервизор признака 12 В U6 TPS3808G01DBVR - МЕСТО НА ПЛАТЕ, НЕ
    УСТАНАВЛИВАТЬ (решение оператора 2026-11-28, docs/38 §1: резерв, если на
    стенде шина 12 В зависает в зоне неопределённости входа GPIO3). DNP - U6
    и вся обвязка R33-R37, C29, C30.

    По умолчанию стоит R38 10 кОм: PWR_SENSE -> PWR_OK -> J3-12 (GPIO3), прошивка
    видит делитель платы питания напрямую. Ставя супервизор, R38 снимают.
    10 кОм, а не 0 Ом (решение оператора 2026-11-29, ревью фазы 7 D7-06): при
    шине выше 15,3 В GPIO3 выше VDD+0,3 (ESP32-P4 v0.7, табл. 5-4), ток в
    защитный диод при 22,5 В - 78 мкА вместо 163 (источник 39k||12k = 9,18 кОм);
    ошибка уровня от входного тока GPIO 50 нА - 0,5 мВ.

    Даташит TI SBVS050N (Revised August 2026), Table 5-1, с. 4, DBV вид сверху:
    1 RESET (открытый сток), 2 GND, 3 MR, 4 CT, 5 SENSE, 6 VDD - совпадает с
    символом Power_Supervisor:TPS3808DBV KiCad 10 (подключение по имени).
    - SENSE: порог G01 0,405 В +-2 % (с. 3, 6); Ra 43k 1 % от PWR_SENSE, R2 10k
      1 % на GND, Rh 820k 1 % с RESET - внешний гистерезис (docs/38 §1, TI
      SLVA360); 10 нФ на GND (диапазон 1-10 нФ - §7.3.1, с. 10; номинал -
      решение оператора 2026-11-28).
    - RESET: подтяжка Rp 100k к +3V3_ESP (допустимо 10k-1M, с. 4).
    - CT: 100k к +3V3_ESP - задержка 300 мс тип. (180-420; 40-200 кОм к VDD,
      с. 4, 7, 11).
    - MR не подключать: внутренняя подтяжка 90 кОм к VDD (§7.3.3, с. 11).
    - VDD от +3V3_ESP (1,7-6,5 В, абс. 7 В), 100 нФ у вывода (§8.4.1, с. 15)."""
    sense, ct, vdd = Net("SV_SENSE"), Net("SV_CT"), v3_esp
    u = Part("Power_Supervisor", "TPS3808DBV", value="TPS3808G01DBVR" + DNP,
             footprint=FP_SOT23_6, **_ref("U6"))
    u["VDD"] += vdd
    u["GND"] += gnd
    u["~{RESET}"] += pwr_ok
    u["SENSE"] += sense
    u["CT"] += ct
    u["~{MR}"] += NC
    R("43k 1%" + DNP, pwr_sense, sense, ref="R33")    # Ra
    R("10k 1%" + DNP, sense, gnd, ref="R34")          # R2
    R("820k 1%" + DNP, pwr_ok, sense, ref="R35")      # Rh
    R("100k" + DNP, pwr_ok, v3_esp, ref="R36")        # Rp
    R("100k" + DNP, ct, v3_esp, ref="R37")            # CT
    C("10n" + DNP, sense, gnd, ref="C29")
    C("100n" + DNP, vdd, gnd, ref="C30")
    R("10k", pwr_sense, pwr_ok, ref="R38")            # по умолчанию, вместо U6

@subcircuit
def expander():
    """MCP23017, вариант 1 из docs/30: GPA0-6 — пресеты 1-7, GPB0 — пресет 8,
    GPB1 — MODE (2026-10-19 по проводке макета; было наоборот). Питание от ESP_3V3 — включается и гаснет вместе с P4.

    GPA7 и GPB7 у MCP23017 - только выходы, при работе входом может
    искажаться SDA (даташит Microchip DS20001952E, с. 1 и таблица выводов на
    с. 11): кнопок на них нет. GPB7 - выход на ключ реле K1 (RELAY_DRV), GPA7 -
    на ключ реле глушения K2 (MUTE_DRV; решение оператора 2026-11-28, docs/39
    §3); оба ключа - tuner_relay(), не устанавливаются."""
    u = module("MCP23017-CJMCU")
    u["VCC"] += v3_esp
    u["GND"] += gnd
    u["SDA"] += i2c_sda
    u["SCL"] += i2c_scl
    for a in ("A0", "A1", "A2"):
        u[a] += gnd                # адрес 0x20
    u["~{RESET}"] += v3_esp
    u["INTA"] += exp_int
    u["INTB", "NC_SO", "NC_CS"] += NC   # на модуле подписаны NC/SO, NC/CS; «/» в имени вывода KiCad экранирует, и сверка платы со схемой расходится
    for i in range(2, 7):
        u[f"GPB{i}"] += NC
    u["GPB7"] += relay_drv
    u["GPA7"] += mute_drv
    C("100n", v3_esp, gnd)

    lines = [f"GPA{i}" for i in range(7)] + ["GPB0"]
    presets = [Net(f"BTN_P{i + 1}").connect(u[line]) for i, line in enumerate(lines)]
    mode = Net("BTN_MODE").connect(u["GPB1"])

    # J7 - разъём внешней платы кнопок пресетов, JST XH на 9 контактов
    # (решение оператора 2026-11-13, база промптов п. 3А): 1 - GND,
    # 2...9 - кнопки 1...8 по порядку; кабель прямой, 1 к 1.
    j = Part("Connector_Generic", "Conn_01x09", ref="J7", value="PRESETS 1-8", footprint=xh(9))
    j[1] += gnd
    for i, net in enumerate(presets):
        j[i + 2] += net
    # J12 - только кнопка MODE на корпусе. Разъём JST XH (решение оператора
    # 2026-11-25, было - площадки под пайку провода).
    j = Part("Connector_Generic", "Conn_01x02", ref="J12", value="BTN MODE", footprint=xh(2))
    j[1] += mode
    j[2] += gnd


@subcircuit
def controls():
    """Энкодеры, резервные выводы. J11 (кнопка питания, BTN_PWR) снят
    решением оператора 2026-11-28; обозначение J11 повторно не выдаётся
    (база §5 п. 4). Внешние 10 кОм + 10 нФ
    на линиях A/B энкодеров: провода к панели длинные, внутренней
    подтяжки ESP32 (~45 кОм) мало.

    J9-J12 - разъёмы JST XH, шаг 2,5 мм, как J7 и J8 (решение оператора
    2026-11-25; было - площадки под пайку провода 0,25 мм2, шаг 4,2 мм).
    Порядок контактов прежний."""
    for ref, a, b, sw in (("J9", enc1_a, enc1_b, enc1_sw), ("J10", enc2_a, enc2_b, enc2_sw)):
        j = Part("Connector_Generic", "Conn_01x05", ref=ref, value="EC11", footprint=xh(5))
        j[1] += a
        j[2] += gnd        # C
        j[3] += b
        j[4] += sw
        j[5] += gnd        # вторая ножка кнопки
        for line in (a, b):
            R("10k", line, v3_esp)
            C("10n", line, gnd)

    # J8 1..4 = GPIO4, 50, 51, 52 (J3-14/34/36/38), 5 - +3V3_ESP, 6 - GND.
    # Rev 6 (решение оператора 2026-12-14): GPIO5 (J3-11) заменён на GPIO50 (J3-34).
    j = Part("Connector_Generic", "Conn_01x06", ref="J8", value="SPARE", footprint=xh(6))
    for i, g in enumerate((4, 50, 51, 52)):
        j[i + 1] += spare[g]
    j[5] += v3_esp
    j[6] += gnd


@subcircuit
def ribbon():
    """Вилка 2x20 под шлейф к гребёнке J3 платы P4 (docs/33, §2).

    Rev 5 (решение оператора 2026-11-28, docs/40): J3-12 (GPIO3) - PWR_OK
    (будить из сна могут только GPIO0-15); J3-34 (GPIO50) освобождён - не
    подключать; BTN_PWR снят.

    Rev 6 (решение оператора 2026-12-14): резерв J8 - GPIO4/50/51/52
    (J3-14/34/36/38): J3-34 (GPIO50) -> SPARE_GPIO50, J3-11 (GPIO5) - не
    подключать. I2S: J3-37 (GPIO47) - I2S_DIN, J3-39 (GPIO48) - I2S_LRCK
    (в rev 5 было наоборот); выводы I2S у ESP32-P4 назначаются через GPIO
    Matrix на любые GPIO (ESP32-P4 v0.7, с. 73), прошивка - PIN_I2S_LRCK 48,
    PIN_I2S_DIN 47 в board_pins.h. Модуль ЦАП (dac()) подключён по цепям
    I2S_LRCK/I2S_DIN, его выводы LCK/DIN не меняются."""
    j = Part("Connector_Generic", "Conn_02x20_Odd_Even", ref="J3", value="to P4 J3",
             footprint="Connector_IDC:IDC-Header_2x20_P2.54mm_Vertical")
    pins = {
        2: v3_esp, 18: v3_esp,
        4: i2c_sda, 6: i2c_scl,
        12: pwr_ok,
        15: enc1_a, 17: enc1_b, 16: enc1_sw,
        20: enc2_a, 22: enc2_b, 24: enc2_sw,
        31: exp_int, 32: dac_xsmt,
        35: i2s_bck, 37: i2s_din, 39: i2s_lrck,          # rev 6: DIN/LRCK переставлены
        14: spare[4], 34: spare[50], 36: spare[51], 38: spare[52],
    }
    for p in (5, 10, 13, 19, 26, 29, 33, 40):
        pins[p] = gnd
    for p, net in pins.items():
        j[p] += net
    # 11 (GPIO5) - не подключать с rev 6 (решение оператора 2026-12-14).
    for p in (1, 3, 7, 8, 9, 11, 21, 23, 25, 27, 28, 30):
        j[p] += NC
    # Флаг питания +3V3_ESP (решение оператора 2026-11-28, вариант (а)): шина
    # приходит с платы P4 через пассивные контакты J3 (2, 18); без флага ERC
    # SKiDL и KiCad не видят источника для вывода VDD (power_in) U6. Разрешён в
    # gates/exceptions.txt (гейт Г1). Обозначение явное: #FLG3-#FLG5 занимает
    # make_carriers_sheet.py. Флага GND здесь нет: GND уже флагован #FLG2
    # (supply_5v), второй PWR_FLAG на той же цепи - ошибка ERC power_out <-> power_out
    # (проверено 2026-11-28 и в SKiDL, и в KiCad).
    Part("power", "PWR_FLAG", **_ref("#FLG6"))[1] += v3_esp
    # Не подключать: 1, 3 (VCC_5V — питание идёт через USB-C), 7, 9 (UART
    # платы), 8 (GPIO2), 21, 23, 25, 27 (USB), 28 (GPIO34, strapping),
    # 30 (GPIO35, автосброс), 11 (GPIO5, rev 6 - решение оператора 2026-12-14;
    # J3-34 GPIO50 теперь занят резервом J8-2).


def test_points(nets):
    for net in nets:
        tp = Part("Connector", "TestPoint", value=net.name,
                  footprint="TestPoint:TestPoint_THTPad_D2.0mm_Drill1.0mm")
        tp[1] += net


@subcircuit
def indication_power():
    """Плата питания: светодиоды +12 В, +5 В и +3V3_FM, контрольные точки,
    клеммник подсветки кнопки питания.
    Ток: (12 - 2) / 2,2k = 4,5 мА; (5 - 2) / 1k = 3 мА; (3,3 - 2) / 1k = 1,3 мА
    (D5 - вполовину яркости D4, решение оператора 2026-11-13; светодиод с
    прямым напряжением около 2 В)."""
    for rail, r, color in ((v12, "2k2", "green"), (v5, "1k", "green"), (v3_fm, "1k", "Vf 2V")):
        a = Net(f"LED_{rail.name.strip('+')}")
        R(r, rail, a)
        led = Part("Device", "LED", value=f"{rail.name} {color}", footprint="LED_THT:LED_D3.0mm")
        led["A"] += a
        led["K"] += gnd
    test_points([v12, v5, gnd])

    # Подсветка кнопки питания на корпусе, 12 В (со слов оператора). Есть ли в
    # кнопке свой резистор - неизвестно, поэтому R24 обязателен: (12 - 2) / 1k
    # = 10 мА, 0,1 Вт. Ref задан явно и со своим ref_prefix (см. C27 в tuner()):
    # R23 занят решением 2026-11-13 под сигнальную плату.
    btn_led = Net("BTN_LED")
    r = Part("Device", "R", value="1k", footprint=FP_R, ref_prefix="RX", ref="R24")
    r[1] += v12
    r[2] += btn_led
    j = Part("Connector", "Screw_Terminal_01x02", ref="J20", value="BTN LED 12V", footprint=FP_TERM2_P5)
    j[1] += btn_led
    j[2] += gnd


@subcircuit
def indication_signal():
    """Сигнальная плата: контрольные точки."""
    # TP4 - на узле питания тюнера после R23 (профиль board-signal.md).
    nets = [v3_tuner, pwr_sense, Net.get("SUM_L"), Net.get("SUM_R"), gnd]
    assert all(nets), "indication_signal() вызывать после микшера"
    test_points(nets)


# ---------------------------------------------------------------- связи между платами
# Две платы — питание и сигнальная (docs/33, §15; площадки усилителей нет с
# 2026-11-13: усилитель — готовый стерео-модуль TPA3116). Провод между
# платами — это одна цепь, соединяющая разъём одной платы с разъёмом другой;
# так нетлист и схема остаются цельными, а make_boards.py раздаёт детали по
# платам.


@subcircuit
def links_power():
    """Плата питания: 12 В на модуль усилителя; 5 В, признак 12 В и 3,3 В
    тюнера на сигнальную плату."""
    j = Part("Connector", "Screw_Terminal_01x02", ref="J13", value="12V to AMP", footprint=FP_TERM2_P5)
    j[1] += v12
    j[2] += gnd
    j = Part("Connector", "Screw_Terminal_01x04", ref="J14", value="TO SIGNAL", footprint=FP_TERM4_P5)
    j[1] += v5
    j[2] += gnd
    j[3] += pwr_sense
    j[4] += v3_fm       # контакт 4 - решение оператора 2026-11-13 (база промптов, п. 3А)


@subcircuit
def links_signal():
    """Сигнальная плата: питание с платы питания; звук — на вход готового
    стерео-модуля усилителя TPA3116 (INL, GND, INR). Порядок контактов —
    база промптов, п. 3А."""
    j = Part("Connector", "Screw_Terminal_01x04", ref="J15", value="FROM POWER", footprint=FP_TERM4_P5)
    j[1] += v5
    j[2] += gnd
    j[3] += pwr_sense
    j[4] += v3_fm       # 3,3 В тюнера с платы питания (LDO U2 переехал туда 2026-11-13)
    j = Part("Connector", "Screw_Terminal_01x03", ref="J16", value="AMP IN", footprint=FP_TERM3_P5)
    j[1] += amp_l
    j[2] += gnd
    j[3] += amp_r


FP_TACT_12 = "hybrid-radio:SW_Tact_12x12_K2-1103DP"


@subcircuit
def presets():
    """Плата кнопок пресетов (своя с 2026-11-20, профиль board-presets.md):
    8 тактовых кнопок K2-1103DP-M4SW-04 замыкают BTN_P1...BTN_P8 на GND.
    J21 - ответная часть J7 сигнальной платы, JST XH 9: 1 - GND, 2...9 -
    кнопки 1...8 (база промптов п. 3А, кабель 1 к 1). Вывод 1 кнопки -
    площадки «1» посадочного места (пара через 12,5 мм, замкнутая всегда, -
    повторный замер оператора 2026-12-14), вывод 2 - площадки «2»."""
    j = Part("Connector_Generic", "Conn_01x09", ref="J21", value="PRESETS 1-8", footprint=xh(9))
    j[1] += gnd
    for i in range(1, 9):
        line = Net.get(f"BTN_P{i}")
        j[i + 1] += line
        sw = Part("Switch", "SW_Push", value="K2-1103DP-M4SW-04", footprint=FP_TACT_12, **_ref(f"SW{i}"))
        sw[1] += line
        sw[2] += gnd


# Крепёжные отверстия M3 ставятся в редакторе платы, а не здесь: деталь без
# выводов роняет раскладку схемы в SKiDL 2.3.0 (schematics/place.py, ветка
# «floating parts» создаёт Pin() без part).


# ---------------------------------------------------------------- сборка
# Порядок вызовов задаёт автонумерацию. Номера снятых деталей пропускаются
# (skip_refs), чтобы остальные обозначения остались прежними.
power_input()
supply_5v()
supply_3v3_tuner()
tuner()
dac()
mixer_channel(tuner_l, dac_l, amp_l, "L")
skip_refs("C", 3)       # C15 (вход "минус" HW-327), C16, C17 (усилитель L) сняты
mixer_channel(tuner_r, dac_r, amp_r, "R")
skip_refs("C", 3)       # C19, C20, C21 сняты
skip_refs("R", 3)       # R13, R15 сняты; R14 задан явно в dac()
expander()
controls()
ribbon()
indication_power()
indication_signal()
links_power()
links_signal()
tuner_relay()           # после микшера (нужны SUM_*, MIX_*); все обозначения явные
supervisor()            # U6, R33-R38, C29, C30 - явные (решение оператора 2026-11-28)
presets()              # последней: обозначения J21, SW1-SW8 новые (база п. 5.4)

if __name__ == "__main__":
    ERC()
    generate_netlist(file_=str(KICAD_DIR / "Hybryd Radio.net"))
    if "--schematic" in sys.argv:
        generate_schematic(filepath=str(KICAD_DIR), top_name="Hybryd Radio",
                           title="IP-Radio carrier board", auto_stub=True,
                           # Только метки цепей, без проводов: при разводке проводов
                           # SKiDL 2.3.0 укладывает их поверх друг друга и замыкает
                           # цепи (поймано compare_netlists.py, 2026-10-01).
                           auto_stub_fanout=1, auto_stub_max_wire_pins=1)
