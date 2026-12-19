"""Localização: endereço vira coordenada, posição ao vivo do cuidador, quem está perto e distância no check-in."""
from __future__ import annotations

from datetime import timedelta

import pytest

from homecare import geo
from tests.test_api import make_caregiver, make_patient
from tests.test_whatsapp import ANA, extra_shift, sim, team  # noqa: F401  (fixture)

# Pontos em São Paulo: casa do idoso (make_patient), um ponto a ~1 km e outro a ~10 km.
HOME = (-23.55, -46.63)
NEAR = (-23.559, -46.63)
FAR = (-23.64, -46.63)


@pytest.fixture()
def fake_map(monkeypatch):
    calls = []

    def fetch(query):
        calls.append(query)
        return None if "Lugar Nenhum" in query else (-23.5615, -46.6820)

    monkeypatch.setenv("GEOCODER", "nominatim")
    monkeypatch.setattr(geo, "_fetch", fetch)
    geo._cache.clear()
    return calls


def test_address_is_geocoded_on_save(api, fake_map):
    r = api.post("/patients", {"name": "Dona Maria", "address": "Rua Cardeal Arcoverde, 100, Pinheiros"})
    assert r.status_code == 201, r.json
    assert (r.json["lat"], r.json["lng"], r.json["geo_source"]) == (-23.5615, -46.6820, "address")
    assert r.json["geo_warning"] is None and fake_map[-1].endswith(", Brasil")

    r = api.patch(f"/patients/{r.json['id']}", {"lat": -23.5, "lng": -46.6})
    assert r.json["geo_source"] == "manual"
    r = api.patch(f"/patients/{r.json['id']}", {"address": "Rua de Lugar Nenhum, 1"})
    assert "não encontrei" in r.json["geo_warning"] and r.json["lat"] == -23.5

    r = api.post("/caregivers", {"name": "Bia", "phone": "+5511900000009", "category": "cuidador",
                                 "address": "Rua Augusta, 900"})
    assert r.status_code == 201 and r.json["geo_source"] == "address" and r.json["lat"] == -23.5615
    assert api.post("/patients", {"name": "X", "lat": -23.5}).status_code == 422


def test_live_location_and_nearby(app, api, db, agency):
    pid = make_patient(api)
    near_home = make_caregiver(api, "Bia Perto", "+5511900000001", lat=NEAR[0], lng=NEAR[1])
    far_home = make_caregiver(api, "Caio Longe", "+5511900000002", lat=FAR[0], lng=FAR[1])
    make_caregiver(api, "Duda Técnica", "+5511900000003", category="tecnico_enfermagem", coren="SP-1",
                   lat=FAR[0], lng=FAR[1])

    rows = api.get(f"/patients/{pid}/nearby").json["caregivers"]
    assert [r["name"] for r in rows][0] == "Bia Perto" and rows[0]["distance_from"] == "home"
    assert 0.8 < rows[0]["distance_km"] < 1.2
    only_tech = api.get(f"/patients/{pid}/nearby?category=tecnico_enfermagem").json["caregivers"]
    assert [r["name"] for r in only_tech] == ["Duda Técnica"]

    # Caio liga o compartilhamento e está na porta do idoso: passa à frente.
    from tests.conftest import Api
    db.query("UPDATE users SET status = 'active' WHERE id = %s", (far_home,))
    caio = Api(app.test_client()).login(far_home)
    assert caio.get("/my/location").json["share_location"] is False
    r = caio.post("/my/location", {"lat": HOME[0], "lng": HOME[1] + 0.001, "accuracy": 15})
    assert r.status_code == 200 and r.json["share_location"] and r.json["fresh"], r.json
    rows = api.get(f"/patients/{pid}/nearby").json["caregivers"]
    assert rows[0]["name"] == "Caio Longe" and rows[0]["distance_from"] == "live" and rows[0]["live_km"] < 0.2
    assert rows[0]["home_km"] > 9 and rows[0]["live_source"] == "app"

    # Localização velha não vale: volta a contar a casa.
    db.query("UPDATE caregivers SET last_seen_at = now() - interval '5 hours' WHERE user_id = %s", (far_home,))
    assert api.get(f"/patients/{pid}/nearby").json["caregivers"][0]["name"] == "Bia Perto"

    # Desligar apaga a posição.
    r = caio.c.delete("/api/v1/my/location", json={})
    assert r.status_code == 200 and r.json["share_location"] is False
    assert db.query("SELECT last_lat FROM caregivers WHERE user_id = %s", (far_home,))[0]["last_lat"] is None
    assert caio.post("/my/location", {"lat": 1}).status_code == 422
    assert caio.get(f"/patients/{pid}/nearby").status_code == 403
    assert near_home


