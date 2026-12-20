"""Regras puras do motor de agenda: sem banco, sem Flask, fáceis de testar.

- expand_slots(): transforma o plano semanal em ocorrências concretas (plantões) num intervalo de datas.
- check_candidate(): diz se um cuidador pode assumir um plantão e, se não pode, por quê.
- rank_candidates(): ordena os cuidadores elegíveis (preferido, continuidade, distância, carga).

Convenções: dia da semana ISO (1 = segunda ... 7 = domingo); hora do dia em minutos desde 00:00.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

CATEGORIES = ("cuidador", "tecnico_enfermagem", "enfermeiro", "diarista")

# Linha de serviço de cada categoria: o mesmo motor atende cuidado (Eça Home Care) e limpeza (Eça Cleaner).
LINE_OF = {"cuidador": "care", "tecnico_enfermagem": "care", "enfermeiro": "care", "diarista": "cleaning"}
LINES = ("care", "cleaning")
CARE_CATEGORIES = tuple(c for c in CATEGORIES if LINE_OF[c] == "care")

# Limpeza: diarista que vai mais de 2 dias por semana na mesma casa pode virar empregada doméstica
# daquela casa (LC 150/2015, art. 1º). O motor bloqueia o 3º dia; o admin só passa com motivo.
MAX_CLEANING_DAYS_PER_HOME = 2

# Quem pode atender cada categoria de plantão. Técnico pode cobrir plantão de cuidador; enfermeiro cobre
# plantão de técnico. O inverso nunca: cuidador não executa atividade de enfermagem.
CAN_COVER: dict[str, frozenset[str]] = {
    "cuidador": frozenset({"cuidador", "tecnico_enfermagem"}),
    "tecnico_enfermagem": frozenset({"tecnico_enfermagem", "enfermeiro"}),
    "enfermeiro": frozenset({"enfermeiro"}),
    # Limpeza é outra linha: só diarista faz visita de limpeza, e diarista nunca entra em plantão de cuidado.
    "diarista": frozenset({"diarista"}),
}


def parse_hhmm(value: str) -> int:
    """'07:30' -> 450. Aceita '24:00' como fim do dia (1440)."""
    try:
        hh, mm = str(value).strip().split(":")
        h, m = int(hh), int(mm)
    except (ValueError, AttributeError):
        raise ValueError(f"horário inválido: {value!r} (use HH:MM)") from None
    if not (0 <= m < 60) or not (0 <= h <= 24) or (h == 24 and m != 0):
        raise ValueError(f"horário inválido: {value!r}")
    return h * 60 + m


def fmt_hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# ------------------------------------------------------------------------ plano semanal -> plantões

@dataclass(frozen=True)
class Slot:
    id: int
    weekday: int
    start_minute: int
    duration_minutes: int
    required_category: str
    headcount: int = 1
    valid_from: date | None = None
    valid_to: date | None = None


@dataclass(frozen=True)
class Occurrence:
    slot_id: int
    seq: int
    starts_at: datetime
    ends_at: datetime
    required_category: str


def expand_slots(slots: list[Slot], start: date, end: date, tz: ZoneInfo) -> list[Occurrence]:
    """Ocorrências de cada slot entre start e end (inclusive), respeitando a vigência do plano.

    O início é calculado no relógio local (07:00 é sempre 07:00, mesmo numa troca de horário de verão);
    o fim é início + duração, então um plantão de 12h que começa às 19:00 termina às 07:00 do dia seguinte.
    """
    out: list[Occurrence] = []
    day = start
    while day <= end:
        wd = day.isoweekday()
        for s in slots:
            if s.weekday != wd:
                continue
            if s.valid_from and day < s.valid_from:
                continue
            if s.valid_to and day > s.valid_to:
                continue
            begins = datetime.combine(day, time(s.start_minute // 60, s.start_minute % 60), tzinfo=tz)
            ends = begins + timedelta(minutes=s.duration_minutes)
            for seq in range(1, s.headcount + 1):
                out.append(Occurrence(s.id, seq, begins, ends, s.required_category))
        day += timedelta(days=1)
    out.sort(key=lambda o: (o.starts_at, o.slot_id, o.seq))
    return out


# ------------------------------------------------------------------------ elegibilidade e ranking

@dataclass
class Window:
    weekday: int
    start_minute: int
    end_minute: int


@dataclass
class CandidateInfo:
    caregiver_id: int
    name: str
    category: str
    active: bool = True
    lat: float | None = None
    lng: float | None = None
    # Localização ao vivo recente (o carregador só preenche se ainda está fresca).
    live_lat: float | None = None
    live_lng: float | None = None
    max_weekly_minutes: int = 2400
    max_daily_minutes: int = 480
    min_rest_minutes: int = 660
    availability: list[Window] = field(default_factory=list)
    time_off: list[tuple[datetime, datetime]] = field(default_factory=list)
    # Plantões já atribuídos (não cancelados) perto do plantão analisado: (início, fim).
    shifts: list[tuple[datetime, datetime]] = field(default_factory=list)
    past_visits_to_patient: int = 0
    # Dias (data local) em que ele já vai à mesma casa na semana do plantão analisado.
    days_at_patient: set[date] = field(default_factory=set)
    # Topou fazer visitas de companhia (conversa, consulta, mercado). Só quem topou recebe esse convite.
    does_companion: bool = False


@dataclass
class ShiftInfo:
    starts_at: datetime
    ends_at: datetime
    required_category: str
    patient_lat: float | None = None
    patient_lng: float | None = None
    preferred_caregiver_id: int | None = None
    # Plantão começando logo: vale a distância de onde o cuidador está agora, não da casa dele.
    use_live: bool = False
    # Visita de companhia (motivo preenchido): só para quem faz companhia.
    companion: bool = False


@dataclass
class Verdict:
    caregiver_id: int
    name: str
    eligible: bool
    blockers: list[str]
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    distance_km: float | None = None
    distance_from: str | None = None  # "home" (endereço do cuidador) ou "live" (onde ele está agora)
    week_minutes: int = 0

    def as_dict(self) -> dict:
        return {
            "caregiver_id": self.caregiver_id, "name": self.name, "eligible": self.eligible,
            "blockers": self.blockers, "score": round(self.score, 1), "reasons": self.reasons,
            "distance_km": None if self.distance_km is None else round(self.distance_km, 1),
            "distance_from": self.distance_from,
            "week_minutes": self.week_minutes,
        }


def minutes_between(a: datetime, b: datetime) -> int:
    return int((b - a).total_seconds() // 60)


def overlaps(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> bool:
    return a0 < b1 and b0 < a1


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def week_bounds(moment: datetime, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Segunda 00:00 até a segunda seguinte 00:00, no fuso local, da semana que contém `moment`."""
    local = moment.astimezone(tz)
    monday = local.date() - timedelta(days=local.isoweekday() - 1)
    begin = datetime.combine(monday, time(0, 0), tzinfo=tz)
    return begin, datetime.combine(monday + timedelta(days=7), time(0, 0), tzinfo=tz)


