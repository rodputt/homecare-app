"""Perfil do profissional, preenchido por uma entrevista curta (como a do I'm AFK).

O catálogo abaixo é a fonte única: a entrevista do app pergunta nessa ordem, a API só aceita esses
valores, e o cartão do perfil usa os mesmos rótulos e ícones. Quase tudo é resposta pronta (tocar
num botão); só a apresentação é texto livre, e ela já vem rascunhada com o que a pessoa respondeu.

Cada pergunta vale para uma linha de serviço ("care", "cleaning") ou para as duas. As palavras são
neutras de gênero ("Paciência", não "Paciente/Pacienta"), porque a equipe tem homens e mulheres.
"""
from __future__ import annotations

import io
from typing import Any

from .http import ApiError
from .scheduling import LINE_OF

BOTH = ("care", "cleaning")

# kind: photo | one (uma resposta) | many (várias, até "max") | text
QUESTIONS: list[dict[str, Any]] = [
    {"id": "foto", "kind": "photo", "lines": BOTH, "icon": "camera", "title": "Foto",
     "ask": {"care": "Primeiro, uma foto sua. É ela que a família vê antes de você chegar.",
             "cleaning": "Primeiro, uma foto sua. É ela que o cliente vê antes de você chegar."},
     "hint": "De frente, com boa luz e sem óculos escuros."},
    {"id": "experiencia", "kind": "one", "lines": BOTH, "icon": "star", "title": "Experiência",
     "ask": {"care": "Há quanto tempo você trabalha cuidando de pessoas?",
             "cleaning": "Há quanto tempo você trabalha com limpeza?"},
     "options": [("comecando", "Estou começando", None), ("1-3", "1 a 3 anos", None), ("3-5", "3 a 5 anos", None),
                 ("5-10", "5 a 10 anos", None), ("10+", "Mais de 10 anos", None)]},
    {"id": "formacao", "kind": "many", "lines": ("care",), "icon": "cap", "title": "Formação", "max": 5,
     "ask": {"care": "Que cursos você tem?"},
     "options": [("curso_cuidador", "Curso de cuidador", None), ("tecnico", "Técnico de enfermagem", None),
                 ("graduacao", "Graduação em enfermagem", None), ("primeiros_socorros", "Primeiros socorros", None),
                 ("pratica", "Aprendi na prática", None)]},
    {"id": "especialidades", "kind": "many", "lines": ("care",), "icon": "heart", "title": "Experiência com", "max": 9,
     "ask": {"care": "Com quem você já cuidou? Marque tudo o que vale."},
     "options": [("alzheimer", "Alzheimer e demência", None), ("parkinson", "Parkinson", None),
                 ("acamado", "Pessoa acamada", None), ("avc", "Pós-AVC", None),
                 ("pos_operatorio", "Pós-operatório", None), ("diabetes", "Diabetes", None),
                 ("cadeirante", "Cadeira de rodas", None), ("sonda", "Sonda e curativos", None),
                 ("paliativo", "Cuidados paliativos", None)]},
    {"id": "cuidados", "kind": "many", "lines": ("care",), "icon": "check", "title": "Faz bem", "max": 6,
     "ask": {"care": "E no dia a dia, o que você faz bem?"},
     "options": [("banho", "Banho e higiene", None), ("remedios", "Remédios no horário", None),
                 ("comida", "Alimentação", None), ("companhia", "Companhia e conversa", None),
                 ("passeio", "Exercício e passeio", None), ("casa", "Organizar a casa", None)]},
    {"id": "servicos", "kind": "many", "lines": ("cleaning",), "icon": "check", "title": "Faz bem", "max": 8,
     "ask": {"cleaning": "O que você faz bem? Marque tudo o que vale."},
     "options": [("dia_a_dia", "Limpeza do dia a dia", None), ("pesada", "Limpeza pesada", None),
                 ("pos_obra", "Pós-obra", None), ("passar", "Passar roupa", None), ("lavar", "Lavar roupa", None),
                 ("cozinhar", "Cozinhar", None), ("organizar", "Organizar armários", None),
                 ("vidros", "Janelas e vidros", None)]},
    {"id": "produtos", "kind": "one", "lines": ("cleaning",), "icon": "spark", "title": "Produtos",
     "ask": {"cleaning": "E os produtos de limpeza?"},
     "options": [("proprios", "Levo os meus", None), ("casa", "Uso os da casa", None), ("tanto_faz", "Tanto faz", None)]},
    {"id": "jeito", "kind": "many", "lines": BOTH, "icon": "spark", "title": "Jeito", "max": 3,
     "ask": {"care": "O que as famílias mais elogiam em você? Escolha até 3.",
             "cleaning": "O que os clientes mais elogiam em você? Escolha até 3."},
     "options": [("paciencia", "Paciência", None), ("calma", "Calma", None), ("alegria", "Alegria", None),
                 ("conversa", "Boa conversa", None), ("organizacao", "Organização", None),
                 ("pontualidade", "Pontualidade", None), ("carinho", "Carinho", None),
                 ("discricao", "Discrição", None), ("capricho", "Capricho", None)]},
    {"id": "idiomas", "kind": "many", "lines": BOTH, "icon": "globe", "title": "Idiomas", "max": 4,
     "ask": {"care": "Quais idiomas você fala?", "cleaning": "Quais idiomas você fala?"},
     "options": [("pt", "Português", None), ("es", "Espanhol", None), ("en", "Inglês", None), ("libras", "Libras", None)]},
    {"id": "extras", "kind": "many", "lines": BOTH, "icon": "badge", "title": "Também", "max": 7,
     "ask": {"care": "Quase lá. Algum destes vale para você?", "cleaning": "Quase lá. Algum destes vale para você?"},
     "options": [("nao_fuma", "Não fumo", "nosmoke"), ("pets", "Gosto de animais", "paw"),
                 ("pernoite", "Faço pernoite", "moon"), ("carro", "Tenho carro", "car"),
                 ("vacinas", "Vacinas em dia", "shield"), ("referencias", "Tenho referências", "doc"),
                 ("cozinha", "Cozinho bem", "spark")],
     # Na limpeza, "pernoite" não existe e "cozinha" já está nos serviços.
     "skip": {"cleaning": ("pernoite", "cozinha")}},
    {"id": "bio", "kind": "text", "lines": BOTH, "icon": "user", "title": "Sobre mim", "max_len": 400,
     "ask": {"care": "Por último, uma apresentação curta. Escrevi um rascunho com o que você contou: mude o que quiser.",
             "cleaning": "Por último, uma apresentação curta. Escrevi um rascunho com o que você contou: mude o que quiser."}},
]
BY_ID = {q["id"]: q for q in QUESTIONS}
# Como a pessoa vê as respostas com ícone próprio quando falamos dela na terceira pessoa (cartão).
THIRD_PERSON = {"Não fumo": "Não fuma", "Gosto de animais": "Gosta de animais", "Faço pernoite": "Faz pernoite",
                "Tenho carro": "Tem carro", "Tenho referências": "Tem referências", "Cozinho bem": "Cozinha bem",
                "Levo os meus": "Leva os próprios produtos", "Uso os da casa": "Usa os produtos da casa",
                "Tanto faz": "Usa os produtos da casa ou os próprios", "Estou começando": "Começando",
                "Aprendi na prática": "Aprendeu na prática"}