def test_candidates_use_live_location_only_for_shifts_starting_soon(app, api, db, team):
    db.query("UPDATE caregivers SET lat = %s, lng = %s WHERE user_id = %s", (FAR[0], FAR[1], team["ana"]))
    from tests.conftest import Api
    Api(app.test_client()).login(team["ana"]).post("/my/location", {"lat": NEAR[0], "lng": NEAR[1]})

    soon = extra_shift(api, team["pid"], timedelta(hours=1))
    later = extra_shift(api, team["pid"], timedelta(days=2))
    c_soon = api.get(f"/shifts/{soon}/candidates").json[0]
    c_later = api.get(f"/shifts/{later}/candidates").json[0]
    assert c_soon["distance_from"] == "live" and c_soon["distance_km"] < 2
    assert any("(agora)" in r for r in c_soon["reasons"])
    assert c_later["distance_from"] == "home" and c_later["distance_km"] > 9


def test_checkin_distance_and_whatsapp_location(app, api, db, team):
    from tests.conftest import Api
    ana = Api(app.test_client()).login(team["ana"])
    sid = extra_shift(api, team["pid"], timedelta(minutes=10))
    api.post(f"/shifts/{sid}/assign", {"caregiver_id": team["ana"], "confirmed": True})
    r = ana.post(f"/shifts/{sid}/check-in", {"lat": NEAR[0], "lng": NEAR[1]})
    assert r.status_code == 200 and 900 < r.json["distance_m"] < 1100, r.json
    att = db.query("SELECT check_in_distance_m FROM attendances WHERE shift_id = %s", (sid,))[0]
    assert att["check_in_distance_m"] == r.json["distance_m"]
    cg = db.query("SELECT last_source, last_lat FROM caregivers WHERE user_id = %s", (team["ana"],))[0]
    assert cg["last_source"] == "checkin" and cg["last_lat"] == NEAR[0]

    rec = api.get(f"/shifts/{sid}/record").json
    assert rec["attendance"]["check_in_distance_m"] == r.json["distance_m"]


def test_whatsapp_location_without_shift_updates_live(api, db, team):
    assert "Recebi sua localização" in sim(api, ANA, lat=NEAR[0], lng=NEAR[1])[0]
    cg = db.query("SELECT last_source, last_seen_at FROM caregivers WHERE user_id = %s", (team["ana"],))[0]
    assert cg["last_source"] == "whatsapp" and cg["last_seen_at"] is not None
    rows = api.get(f"/patients/{team['pid']}/nearby").json["caregivers"]
    assert rows[0]["distance_from"] == "live" and rows[0]["live_source"] == "whatsapp"


def test_shift_tracking_does_not_turn_sharing_on(app, api, db, team):
    """O app acompanha só o plantão: não liga o compartilhamento e, fora do plantão, o servidor recusa."""
    from tests.conftest import Api
    sid = extra_shift(api, team["pid"], timedelta(minutes=5))
    assert api.post(f"/shifts/{sid}/assign", {"caregiver_id": team["ana"], "confirmed": True}).status_code == 200
    ana = Api(app.test_client()).login(team["ana"])
    here = {"lat": HOME[0], "lng": HOME[1], "accuracy": 10, "shift": True}
    assert ana.post("/my/location", here).status_code == 403            # antes do check-in
    assert ana.post(f"/shifts/{sid}/check-in", {}).status_code == 200
    r = ana.post("/my/location", here)
    assert r.status_code == 200 and r.json["share_location"] is False and r.json["fresh"]
    assert ana.post(f"/shifts/{sid}/check-out", {}).status_code == 200
    assert ana.post("/my/location", here).status_code == 403            # depois do check-out
    assert ana.get("/my/location").json["share_location"] is False