def clipped_minutes(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> int:
    lo, hi = max(a0, b0), min(a1, b1)
    return max(0, minutes_between(lo, hi))


def fits_availability(windows: list[Window], s0: datetime, s1: datetime, tz: ZoneInfo) -> bool:
    """O plantão inteiro cabe nas janelas de disponibilidade? Plantões que viram a meia-noite são
    divididos por dia local, e cada pedaço precisa caber numa janela daquele dia da semana."""
    if not windows:
        return False
    cur = s0.astimezone(tz)
    end = s1.astimezone(tz)
    while cur < end:
        next_midnight = datetime.combine(cur.date() + timedelta(days=1), time(0, 0), tzinfo=tz)
        piece_end = min(end, next_midnight)
        start_min = cur.hour * 60 + cur.minute
        end_min = 1440 if piece_end == next_midnight else piece_end.hour * 60 + piece_end.minute
        wd = cur.isoweekday()
        if not any(w.weekday == wd and w.start_minute <= start_min and end_min <= w.end_minute for w in windows):
            return False
        cur = piece_end
    return True


def workday_cluster(intervals: list[tuple[datetime, datetime]], min_rest: int) -> list[list[tuple[datetime, datetime]]]:
    """Agrupa plantões em jornadas: dois plantões com intervalo menor que o descanso mínimo entre
    jornadas (11h, CLT art. 66) pertencem à mesma jornada."""
    groups: list[list[tuple[datetime, datetime]]] = []
    for iv in sorted(intervals):
        if groups and minutes_between(groups[-1][-1][1], iv[0]) < min_rest:
            groups[-1].append(iv)
        else:
            groups.append([iv])
    return groups


def check_candidate(shift: ShiftInfo, c: CandidateInfo, tz: ZoneInfo) -> Verdict:
    blockers: list[str] = []
    if not c.active:
        blockers.append("cuidador inativo" if shift.required_category != "diarista" else "diarista inativa")
    if c.category not in CAN_COVER.get(shift.required_category, frozenset()):
        blockers.append(f"categoria {c.category} não atende plantão de {shift.required_category}")
    if shift.companion and not c.does_companion:
        blockers.append("não faz visitas de companhia")
    for t0, t1 in c.time_off:
        if overlaps(shift.starts_at, shift.ends_at, t0, t1):
            blockers.append("folga ou afastamento no período")
            break
    for a0, a1 in c.shifts:
        if overlaps(shift.starts_at, shift.ends_at, a0, a1):
            blockers.append("já tem plantão no mesmo horário")
            break
    if LINE_OF.get(shift.required_category) == "cleaning":
        days = c.days_at_patient | {shift.starts_at.astimezone(tz).date()}
        if len(days) > MAX_CLEANING_DAYS_PER_HOME:
            blockers.append(f"seria o {len(days)}º dia na mesma casa nesta semana (acima de "
                            f"{MAX_CLEANING_DAYS_PER_HOME} dias pode virar vínculo de doméstica)")
    if not fits_availability(c.availability, shift.starts_at, shift.ends_at, tz):
        blockers.append("fora da disponibilidade cadastrada")

    w0, w1 = week_bounds(shift.starts_at, tz)
    week = sum(clipped_minutes(a0, a1, w0, w1) for a0, a1 in c.shifts)
    added = clipped_minutes(shift.starts_at, shift.ends_at, w0, w1)
    if week + added > c.max_weekly_minutes:
        blockers.append(f"passaria do limite semanal ({(week + added) / 60:.1f}h de {c.max_weekly_minutes / 60:.0f}h)")

    for group in workday_cluster(c.shifts + [(shift.starts_at, shift.ends_at)], c.min_rest_minutes):
        if (shift.starts_at, shift.ends_at) in group:
            day_total = sum(minutes_between(a0, a1) for a0, a1 in group)
            if day_total > c.max_daily_minutes:
                if len(group) == 1:
                    blockers.append(f"plantão de {day_total / 60:.1f}h passa do limite diário de "
                                    f"{c.max_daily_minutes / 60:.0f}h")
                else:
                    blockers.append(f"jornada de {day_total / 60:.1f}h sem o descanso de "
                                    f"{c.min_rest_minutes / 60:.0f}h entre jornadas")
            break

    v = Verdict(c.caregiver_id, c.name, not blockers, blockers, week_minutes=week)
    if shift.patient_lat is not None and shift.patient_lng is not None:
        if shift.use_live and c.live_lat is not None and c.live_lng is not None:
            v.distance_km = haversine_km(c.live_lat, c.live_lng, shift.patient_lat, shift.patient_lng)
            v.distance_from = "live"
        elif c.lat is not None and c.lng is not None:
            v.distance_km = haversine_km(c.lat, c.lng, shift.patient_lat, shift.patient_lng)
            v.distance_from = "home"
    return v


def score(v: Verdict, shift: ShiftInfo, c: CandidateInfo) -> None:
    s = 0.0
    if shift.preferred_caregiver_id == c.caregiver_id:
        s += 1000
        v.reasons.append("preferido do cliente" if LINE_OF.get(shift.required_category) == "cleaning"
                         else "cuidador preferido do idoso")
    if c.past_visits_to_patient:
        s += min(c.past_visits_to_patient, 10) * 10
        v.reasons.append(f"já atendeu o idoso {c.past_visits_to_patient}x")
    if v.distance_km is not None:
        s -= v.distance_km * 2
        where = "agora" if v.distance_from == "live" else "de casa"
        v.reasons.append(f"{v.distance_km:.1f} km do idoso ({where})")
    s -= v.week_minutes / 60
    v.reasons.append(f"{v.week_minutes / 60:.1f}h na semana")
    if c.category != shift.required_category:
        s -= 50  # profissional mais qualificado (e mais caro) só se faltar o da categoria certa
        v.reasons.append("categoria acima da exigida")
    v.score = s


def rank_candidates(shift: ShiftInfo, candidates: list[CandidateInfo], tz: ZoneInfo) -> list[Verdict]:
    """Elegíveis primeiro, do maior para o menor score; depois os bloqueados, com os motivos."""
    verdicts = []
    for c in candidates:
        v = check_candidate(shift, c, tz)
        if v.eligible:
            score(v, shift, c)
        verdicts.append(v)
    return sorted(verdicts, key=lambda v: (not v.eligible, -v.score, v.name))