PHOTO_MAX_BYTES = 11 * 1024 * 1024
PHOTO_SIDE = 640


def line_for(category: str) -> str:
    return LINE_OF.get(category, "care")


def _options(q: dict, line: str) -> list[tuple[str, str, str | None]]:
    skip = q.get("skip", {}).get(line, ())
    return [o for o in q.get("options", []) if o[0] not in skip]


def questions_for(line: str) -> list[dict]:
    """O roteiro da entrevista para uma linha, pronto para o front-end."""
    out = []
    for q in QUESTIONS:
        if line not in q["lines"]:
            continue
        item = {"id": q["id"], "kind": q["kind"], "icon": q["icon"], "title": q["title"], "ask": q["ask"][line]}
        if q.get("hint"):
            item["hint"] = q["hint"]
        if q["kind"] in ("one", "many"):
            item["options"] = [{"value": v, "label": label, "icon": ic} for v, label, ic in _options(q, line)]
        if q["kind"] == "many":
            item["max"] = q["max"]
        if q["kind"] == "text":
            item["max_len"] = q["max_len"]
        out.append(item)
    return out


def clean_answers(raw: Any, line: str) -> dict[str, Any]:
    """Valida as respostas contra o catálogo. Pergunta ou valor desconhecido é erro (422), não é ignorado."""
    if not isinstance(raw, dict):
        raise ApiError(422, "answers deve ser um objeto")
    out: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for key, value in raw.items():
        q = BY_ID.get(key)
        if q is None or line not in q["lines"] or q["kind"] not in ("one", "many"):
            errors[key] = "pergunta desconhecida"
            continue
        allowed = {v for v, _, _ in _options(q, line)}
        if value is None:
            out[key] = None
        elif q["kind"] == "one":
            if value not in allowed:
                errors[key] = "opção inválida"
            else:
                out[key] = value
        else:
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                errors[key] = "lista de opções"
            elif any(v not in allowed for v in value):
                errors[key] = "opção inválida"
            elif len(set(value)) > q["max"]:
                errors[key] = f"no máximo {q['max']}"
            else:
                # Guarda na ordem do catálogo, sem repetição.
                out[key] = [v for v, _, _ in _options(q, line) if v in set(value)]
    if errors:
        raise ApiError(422, "respostas inválidas", fields=errors)
    return out


