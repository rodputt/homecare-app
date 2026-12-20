"""Perfil do idoso (ou da casa, na limpeza), preenchido pela família numa entrevista com a Dona Claudia.

É o espelho do perfil do profissional (homecare/profile.py): a família responde tocando em respostas
prontas, e o resultado vira um cartão que a família, a coordenação e quem cuida veem. As respostas
também dizem o que o idoso precisa, e isso é comparado com o perfil de cada profissional ("combina").

Os textos citam o nome do idoso. "Dona" e "Seu" dizem o gênero (chamada/chamado); sem isso, a frase
usa as duas formas ("chamado(a)").
"""
from __future__ import annotations

from typing import Any

from .http import ApiError

BOTH = ("care", "cleaning")

# kind: photo | short (texto de uma linha) | one | many | text. Rótulos podem ter {x} (a/o) e {nome}.
QUESTIONS: list[dict[str, Any]] = [
    {"id": "foto", "kind": "photo", "lines": BOTH, "icon": "camera", "title": "Foto",
     "ask": {"care": "Vamos começar por uma foto {de} {nome}. É assim que a cuidadora reconhece quem vai cuidar.",
             "cleaning": "Vamos começar por uma foto da entrada da casa. Ajuda a diarista a chegar sem errar."},
     "hint": {"care": "De frente e com boa luz. Se preferir, pule.", "cleaning": "A fachada ou a porta. Se preferir, pule."}},
    {"id": "chamar", "kind": "short", "lines": ("care",), "icon": "chat", "title": "Gosta de ser chamad{x}", "max_len": 40,
     "ask": {"care": "Como {o_nome} gosta de ser chamad{x}?"}, "hint": {"care": "Ex.: Dona Lúcia, vó Lu, pelo nome."}},
    {"id": "mobilidade", "kind": "one", "lines": ("care",), "icon": "people", "title": "Mobilidade",
     "ask": {"care": "Como {o_nome} se movimenta em casa?"},
     "options": [("sozinho", "Anda sem ajuda", None), ("apoio", "Anda com apoio de alguém", None),
                 ("andador", "Usa andador ou bengala", None), ("cadeira", "Usa cadeira de rodas", None),
                 ("acamado", "Fica na cama a maior parte do dia", None)]},
    {"id": "saude", "kind": "many", "lines": ("care",), "icon": "heart", "title": "Saúde", "max": 10, "only": "nenhuma",
     "ask": {"care": "Algum destes vale para {o_nome}? Marque tudo o que vale."},
     "options": [("alzheimer", "Alzheimer ou demência", None), ("parkinson", "Parkinson", None), ("avc", "Teve AVC", None),
                 ("diabetes", "Diabetes", None), ("pressao", "Pressão alta", None), ("coracao", "Problema de coração", None),
                 ("pos_operatorio", "Recuperando de cirurgia", None), ("sonda", "Sonda ou curativos", None),
                 ("paliativo", "Cuidados paliativos", None), ("nenhuma", "Nenhum destes", None)]},
    {"id": "ajuda", "kind": "many", "lines": ("care",), "icon": "check", "title": "Precisa de ajuda com", "max": 7,
     "ask": {"care": "No dia a dia, com o que {o_nome} precisa de ajuda?"},
     "options": [("banho", "Banho e higiene", None), ("remedios", "Remédios no horário", None),
                 ("comida", "Alimentação", None), ("companhia", "Companhia e conversa", None),
                 ("passeio", "Exercício e passeio", None), ("casa", "Organizar a casa", None),
                 ("noite", "Ficar à noite", None)]},
    {"id": "jeito", "kind": "many", "lines": ("care",), "icon": "spark", "title": "Jeito", "max": 3,
     "ask": {"care": "E o jeito {de} {nome}? Escolha até 3."},
     "options": [("conversa", "Gosta de conversar", None), ("quieto", "Mais quiet{x}", None),
                 ("alegre", "Bem-humorad{x}", None), ("esquece", "Esquece as coisas", None),
                 ("agitado_noite", "Fica agitad{x} à noite", None), ("desconfia", "Estranha gente nova", None),
                 ("independente", "Gosta de fazer sozinh{x}", None)]},
    {"id": "gostos", "kind": "many", "lines": ("care",), "icon": "star", "title": "Gosta de", "max": 6,
     "ask": {"care": "Do que {o_nome} gosta? Ajuda a puxar assunto. Até 6."},
     "options": [("musica", "Música", None), ("tv", "TV e novela", None), ("fe", "Rezar e religião", None),
                 ("plantas", "Plantas e jardim", None), ("jogos", "Jogos e cartas", None), ("cozinha", "Cozinhar", None),
                 ("animais", "Animais", None), ("passear", "Passear", None), ("leitura", "Leitura", None),
                 ("lembrar", "Ver fotos e lembrar", None)]},
    {"id": "comida", "kind": "many", "lines": ("care",), "icon": "spark", "title": "Comida", "max": 5, "only": "livre",
     "ask": {"care": "Alguma regra na comida?"},
     "options": [("livre", "Come de tudo", None), ("sal", "Pouco sal", None), ("acucar", "Sem açúcar", None),
                 ("pastosa", "Comida pastosa", None), ("lactose", "Sem lactose", None), ("gluten", "Sem glúten", None)]},
    {"id": "tipo", "kind": "one", "lines": ("cleaning",), "icon": "home", "title": "Casa",
     "ask": {"cleaning": "Como é a casa?"},
     "options": [("apto", "Apartamento", None), ("casa", "Casa térrea", None), ("sobrado", "Sobrado", None)]},
    {"id": "quartos", "kind": "one", "lines": ("cleaning",), "icon": "home", "title": "Quartos",
     "ask": {"cleaning": "Quantos quartos?"},
     "options": [("1", "1 quarto", None), ("2", "2 quartos", None), ("3", "3 quartos", None), ("4+", "4 ou mais", None)]},
    {"id": "banheiros", "kind": "one", "lines": ("cleaning",), "icon": "home", "title": "Banheiros",
     "ask": {"cleaning": "E banheiros?"},
     "options": [("1", "1 banheiro", None), ("2", "2 banheiros", None), ("3", "3 banheiros", None), ("4+", "4 ou mais", None)]},
    {"id": "prioridades", "kind": "many", "lines": ("cleaning",), "icon": "check", "title": "Na visita", "max": 7,
     "ask": {"cleaning": "O que não pode faltar na visita? Marque tudo o que vale."},
     "options": [("dia_a_dia", "Limpeza do dia a dia", None), ("pesada", "Limpeza pesada", None),
                 ("passar", "Passar roupa", None), ("lavar", "Lavar roupa", None), ("cozinhar", "Cozinhar", None),
                 ("organizar", "Organizar armários", None), ("vidros", "Janelas e vidros", None)]},
    {"id": "produtos", "kind": "one", "lines": ("cleaning",), "icon": "spark", "title": "Produtos",
     "ask": {"cleaning": "E os produtos de limpeza?"},
     "options": [("casa", "Ficam aqui em casa", None), ("trazer", "Prefiro que a diarista traga", None),
                 ("tanto_faz", "Tanto faz", None)]},
    {"id": "atencao", "kind": "many", "lines": ("cleaning",), "icon": "alert", "title": "Atenção", "max": 5,
     "ask": {"cleaning": "Algum cuidado especial?"},
     "options": [("madeira", "Piso de madeira", None), ("plantas", "Plantas para regar", None),
                 ("alergia", "Alergia a produto forte", None), ("ninguem", "Ninguém em casa na visita", None),
                 ("objetos", "Objetos frágeis", None)]},
    {"id": "casa", "kind": "many", "lines": BOTH, "icon": "home", "title": "Em casa", "max": 6,
     "ask": {"care": "Quase lá. Algum destes vale para a casa?", "cleaning": "Quase lá. Algum destes vale para a casa?"},
     "options": [("animais", "Tem animal de estimação", "paw"), ("fuma", "Alguém fuma", "nosmoke"),
                 ("escada", "Tem escada", "home"), ("sozinho", "Mora sozinh{x}", "user"),
                 ("portaria", "Tem portaria", "shield")],
     "skip": {"cleaning": ("sozinho",)}},
    {"id": "preferencia", "kind": "one", "lines": ("care",), "icon": "user", "title": "Quem cuida",
     "ask": {"care": "Para o banho e a troca de roupa, {o_nome} fica mais à vontade com…"},
     "options": [("tanto_faz", "Tanto faz", None), ("mulher", "Uma cuidadora", None), ("homem", "Um cuidador", None)]},
    {"id": "sobre", "kind": "text", "lines": BOTH, "icon": "note", "title": "Sobre", "max_len": 800,
     "ask": {"care": "Por último, conte quem é {o_nome}: a história, o que acalma, o que não pode faltar. Escrevi um rascunho com o que você disse.",
             "cleaning": "Por último, algum recado para a diarista? Escrevi um rascunho com o que você disse."}},
]
BY_ID = {q["id"]: q for q in QUESTIONS}
PHOTO_MAX_BYTES = 11 * 1024 * 1024
# Como a resposta aparece no cartão, quando a frase da pergunta não serve.
CARD_TEXT = {"Uma cuidadora": "Prefere cuidadora", "Um cuidador": "Prefere cuidador", "Tanto faz": None,
             "Ficam aqui em casa": "Produtos da casa", "Prefiro que a diarista traga": "Diarista traz os produtos",
             "Nenhum destes": None, "Come de tudo": "Come de tudo"}


