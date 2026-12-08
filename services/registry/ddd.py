import re

# DDDs de cada estado (Anatel)
UF_DDDS = {
    "SP": (11, 12, 13, 14, 15, 16, 17, 18, 19),
    "RJ": (21, 22, 24),
    "ES": (27, 28),
    "MG": (31, 32, 33, 34, 35, 37, 38),
    "PR": (41, 42, 43, 44, 45, 46),
    "SC": (47, 48, 49),
    "RS": (51, 53, 54, 55),
    "DF": (61,),
    "GO": (62, 64),
    "TO": (63,),
    "MT": (65, 66),
    "MS": (67,),
    "AC": (68,),
    "RO": (69,),
    "BA": (71, 73, 74, 75, 77),
    "SE": (79,),
    "PE": (81, 87),
    "AL": (82,),
    "PB": (83,),
    "RN": (84,),
    "CE": (85, 88),
    "PI": (86, 89),
    "PA": (91, 93, 94),
    "AM": (92, 97),
    "RR": (95,),
    "AP": (96,),
    "MA": (98, 99),
}

DDD_UF = {ddd: uf for uf, ddds in UF_DDDS.items() for ddd in ddds}

# Celular brasileiro no WhatsApp: 55 + DDD + 8 ou 9 dígitos (12 ou 13 no total).
# O @lid do Baileys costuma ter uns 15 dígitos sem relação com o telefone: não bate aqui.
PHONE_RE = re.compile(r"^55(\d{2})\d{8,9}$")


# Sigla do estado pelo DDD do remoteJid ("5519...@s.whatsapp.net" → "SP"), ou None
def uf_from_jid(jid: str | None) -> str | None:
    number = (jid or "").split("@")[0].split(":")[0]
    match = PHONE_RE.match(number)
    if match is None:
        return None
    return DDD_UF.get(int(match.group(1)))
