"""Сценарии и разбор результатов: моменты отказов узлов и запас каждого шага прошивки."""
from electrical import simulate
from firmware_model import run_firmware
from params import Params


def psu_off_at(t_off):
    return lambda t: t < t_off


def psu_on_at(t_on):
    return lambda t: t >= t_on


def psu_glitch(t_off, dur):
    return lambda t: not (t_off <= t < t_off + dur)


def off_deadlines(tr, p: Params, t_off: float):
    """Моменты (от пропадания БП), когда узлы перестают работать."""
    f = tr.first
    rel = lambda x: None if x is None else x - t_off
    return {
        "sense_below_vih": rel(f(tr.vsense < p.vih, t_off)),
        "sense_below_vil": rel(f(tr.vsense < p.vil, t_off)),
        "dac_fail": rel(f(tr.v5 < p.dac_vmin, t_off)),
        "tuner_fail": rel(f(tr.vtuner < p.tuner_vmin, t_off)),
        "amp_off": rel(f(~tr.amp_on, t_off)),
        "p4_brownout": rel(f(~tr.p4_ok, t_off)),
        "boost_on": rel(f(tr.boost_on, t_off)),
    }


def shutdown_margins(fw, dl, t_off):
    """Запас (мс) = срок узла - момент завершения шага. Отрицательный - не успели."""
    def m(step, deadline):
        ts = fw.t_of(step, t_off)
        if ts is None:
            return None
        if deadline is None:
            return float("inf")
        return (t_off + deadline - ts) * 1e3
    return {
        "MUTE до отказа ЦАП": m("MUTE", dl["dac_fail"]),
        "TUNER_OFF до отказа тюнера": m("TUNER_OFF", dl["tuner_fail"]),
        "I2S_STOP до отказа ЦАП (F-02)": m("I2S_STOP", dl["dac_fail"]),
        "SAVE до сброса P4": m("SAVE", dl["p4_brownout"]),
        "PERIPH_OFF до сброса P4": m("PERIPH_OFF", dl["p4_brownout"]),
    }


def run_off(p: Params, thr: float, t_off=0.01, t_end=0.4):
    tr = simulate(p, psu_off_at(t_off), t_end)
    fw = run_firmware(tr, p, thr)
    dl = off_deadlines(tr, p, t_off)
    return tr, fw, dl, shutdown_margins(fw, dl, t_off)


def run_on(p: Params, thr: float, t_on=0.05, t_end=1.2):
    tr = simulate(p, psu_on_at(t_on), t_end, init_on=False)
    fw = run_firmware(tr, p, thr, start_state="SLEEP")
    return tr, fw
