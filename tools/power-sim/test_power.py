"""Тесты сценариев включения/выключения. Запуск: python -m pytest -q test_power.py

Тест помечен ожидаемым падением (xfail), если он показывает проблему схемы,
которую модель воспроизводит: так видно, что он падает, и почему.
"""
import numpy as np
import pytest

from params import Params, LOAD_SCENARIOS
from scenarios import run_off, run_on, psu_glitch, off_deadlines
from electrical import simulate
from firmware_model import run_firmware

P = Params()
THRS = {"порог VIH": P.vih, "порог VIL": P.vil}


def pkey(d):
    return "-".join(f"{k}={v}" for k, v in d.items())


# ---------------- выключение ----------------

@pytest.mark.parametrize("load", list(LOAD_SCENARIOS))
def test_shutdown_audio_steps_meet_deadlines(load):
    """Порог вывода у VIH, P4 переходит на аккумулятор без провала:
    MUTE, TUNER_OFF и I2S_STOP успевают до отказа ЦАП и тюнера."""
    p = P.with_(p4_path="seamless", **LOAD_SCENARIOS[load])
    tr, fw, dl, m = run_off(p, P.vih)
    assert not fw.reset_by_brownout
    assert m["MUTE до отказа ЦАП"] > 0, (dl, m)
    assert m["TUNER_OFF до отказа тюнера"] > 0, (dl, m)
    assert m["I2S_STOP до отказа ЦАП (F-02)"] > 0, (dl, m)


@pytest.mark.xfail(strict=True, reason=(
    "Делитель 39k/12k: гарантированный 0 на выводе (< VIL 0,825 В) только при шине < 3,5 В. "
    "После отключения усилителя шина разряжается только через светодиод D3 (секунды), "
    "на выводе долго держится зона между VIL и VIH. Если реальный порог вывода у VIL, "
    "пропадание обнаруживается только через ~0,52 с, когда ЦАП уже без питания. Нужен компаратор/супервизор с гистерезисом."))
@pytest.mark.parametrize("load", list(LOAD_SCENARIOS))
def test_detection_guaranteed_at_worst_threshold(load):
    p = P.with_(p4_path="seamless", **LOAD_SCENARIOS[load])
    tr, fw, dl, m = run_off(p, P.vil)
    assert fw.t_of("MUTE") is not None and m["MUTE до отказа ЦАП"] > 0, (dl, m)


@pytest.mark.parametrize("load", list(LOAD_SCENARIOS))
def test_shutdown_reaches_sleep_seamless(load):
    """Переход P4 на аккумулятор без провала: прошивка доходит до сна."""
    p = P.with_(p4_path="seamless", **LOAD_SCENARIOS[load])
    tr, fw, dl, m = run_off(p, P.vih)
    assert "DEEP_SLEEP" in fw.names()
    assert all(v is None or v > 0 for v in m.values()), m


@pytest.mark.xfail(reason="H1: бустер включается только когда USB 5 В < порога Q5; "
                          "до этого VCC_5V проваливается ниже p4_min -> сброс P4. Проверить на железе.",
                   strict=True)
@pytest.mark.parametrize("load", list(LOAD_SCENARIOS))
def test_shutdown_reaches_sleep_gap(load):
    p = P.with_(p4_path="gap", **LOAD_SCENARIOS[load])
    tr, fw, dl, m = run_off(p, P.vih)
    assert not fw.reset_by_brownout


@pytest.mark.xfail(strict=True, reason=(
    "Гипотеза 'diode': VCC_5V ~ VBAT-0,4 = 3,4 В ниже допущенного p4_min 3,6 В -> сброс P4. "
    "Исход зависит от того, держит ли MP1658 3,27 В при 3,4 В на входе - не проверено."))
@pytest.mark.parametrize("load", list(LOAD_SCENARIOS))
def test_shutdown_reaches_sleep_diode(load):
    p = P.with_(p4_path="diode", **LOAD_SCENARIOS[load])
    tr, fw, dl, m = run_off(p, P.vih)
    assert not fw.reset_by_brownout


def test_sense_detects_before_5v_drops():
    """PWR_SENSE на краю VIH (~10,5 В на шине) срабатывает раньше, чем наш 5 В выходит из регулирования."""
    for load in LOAD_SCENARIOS:
        p = P.with_(p4_path="seamless", **LOAD_SCENARIOS[load])
        tr, fw, dl, m = run_off(p, P.vih)
        assert dl["sense_below_vih"] < dl["dac_fail"], (load, dl)


# ---------------- провалы и возврат во время выключения ----------------

