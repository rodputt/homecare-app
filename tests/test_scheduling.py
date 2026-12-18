"""Regras puras do motor de agenda (sem banco)."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from homecare.scheduling import (CandidateInfo, ShiftInfo, Slot, Window, check_candidate, expand_slots,
                                 fits_availability, parse_hhmm, rank_candidates, week_bounds)

TZ = ZoneInfo("America/Sao_Paulo")
ALL_WEEK = [Window(d, 0, 1440) for d in range(1, 8)]


def at(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=TZ)


def cg(cid=1, **kw):
    base = dict(caregiver_id=cid, name=f"C{cid}", category="cuidador", availability=list(ALL_WEEK))
    base.update(kw)
    return CandidateInfo(**base)


def test_parse_hhmm():
    assert parse_hhmm("07:30") == 450
    assert parse_hhmm("24:00") == 1440
    for bad in ("7h", "25:00", "24:30", "10:60", None):
        with pytest.raises(ValueError):
            parse_hhmm(bad)


def test_expand_weekly_slots_and_validity():
    # 2027-01-04 é segunda-feira.
    slots = [Slot(1, 1, 7 * 60, 720, "cuidador"), Slot(2, 3, 19 * 60, 720, "cuidador", headcount=2,
                                                       valid_to=date(2027, 1, 6))]
    occ = expand_slots(slots, date(2027, 1, 4), date(2027, 1, 17), TZ)
    mondays = [o for o in occ if o.slot_id == 1]
    assert [o.starts_at for o in mondays] == [at(2027, 1, 4, 7), at(2027, 1, 11, 7)]
    wednesdays = [o for o in occ if o.slot_id == 2]
    assert [o.seq for o in wednesdays] == [1, 2]  # headcount 2, e só na primeira semana (valid_to)


def test_overnight_shift_ends_next_day():
    occ = expand_slots([Slot(1, 5, 19 * 60, 720, "cuidador")], date(2027, 1, 8), date(2027, 1, 8), TZ)
    assert occ[0].starts_at == at(2027, 1, 8, 19)
    assert occ[0].ends_at == at(2027, 1, 9, 7)


def test_availability_split_at_midnight():
    windows = [Window(5, 19 * 60, 1440), Window(6, 0, 7 * 60)]  # sexta 19-24h e sábado 0-7h
    assert fits_availability(windows, at(2027, 1, 8, 19), at(2027, 1, 9, 7), TZ)
    assert not fits_availability(windows[:1], at(2027, 1, 8, 19), at(2027, 1, 9, 7), TZ)
    assert not fits_availability([], at(2027, 1, 8, 8), at(2027, 1, 8, 9), TZ)


def test_category_coverage():
    shift = ShiftInfo(at(2027, 1, 4, 8), at(2027, 1, 4, 12), "tecnico_enfermagem")
    assert "categoria" in check_candidate(shift, cg(category="cuidador"), TZ).blockers[0]
    assert check_candidate(shift, cg(category="enfermeiro"), TZ).eligible
    shift_cuidador = ShiftInfo(at(2027, 1, 4, 8), at(2027, 1, 4, 12), "cuidador")
    assert check_candidate(shift_cuidador, cg(category="tecnico_enfermagem"), TZ).eligible
    assert not check_candidate(shift_cuidador, cg(category="enfermeiro"), TZ).eligible


def test_overlap_time_off_and_inactive():
    shift = ShiftInfo(at(2027, 1, 4, 8), at(2027, 1, 4, 12), "cuidador")
    assert any("mesmo horário" in b for b in check_candidate(
        shift, cg(shifts=[(at(2027, 1, 4, 11), at(2027, 1, 4, 13))]), TZ).blockers)
    assert any("folga" in b for b in check_candidate(
        shift, cg(time_off=[(at(2027, 1, 3), at(2027, 1, 5))]), TZ).blockers)
    assert "cuidador inativo" in check_candidate(shift, cg(active=False), TZ).blockers


def test_weekly_limit_40h():
    # Já tem 36h na semana (4 plantões de 9h... dentro do limite diário de 9h aqui).
    busy = [(at(2027, 1, d, 8), at(2027, 1, d, 17)) for d in (4, 5, 6, 7)]
    c = cg(shifts=busy, max_daily_minutes=600)
    ok = ShiftInfo(at(2027, 1, 8, 8), at(2027, 1, 8, 12), "cuidador")
    assert check_candidate(ok, c, TZ).eligible  # 36h + 4h = 40h
    too_much = ShiftInfo(at(2027, 1, 8, 8), at(2027, 1, 8, 13), "cuidador")
    assert any("limite semanal" in b for b in check_candidate(too_much, c, TZ).blockers)
    # Plantão na semana seguinte não soma.
    next_week = ShiftInfo(at(2027, 1, 11, 8), at(2027, 1, 11, 13), "cuidador")
    assert check_candidate(next_week, c, TZ).eligible


def test_daily_limit_and_rest_between_workdays():
    c = cg(shifts=[(at(2027, 1, 4, 7), at(2027, 1, 4, 11))])
    # 4h + 4h no mesmo dia = 8h: ok.
    assert check_candidate(ShiftInfo(at(2027, 1, 4, 13), at(2027, 1, 4, 17), "cuidador"), c, TZ).eligible
    # 4h + 5h: passa de 8h na mesma jornada.
    assert any("jornada" in b for b in check_candidate(
        ShiftInfo(at(2027, 1, 4, 13), at(2027, 1, 4, 18), "cuidador"), c, TZ).blockers)
    # Plantão de 12h sozinho passa do limite diário padrão de 8h.
    assert any("limite diário" in b for b in check_candidate(
        ShiftInfo(at(2027, 1, 5, 7), at(2027, 1, 5, 19), "cuidador"), cg(), TZ).blockers)
    # Com descanso de 11h entre os plantões, são jornadas diferentes.
    c2 = cg(shifts=[(at(2027, 1, 4, 7), at(2027, 1, 4, 15))])
    assert check_candidate(ShiftInfo(at(2027, 1, 5, 2), at(2027, 1, 5, 10), "cuidador"), c2, TZ).eligible
    assert not check_candidate(ShiftInfo(at(2027, 1, 5, 1), at(2027, 1, 5, 9), "cuidador"), c2, TZ).eligible


def test_ranking_prefers_preferred_then_continuity_then_distance():
    shift = ShiftInfo(at(2027, 1, 4, 8), at(2027, 1, 4, 12), "cuidador", -23.55, -46.63, preferred_caregiver_id=3)
    far = cg(1, lat=-23.70, lng=-46.80)
    near = cg(2, lat=-23.56, lng=-46.64)
    preferred = cg(3, lat=-23.90, lng=-46.90)
    continuity = cg(4, lat=-23.70, lng=-46.80, past_visits_to_patient=5)
    blocked = cg(5, category="enfermeiro")
    order = [v.caregiver_id for v in rank_candidates(shift, [far, near, preferred, continuity, blocked], TZ)]
    assert order[0] == 3
    assert order.index(4) < order.index(1)
    assert order.index(2) < order.index(1)
    assert order[-1] == 5


def test_week_bounds_monday_to_monday():
    w0, w1 = week_bounds(at(2027, 1, 10, 23), TZ)  # domingo
    assert (w0, w1) == (at(2027, 1, 4), at(2027, 1, 11))
