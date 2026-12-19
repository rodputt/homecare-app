"""Dona Claudia com LLM: o modelo escolhe as ferramentas; áudio vira texto. A API do Claude é falsa aqui:
cada teste roteiriza as respostas e confere o que o bot fez no banco e o que mandou ao modelo."""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace as NS

import pytest

from tests.test_whatsapp import (  # noqa: F401  (fixture)
    ADMIN_PHONE,
    ANA,
    extra_shift,
    outbox,
    sim,
    team,
)

FAMILY = "+5511955550000"


def text(t):
    return NS(type="text", text=t)


def call(name, **inp):
    call.n = getattr(call, "n", 0) + 1
    return NS(type="tool_use", id=f"tu_{call.n}", name=name, input=inp)


def resp(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return NS(content=list(blocks), stop_reason=stop, usage=NS(input_tokens=100, output_tokens=20, cache_read_input_tokens=0))


class FakeClaude:
    def __init__(self, *script, error=None):
        self.script, self.error, self.calls = list(script), error, []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.calls.append({**kw, "messages": list(kw["messages"])})  # a lista cresce depois
        if self.error:
            raise self.error
        return self.script.pop(0)

    def tool_results(self, i):
        """Conteúdo dos tool_result que o bot devolveu na chamada i."""
        return [b for b in self.calls[i]["messages"][-1]["content"] if b["type"] == "tool_result"]


@pytest.fixture()
def claude(monkeypatch):
    from homecare import claudia
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.delenv("CLAUDIA_LLM", raising=False)

    def install(*script, error=None):
        fake = FakeClaude(*script, error=error)
        claudia.set_client(fake)
        return fake
    yield install
    claudia.set_client(None)


def confirmed_shift(api, team, start_in=timedelta(minutes=10)):  # noqa: F811
    sid = extra_shift(api, team["pid"], start_in)
    assert api.post(f"/shifts/{sid}/assign", {"caregiver_id": team["ana"], "confirmed": True}).status_code == 200
    return sid


def test_free_text_checkin_and_note_in_one_message(api, db, team, claude):  # noqa: F811
    sid = confirmed_shift(api, team)
    fake = claude(
        resp(text("Vou registrar."), call("fazer_checkin"), call("registrar_nota", texto="Tomou café da manhã.")),
        resp(text("Check-in feito e anotei o café da Dona Maria. Bom plantão, Ana!")))
    replies = sim(api, ANA, text="oi dona claudia, cheguei na dona maria e ela ja tomou cafe")
    assert replies == ["Check-in feito e anotei o café da Dona Maria. Bom plantão, Ana!"]
    rec = api.get(f"/shifts/{sid}/record").json
    assert rec["shift"]["status"] == "in_progress" and rec["attendance"]["method"] == "whatsapp"
    assert [n["body"] for n in rec["notes"]] == ["Tomou café da manhã."]
    first = fake.calls[0]
    assert first["model"] == "claude-opus-5-5" and first["fallbacks"] == "default"
    assert "Dona Claudia" in first["system"][0]["text"] and "Ana Souza" in first["system"][1]["text"]
    assert {t["name"] for t in first["tools"]} >= {"fazer_checkin", "registrar_ocorrencia", "avisar_coordenacao"}
    results = fake.tool_results(1)
    assert "Check-in às" in results[0]["content"] and "Nota registrada" in results[1]["content"]
    chat = db.query("SELECT role, content FROM wa_chat ORDER BY id")
    assert [c["role"] for c in chat] == ["user", "assistant"]

    # a próxima mensagem leva a conversa anterior como contexto
    fake.script.append(resp(text("De nada!")))
    sim(api, ANA, text="obrigada")
    assert [m["role"] for m in fake.calls[-1]["messages"]] == ["user", "assistant", "user"]


def test_exact_command_skips_the_model(api, team, claude):  # noqa: F811
    fake = claude()
    assert "Você não tem plantões" in sim(api, ANA, text="agenda")[0]
    assert fake.calls == []


def test_api_failure_falls_back_to_menu(api, db, team, claude):  # noqa: F811
    claude(error=RuntimeError("overloaded"))
    replies = sim(api, ANA, text="como faço pra ver meu pagamento?")
    assert "O que você precisa?" in replies[0]
    assert db.query("SELECT count(*) AS n FROM wa_chat")[0]["n"] == 0


def test_tool_error_goes_back_to_model(api, team, claude):  # noqa: F811
    fake = claude(resp(call("marcar_tarefas_feitas", tarefa_ids=[999])),
                  resp(text("Você ainda não fez check-in, então não consigo marcar.")))
    assert sim(api, ANA, text="ja dei o banho")[0].startswith("Você ainda não fez check-in")
    r = fake.tool_results(1)[0]
    assert r["is_error"] and "check-in" in r["content"]


def test_cant_go_asks_confirmation_with_buttons(api, db, team, claude):  # noqa: F811
    sid = confirmed_shift(api, team, timedelta(hours=20))
    claude(resp(call("pedir_para_faltar")), resp(text("Que pena! Confirma no botão abaixo?")))
    sim(api, ANA, text="amanha nao vou conseguir ir, meu filho ta doente")
    last = outbox(db, phone=ANA)[-1]
    assert last["params"]["buttons"] == [[f"cantgo:{sid}", "Confirmo, não vou"], [f"confirm:{sid}", "Vou sim"]]
    assert api.get(f"/shifts/{sid}").json["status"] == "confirmed"  # só libera depois do toque


def test_audio_is_transcribed_and_reaches_the_model(api, db, team, claude, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TRANSCRIBE_DRY_RUN", "1")
    monkeypatch.setenv("TRANSCRIBE_DRY_TEXT", "Ela recusou o remédio das oito e está com febre.")
    confirmed_shift(api, team, timedelta(minutes=-5))
    db.query("UPDATE shifts SET status = 'in_progress'")
    db.query("INSERT INTO attendances (shift_id, check_in_at, method) SELECT id, now(), 'whatsapp' FROM shifts")
    fake = claude(resp(call("registrar_ocorrencia", descricao="Recusou o remédio das 8h e está com febre.", urgente=True)),
                  resp(text("Registrei como urgente e a coordenação já foi avisada. Se piorar, ligue 192.")))
    assert "192" in sim(api, ANA, audio=True)[0]
    assert fake.calls[0]["messages"][-1]["content"].startswith("[áudio transcrito] Ela recusou o remédio")
    assert any("Ocorrência (ALTA)" in m["params"]["text"] for m in outbox(db, kind="staff_alert"))


def test_audio_without_transcription_asks_to_write(api, team, monkeypatch):  # noqa: F811
    for k in ("TRANSCRIBE_DRY_RUN", "OPENAI_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert "Pode escrever" in sim(api, ANA, audio=True)[0]


def test_family_question_and_request(api, db, team, claude):  # noqa: F811
    confirmed_shift(api, team, timedelta(days=1))
    api.post(f"/patients/{team['pid']}/contacts", {"name": "Carla", "phone": FAMILY, "relation": "filha"})
    fake = claude(
        resp(call("ver_proximos_atendimentos"), call("avisar_coordenacao", mensagem="Pede banho às 9h amanhã.", urgente=False)),
        resp(text("Amanhã quem vai é a Ana. Já pedi à coordenação o banho às 9h.")))
    assert sim(api, FAMILY, text="quem vem amanhã? e se der pede pra dar banho as 9")[0].startswith("Amanhã quem vai")
    assert "Ana" in fake.tool_results(1)[0]["content"] and "Dona Maria" in fake.tool_results(1)[0]["content"]
    assert "Carla" in fake.calls[0]["system"][1]["text"]
    assert {t["name"] for t in fake.calls[0]["tools"]} == {"ver_dia_de_hoje", "ver_proximos_atendimentos",
                                                         "ver_faturas", "avisar_coordenacao"}
    alert = [m for m in outbox(db, kind="staff_alert") if "Pede banho" in m["params"]["text"]]
    assert alert and alert[0]["phone"] == ADMIN_PHONE and "família de Dona Maria" in alert[0]["params"]["text"]


def test_daily_limit_falls_back(api, db, team, claude, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CLAUDIA_MAX_PER_DAY", "1")
    fake = claude(resp(text("Oi, Ana!")))
    assert sim(api, ANA, text="bom dia dona claudia") == ["Oi, Ana!"]
    assert "O que você precisa?" in sim(api, ANA, text="tudo bem?")[0]
    assert len(fake.calls) == 1