def gender(name: str) -> str | None:
    first = (name or "").strip().split(" ")[0].lower().rstrip(".")
    if first in ("dona", "sra", "senhora", "vó", "vovó", "tia"):
        return "f"
    if first in ("seu", "sr", "senhor", "vô", "vovô", "tio"):
        return "m"
    return None


def short(name: str) -> str:
    """"Dona Lúcia Fernandes" -> "Dona Lúcia"; "Maria Souza" -> "Maria"."""
    parts = (name or "").split()
    return " ".join(parts[:2]) if gender(name) else (parts[0] if parts else "")


def words(name: str) -> dict:
    g = gender(name)
    nome = short(name)
    art = {"f": "a ", "m": "o "}.get(g, "")
    return {"nome": nome, "o_nome": art + nome, "x": {"f": "a", "m": "o"}.get(g, "o(a)"),
            "de": {"f": "da", "m": "do"}.get(g, "de")}


def _fmt(text: str, w: dict) -> str:
    return text.format(**w) if "{" in text else text


def _options(q: dict, line: str) -> list[tuple[str, str, str | None]]:
    skip = q.get("skip", {}).get(line, ())
    return [o for o in q.get("options", []) if o[0] not in skip]


def questions_for(line: str, name: str) -> list[dict]:
    """O roteiro da entrevista para uma linha, com o nome do idoso já nas frases."""
    w = words(name)
    out = []
    for q in QUESTIONS:
        if line not in q["lines"]:
            continue
        item = {"id": q["id"], "kind": q["kind"], "icon": q["icon"], "title": _fmt(q["title"], w),
                "ask": _fmt(q["ask"][line], w)}
        if q.get("hint", {}).get(line):
            item["hint"] = q["hint"][line]
        if q["kind"] in ("one", "many"):
            item["options"] = [{"value": v, "label": _fmt(label, w), "icon": ic} for v, label, ic in _options(q, line)]
        if q["kind"] == "many":
            item["max"] = q["max"]
            if q.get("only"):
                item["only"] = q["only"]
        if q["kind"] in ("text", "short"):
            item["max_len"] = q["max_len"]
        out.append(item)
    return out