def test_short_glitch_below_debounce_is_ignored():
    """Провал БП на 0,5 мс: шина не успевает упасть до порога - выключения нет."""
    p = P.with_(p4_path="seamless")
    tr = simulate(p, psu_glitch(0.01, 0.5e-3), 0.1)
    fw = run_firmware(tr, p, P.vih)
    assert "LOSS_CONFIRMED" not in fw.names()


def test_power_returns_during_shutdown_restarts_not_sleeps():
    """12 В вернулись, пока шло сохранение: перезапуск, а не сон с вечным ожиданием."""
    p = P.with_(p4_path="seamless", p_amp=20.0)
    tr = simulate(p, psu_glitch(0.01, 0.012), 1.5)
    fw = run_firmware(tr, p, P.vih)
    n = fw.names()
    assert "LOSS_CONFIRMED" in n
    assert "DEEP_SLEEP" not in n
    assert "RESTART_POWER_BACK" in n
    assert n[-1] == "UNMUTE"


# ---------------- включение ----------------

@pytest.mark.parametrize("thr", list(THRS))
@pytest.mark.parametrize("ramp", [5e-3, 20e-3, 100e-3])
def test_wake_order_and_rails(thr, ramp):
    """Пробуждение: тюнер настраивается только при живом +3V3_FM, звук включается последним."""
    p = P.with_(p4_path="seamless", psu_ramp=ramp)
    tr, fw = run_on(p, THRS[thr])
    n = fw.names()
    assert n[0] == "WAKE" and n[-1] == "UNMUTE", n
    t_init = fw.t_of("TUNER_INIT")
    i = int(t_init / (tr.t[1] - tr.t[0]))
    assert tr.vtuner[i] >= p.tuner_vmin
    assert tr.v5[i] >= p.dac_vmin
    assert fw.t_of("UNMUTE") >= fw.t_of("TUNER_INIT")


def test_slow_noisy_ramp_wakes_once():
    """Медленный рост 12 В (1 с) с шумом 50 мВ на входе: одно пробуждение, без дребезга."""
    p = P.with_(p4_path="seamless", psu_ramp=1.0)
    tr = simulate(p, lambda t: t >= 0.05, 2.0, init_on=False)
    rng = np.random.default_rng(1)
    noise = rng.normal(0, 0.05, tr.t.size)
    fw = run_firmware(tr, p, (P.vih + P.vil) / 2, start_state="SLEEP", noise=noise)
    n = fw.names()
    assert n.count("WAKE") == 1, n
    assert n[-1] == "UNMUTE"


def test_boot_on_battery_without_12v_goes_back_to_sleep():
    """Вставили аккумулятор без 12 В: загрузились, звук не включаем, спим."""
    p = P.with_(p4_path="seamless")
    tr = simulate(p, lambda t: False, 1.0, init_on=False)
    fw = run_firmware(tr, p, P.vih, start_state="BOOT")
    n = fw.names()
    assert "NO_POWER_SLEEP" in n and "UNMUTE" not in n and "TUNER_INIT" not in n


# ---------------- F-01: подпитка тюнера по I2C ----------------

def tuner_pin_violation(tr, p, buffer: bool):
    """Время (мс), когда на SDA/SCL тюнера напряжение выше VDD+0,3 В (предел даташита RDA5807M, с. 6)."""
    vdd = tr.vtuner
    if buffer:
        # TCA9617B: подтяжки стороны B к +3V3_FM, при снятом VCCB линии в высоком импедансе
        v_pin = np.where(tr.v3fm >= 2.0, vdd, 0.0)
    else:
        v_pin = np.where(tr.p4_ok, 3.27, 0.0)   # подтяжки 2,2 кОм к ESP_3V3 (MP1658, 3,27 В)
    bad = v_pin > vdd + 0.3
    return bad.sum() * (tr.t[1] - tr.t[0]) * 1e3


def test_f01_without_buffer_violates():
    p = P.with_(p4_path="seamless")
    tr, fw, dl, m = run_off(p, P.vih, t_end=0.4)
    assert tuner_pin_violation(tr, p, buffer=False) > 0


def test_f01_with_tca9617b_no_violation():
    p = P.with_(p4_path="seamless")
    tr, fw, dl, m = run_off(p, P.vih, t_end=0.4)
    assert tuner_pin_violation(tr, p, buffer=True) == 0


# ---------------- предлагаемое исправление: супервизор 12 В с гистерезисом ----------------

def supervised(tr, fall=10.0, rise=11.0):
    """Цифровой выход компаратора/супервизора по шине 12 В: 3,3 В / 0 В, гистерезис fall..rise.
    Пороги - предложение, не выбранная микросхема."""
    out = np.empty_like(tr.v12)
    state = tr.v12[0] >= rise
    for i, v in enumerate(tr.v12):
        state = (v >= fall) if state else (v >= rise)
        out[i] = 3.3 if state else 0.0
    tr.vsense = out
    return tr


