"""Modelos de mensagem do WhatsApp: definidos para todo tipo que usa template e aceitos pela Meta."""
import re

from homecare.messages import KINDS
from homecare.wa_templates import TEMPLATES, payload, variables


def test_every_kind_template_is_defined_with_same_variables():
    for name, kind in KINDS.items():
        if not kind.template:
            continue
        assert kind.template in TEMPLATES, name
        if kind.template != "codigo_acesso":
            assert variables(TEMPLATES[kind.template]) == len(kind.template_params), name


def test_bodies_follow_meta_rules():
    for name, t in TEMPLATES.items():
        assert re.fullmatch(r"[a-z0-9_]+", name)
        body = next(c for c in t["components"] if c["type"] == "BODY")
        if t["category"] == "AUTHENTICATION":
            continue
        text = body["text"].strip()
        assert not text.startswith("{{") and not text.endswith("}}"), name  # variável não pode abrir nem fechar
        n = variables(t)
        assert sorted(set(re.findall(r"\{\{(\d+)\}\}", text)), key=int) == [str(i) for i in range(1, n + 1)]
        assert len(body["example"]["body_text"][0]) == n, name
        assert len(text) <= 1024


def test_quick_reply_count_matches_payloads():
    sample = {"offer_id": 1, "shift_id": 2}
    for kind in KINDS.values():
        if not kind.template or kind.template == "codigo_acesso":
            continue
        buttons = next((c["buttons"] for c in TEMPLATES[kind.template]["components"] if c["type"] == "BUTTONS"), [])
        sent = kind.template_buttons(sample) if kind.template_buttons else []
        assert len(buttons) == len(sent), kind.template


def test_payload_shape():
    p = payload("codigo_acesso")
    assert p["category"] == "AUTHENTICATION" and p["language"] == "pt_BR"
    otp = p["components"][-1]["buttons"][0]
    assert otp["type"] == "OTP" and otp["otp_type"] == "COPY_CODE"