def clean_answers(raw: Any, line: str) -> dict[str, Any]:
    """Valida contra o catálogo. Pergunta ou valor desconhecido é erro (422), não é ignorado."""
    if not isinstance(raw, dict):
        raise ApiError(422, "answers deve ser um objeto")
    out: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for key, value in raw.items():
        q = BY_ID.get(key)
        if q is None or line not in q["lines"] or q["kind"] not in ("one", "many", "short"):
            errors[key] = "pergunta desconhecida"
            continue
        if value is None:
            out[key] = None
            continue
        if q["kind"] == "short":
            if not isinstance(value, str):
                errors[key] = "texto"
            elif len(value.strip()) > q["max_len"]:
                errors[key] = f"no máximo {q['max_len']} letras"
            else:
                out[key] = value.strip() or None
            continue
        allowed = [v for v, _, _ in _options(q, line)]
        if q["kind"] == "one":
            if value not in allowed:
                errors[key] = "opção inválida"
            else:
                out[key] = value
        elif not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            errors[key] = "lista de opções"
        elif any(v not in allowed for v in value):
            errors[key] = "opção inválida"
        elif len(set(value)) > q["max"]:
            errors[key] = f"no máximo {q['max']}"
        elif q.get("only") in value and len(set(value)) > 1:
            errors[key] = "essa resposta não combina com as outras"
        else:
            out[key] = [v for v in allowed if v in set(value)]
    if errors:
        raise ApiError(422, "respostas inválidas", fields=errors)
    return out