@pytest.mark.parametrize("load", list(LOAD_SCENARIOS))
def test_supervisor_detects_and_meets_deadlines(load):
    from scenarios import psu_off_at
    p = P.with_(p4_path="seamless", **LOAD_SCENARIOS[load])
    tr = supervised(simulate(p, psu_off_at(0.01), 0.4))
    fw = run_firmware(tr, p, 1.65)
    dl = off_deadlines(tr, p, 0.01)
    t_mute, t_i2s = fw.t_of("MUTE"), fw.t_of("I2S_STOP")
    assert t_mute is not None and t_mute < 0.01 + dl["dac_fail"]
    assert t_i2s < 0.01 + dl["dac_fail"]
    assert "DEEP_SLEEP" in fw.names()


def test_supervisor_wake_once():
    p = P.with_(p4_path="seamless", psu_ramp=1.0)
    tr = supervised(simulate(p, lambda t: t >= 0.05, 2.0, init_on=False))
    fw = run_firmware(tr, p, 1.65, start_state="SLEEP")
    n = fw.names()
    assert n.count("WAKE") == 1 and n[-1] == "UNMUTE", n


# ---------------- TPS3808G01 по даташиту SBVS050N (август 2026) ----------------
# SENSE: делитель 39k/10k от PWR_SENSE (источник: делитель 39k/12k платы питания, Rth 9,18 кОм).
# VIT 0,405 В +-2 %, гистерезис 1,5 % тип., RESET: спад 20 мкс, возврат через td = 300 мс (CT через резистор к VDD).

K_SENSE = (12 / 51) * 10e3 / (39e3 * 12e3 / 51e3 + 39e3 + 10e3)   # В на SENSE на 1 В шины


def tps3808(tr, vit=0.405, hys=0.015, td=0.300, tprop=20e-6):
    dt = tr.t[1] - tr.t[0]
    vsen = tr.v12 * K_SENSE
    out = np.empty_like(vsen)
    ok = vsen[0] >= vit * (1 + hys)
    below_since = None
    above_since = None
    for i, v in enumerate(vsen):
        if ok:
            if v < vit:
                below_since = i if below_since is None else below_since
                if (i - below_since) * dt >= tprop:
                    ok, above_since = False, None
            else:
                below_since = None
        else:
            if v >= vit * (1 + hys):
                above_since = i if above_since is None else above_since
                if (i - above_since) * dt >= td:
                    ok = True
            else:
                above_since = None
        out[i] = 3.27 if ok else 0.0
    tr.vsense = out
    return tr


def test_tps3808_threshold_math():
    """Порог по шине 12 В: 0,405 / K = 10,01 В; с допуском VIT +-2 % - 9,81...10,21 В."""
    v_fall = 0.405 / K_SENSE
    assert 9.9 < v_fall < 10.1, v_fall
    assert 0.405 * 1.02 / K_SENSE < 10.3


@pytest.mark.parametrize("load", list(LOAD_SCENARIOS))
@pytest.mark.parametrize("vit", [0.405 * 0.98, 0.405, 0.405 * 1.02])
def test_tps3808_shutdown(load, vit):
    from scenarios import psu_off_at
    p = P.with_(p4_path="seamless", **LOAD_SCENARIOS[load])
    tr = tps3808(simulate(p, psu_off_at(0.01), 0.4), vit=vit)
    fw = run_firmware(tr, p, 1.65)
    dl = off_deadlines(tr, p, 0.01)
    assert fw.t_of("I2S_STOP") < 0.01 + dl["dac_fail"]
    assert fw.names()[-1] == "DEEP_SLEEP"


@pytest.mark.parametrize("ramp", [5e-3, 0.1, 1.0])
def test_tps3808_wake_once(ramp):
    p = P.with_(p4_path="seamless", psu_ramp=ramp, debounce_on=20e-3)
    tr = tps3808(simulate(p, lambda t: t >= 0.05, 2.5, init_on=False))
    fw = run_firmware(tr, p, 1.65, start_state="SLEEP")
    n = fw.names()
    assert n.count("WAKE") == 1 and n[-1] == "UNMUTE", n
    # пробуждение не раньше, чем шина 12 В выше порога 300 мс (td)
    t_wake = fw.t_of("WAKE")
    i = int(t_wake / (tr.t[1] - tr.t[0]))
    assert tr.v12[i] > 10.0


def test_tps3808_ignores_short_glitch():
    p = P.with_(p4_path="seamless")
    tr = tps3808(simulate(p, psu_glitch(0.01, 0.5e-3), 0.2))
    fw = run_firmware(tr, p, 1.65)
    assert "LOSS_CONFIRMED" not in fw.names()