def _labels(q: dict, line: str, values: Any) -> list[str]:
    names = {v: label for v, label, _ in _options(q, line)}
    vals = values if isinstance(values, list) else [values]
    return [names[v] for v in vals if v in names]


def _join(items: list[str]) -> str:
    keep = ("Alzheimer", "Parkinson")  # nomes próprios e siglas ficam como estão
    items = [i if i.startswith(keep) else i[0].lower() + i[1:] for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " e " + items[-1]


def suggest_bio(name: str, line: str, answers: dict) -> str:
    """Rascunho da apresentação, montado com as respostas. A pessoa edita antes de salvar."""
    first = (name or "").split(" ")[0] or "Oi"
    parts = [f"Oi, eu sou {first}."]
    exp = answers.get("experiencia")
    work = "cuidando de pessoas" if line == "care" else "com limpeza"
    if exp == "comecando":
        parts.append(f"Estou começando a trabalhar {work}, com muita vontade de aprender.")
    elif exp:
        span = _labels(BY_ID["experiencia"], line, exp)[0].lower()
        parts.append(f"Trabalho {work} há {span}.")
    if line == "care" and answers.get("especialidades"):
        labels = _labels(BY_ID["especialidades"], line, answers["especialidades"][:3])
        parts.append(f"Tenho experiência com {_join(labels)}.")
    if line == "cleaning" and answers.get("servicos"):
        labels = _labels(BY_ID["servicos"], line, answers["servicos"][:3])
        parts.append(f"Faço bem {_join(labels)}.")
    if answers.get("jeito"):
        labels = _labels(BY_ID["jeito"], line, answers["jeito"])
        who = "As famílias" if line == "care" else "Os clientes"
        parts.append(f"{who} costumam elogiar meu jeito: {_join(labels)}.")
    return " ".join(parts)[:400]


def card(row: dict) -> dict:
    """O perfil para mostrar (app, painel e família): grupos com título, ícone e rótulos prontos."""
    line = line_for(row["category"])
    answers = row.get("profile") or {}
    groups, badges, facts = [], [], []
    for q in QUESTIONS:
        if line not in q["lines"] or q["kind"] not in ("one", "many") or not answers.get(q["id"]):
            continue
        if q["id"] == "extras":
            names = {v: (label, ic) for v, label, ic in _options(q, line)}
            badges = [{"label": THIRD_PERSON.get(names[v][0], names[v][0]), "icon": names[v][1]}
                      for v in answers["extras"] if v in names]
        elif q["kind"] == "one":
            label = _labels(q, line, answers[q["id"]])
            if label:
                text = THIRD_PERSON.get(label[0], label[0])
                if q["id"] == "experiencia" and answers[q["id"]] != "comecando":
                    text = f"{text} de experiência"
                facts.append({"id": q["id"], "icon": q["icon"], "text": text})
        else:
            labels = _labels(q, line, answers[q["id"]])
            if labels:
                groups.append({"id": q["id"], "title": q["title"], "icon": q["icon"],
                               "items": [THIRD_PERSON.get(x, x) for x in labels]})
    return {"id": row["id"], "name": row["name"], "category": row["category"], "line": line,
            "photo_url": photo_url(row), "bio": row.get("bio"), "facts": facts, "groups": groups, "badges": badges,
            "done": row.get("profile_done_at") is not None}


def photo_url(row: dict) -> str | None:
    at = row.get("photo_updated_at")
    if not at:
        return None
    return f"/api/v1/caregivers/{row['id']}/photo?v={int(at.timestamp())}"


def process_photo(data: bytes) -> bytes:
    """Corta no centro em quadrado, reduz para 640 px, corrige a rotação do celular e regrava em JPEG
    sem metadados (tira GPS e dados da câmera). O que não abre como imagem é recusado."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = 60_000_000
    try:
        img = Image.open(io.BytesIO(data))
        if img.format not in ("JPEG", "PNG", "WEBP", "HEIF", "MPO"):
            raise ApiError(415, "envie uma foto em JPEG, PNG ou WEBP")
        img = ImageOps.exif_transpose(img)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ApiError(415, "não consegui abrir essa imagem; tente outra foto") from None
    img = ImageOps.fit(img.convert("RGB"), (PHOTO_SIDE, PHOTO_SIDE), Image.LANCZOS, centering=(0.5, 0.4))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=84, optimize=True, progressive=True)
    return out.getvalue()