def _labels(q: dict, line: str, values: Any, w: dict) -> list[str]:
    names = {v: _fmt(label, w) for v, label, _ in _options(q, line)}
    vals = values if isinstance(values, list) else [values]
    return [names[v] for v in vals if v in names]


def _join(items: list[str]) -> str:
    keep = ("Alzheimer", "Parkinson", "AVC")
    items = [i if i.startswith(keep) else i[0].lower() + i[1:] for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " e " + items[-1]


def suggest_about(name: str, line: str, answers: dict) -> str:
    """Rascunho do "sobre", montado com as respostas. A família edita antes de salvar."""
    w = words(name)
    if line == "cleaning":
        parts = []
        if answers.get("prioridades"):
            parts.append(f"O mais importante aqui é {_join(_labels(BY_ID['prioridades'], line, answers['prioridades'][:3], w))}.")
        if "madeira" in (answers.get("atencao") or []):
            parts.append("O piso é de madeira: nada de produto forte nele.")
        if "animais" in (answers.get("casa") or []):
            parts.append("Temos um animal de estimação, é dócil.")
        parts.append("Obrigado pelo capricho!")
        return " ".join(parts)[:800]
    nome = w["nome"]
    parts = [f"Gosta de ser chamad{w['x']} de {answers['chamar']}." if answers.get("chamar") else f"Esta é {nome}." if w["x"] == "a"
             else f"Este é {nome}." if w["x"] == "o" else f"{nome}."]
    if answers.get("gostos"):
        parts.append(f"Adora {_join(_labels(BY_ID['gostos'], line, answers['gostos'][:3], w))}.")
    jeito = answers.get("jeito") or []
    if "conversa" in jeito:
        parts.append("Adora uma boa conversa.")
    if "agitado_noite" in jeito or "esquece" in jeito:
        parts.append("Às vezes fica confus" + w["x"] + ": com calma e carinho, tudo se acerta.")
    if answers.get("ajuda"):
        parts.append(f"Precisa de ajuda com {_join(_labels(BY_ID['ajuda'], line, answers['ajuda'][:3], w))}.")
    return " ".join(parts)[:800]


def card(row: dict) -> dict:
    """O perfil do idoso para mostrar: mesmo formato do cartão do profissional (common.js profileCard)."""
    line = row.get("service_line") or "care"
    w = words(row["name"])
    answers = row.get("profile") or {}
    groups, badges, facts = [], [], []
    for q in QUESTIONS:
        val = answers.get(q["id"])
        if line not in q["lines"] or not val or q["kind"] in ("photo", "text"):
            continue
        if q["kind"] == "short":
            facts.append({"id": q["id"], "icon": q["icon"], "text": f"“{val}”"})
        elif q["id"] == "casa":
            names = {v: (_fmt(label, w), ic) for v, label, ic in _options(q, line)}
            badges = [{"label": names[v][0], "icon": names[v][1]} for v in val if v in names]
        elif q["kind"] == "one":
            label = _labels(q, line, val, w)
            text = label and CARD_TEXT.get(label[0], label[0])
            if text:
                facts.append({"id": q["id"], "icon": q["icon"], "text": text})
        else:
            labels = [x for x in _labels(q, line, val, w) if CARD_TEXT.get(x, x)]
            if labels:
                groups.append({"id": q["id"], "title": _fmt(q["title"], w), "icon": q["icon"], "items": labels})
    return {"id": row["id"], "name": row["name"], "category": None, "line": line, "kind": "patient",
            "photo_url": photo_url(row), "bio": row.get("about"), "facts": facts, "groups": groups, "badges": badges,
            "done": row.get("profile_done_at") is not None}


def photo_url(row: dict) -> str | None:
    at = row.get("photo_updated_at")
    return f"/api/v1/patients/{row['id']}/photo?v={int(at.timestamp())}" if at else None


# --------------------------------------------------------------------------------- combina

# O que o idoso precisa -> o que o profissional respondeu na entrevista dele (pergunta, valor) e a frase.
NEEDS_CARE: list[tuple[str, str, tuple[str, str], str]] = [
    ("saude", "alzheimer", ("especialidades", "alzheimer"), "Alzheimer e demência"),
    ("saude", "parkinson", ("especialidades", "parkinson"), "Parkinson"),
    ("saude", "avc", ("especialidades", "avc"), "Pós-AVC"),
    ("saude", "diabetes", ("especialidades", "diabetes"), "Diabetes"),
    ("saude", "pos_operatorio", ("especialidades", "pos_operatorio"), "Pós-operatório"),
    ("saude", "sonda", ("especialidades", "sonda"), "Sonda e curativos"),
    ("saude", "paliativo", ("especialidades", "paliativo"), "Cuidados paliativos"),
    ("mobilidade", "acamado", ("especialidades", "acamado"), "Pessoa acamada"),
    ("mobilidade", "cadeira", ("especialidades", "cadeirante"), "Cadeira de rodas"),
    ("ajuda", "banho", ("cuidados", "banho"), "Banho e higiene"),
    ("ajuda", "remedios", ("cuidados", "remedios"), "Remédios no horário"),
    ("ajuda", "comida", ("cuidados", "comida"), "Alimentação"),
    ("ajuda", "companhia", ("cuidados", "companhia"), "Companhia e conversa"),
    ("ajuda", "passeio", ("cuidados", "passeio"), "Exercício e passeio"),
    ("ajuda", "casa", ("cuidados", "casa"), "Organiza a casa"),
    ("ajuda", "noite", ("extras", "pernoite"), "Faz pernoite"),
    ("jeito", "agitado_noite", ("jeito", "paciencia"), "Paciência"),
    ("jeito", "esquece", ("jeito", "paciencia"), "Paciência"),
    ("jeito", "conversa", ("jeito", "conversa"), "Boa conversa"),
    ("casa", "animais", ("extras", "pets"), "Gosta de animais"),
]
NEEDS_CLEANING: list[tuple[str, str, tuple[str, str], str]] = [
    ("prioridades", v, ("servicos", v), label) for v, label, _ in BY_ID["prioridades"]["options"]
] + [("casa", "animais", ("extras", "pets"), "Gosta de animais"),
     ("produtos", "trazer", ("produtos", "proprios"), "Leva os próprios produtos")]


def matches(elder: dict, caregiver: dict, line: str = "care") -> list[str]:
    """O que o profissional tem e o idoso precisa, em frases curtas e sem repetir ("Alzheimer e demência")."""
    e, c = elder or {}, caregiver or {}
    has = lambda answers, key, val: val in (answers.get(key) if isinstance(answers.get(key), list) else [answers.get(key)])  # noqa: E731
    out: list[str] = []
    for ekey, evalue, (ckey, cvalue), label in (NEEDS_CLEANING if line == "cleaning" else NEEDS_CARE):
        if has(e, ekey, evalue) and has(c, ckey, cvalue) and label not in out:
            out.append(label)
    return out
