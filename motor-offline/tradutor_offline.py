#!/usr/bin/env python3
"""
Tradutor offline (Argos Translate) para o plugin "Tradutor" do Obsidian.

Roda como servidor via stdin/stdout: o plugin abre o processo uma vez
(o modelo fica carregado) e manda um pedido JSON por linha:

  {"id": 1, "texto": "...", "de": "en", "para": "pt", "motor": "argos" | "nllb",
   "glossario": [{"de": "sentinel", "para": "sentinela"}],
   "naoTraduzir": ["T. cruzi", "ELISA"], "correcoes": [{"errado": "...", "certo": "..."}]}

Motores:
  - argos : Argos Translate (OPUS-MT), rapido e leve
  - nllb  : NLLB-200 1.3B da Meta (CTranslate2 int8), melhor qualidade, ~1-3 s por frase

Resposta (uma linha JSON):
  {"id": 1, "ok": true, "texto": "...", "avisos": ["..."]}

Garantias:
  - glossario e lista "nao traduzir" sao IMPOSTOS (marcadores + substituicao);
  - formatacao do Obsidian preservada: [[links]], ![[imagens]], `codigo`,
    blocos ``` ```, $formulas$, URLs, HTML, citacoes [1], frontmatter, tabelas,
    titulos, listas e callouts;
  - checagem automatica: numeros do original x traducao.

Teste rapido:  python tradutor_offline.py --teste
"""

import json
import os
import re
import sys
from pathlib import Path

ESPERA = None  # modelos carregados sob demanda
NLLB = None
# tudo relativo a esta pasta (.ferramentas\tradutor\..): funciona com qualquer letra de unidade (HD externo)
FERRAMENTAS = Path(__file__).resolve().parent.parent
# modelo treinado no Kaggle (nllb-ilan-int8) tem prioridade; senão, o NLLB original
# modelos em <raiz do HD>\ollama (FERRAMENTAS = <raiz>\obsidian\.ferramentas)
MODELOS = Path(os.environ.get("MODELOS_DIR", str(FERRAMENTAS.parent.parent / "ollama")))
_TREINADO = MODELOS / "nllb-ilan-int8"
NLLB_DIR = Path(os.environ.get("NLLB_DIR", _TREINADO if (_TREINADO / "model.bin").exists()
                               else MODELOS / "nllb-200-1.3B-int8"))
_ARGOS = MODELOS / "argos-packages" if (MODELOS / "argos-packages").is_dir() else FERRAMENTAS / "argos-packages"
if _ARGOS.is_dir():
    os.environ.setdefault("ARGOS_PACKAGES_DIR", str(_ARGOS))
NLLB_LING = {"en": "eng_Latn", "pt": "por_Latn"}


def carregar():
    global ESPERA
    if ESPERA is None:
        import argostranslate.translate as tr  # noqa: WPS433
        ESPERA = tr
    return ESPERA


def carregar_nllb():
    global NLLB
    if NLLB is None:
        import ctranslate2
        import sentencepiece as spm
        if not (NLLB_DIR / "model.bin").exists():
            raise RuntimeError(f"Modelo NLLB não encontrado em {NLLB_DIR}")
        tradutor = ctranslate2.Translator(str(NLLB_DIR), device="cpu", compute_type="int8",
                                          intra_threads=max(1, (os.cpu_count() or 4) - 2))
        sp = spm.SentencePieceProcessor(model_file=str(NLLB_DIR / "sentencepiece.bpe.model"))
        NLLB = (tradutor, sp)
    return NLLB


# --- divisao em frases (o NLLB foi treinado com frases; paragrafo longo ele resume/alucina)
ABREV = re.compile(r"(?:\b[A-Z]|\bet al|\bFigs?|\be\.g|\bi\.e|\bvs|\bapprox|\bno|\bNo|\bspp?|\bDr|\bInc|\bLtd|"
                   r"\bca|\bcf|\bEq|\bRef|\bVol|\bp|\bpp|\bSr|\bSra|\bex|\bmin|\bmax)\.$")


def frases(texto):
    pedacos = re.split(r"(?<=[.!?])\s+(?=[\"“(\[]?[A-ZÀ-Ý0-9]|X\s?Z)", texto)
    out = []
    for p in pedacos:
        if out and ABREV.search(out[-1]):
            out[-1] += " " + p
        else:
            out.append(p)
    return out


def traduzir_nllb(texto, de, para):
    tradutor, sp = carregar_nllb()
    lista = frases(texto)
    fonte = [[NLLB_LING[de]] + sp.encode(f, out_type=str) + ["</s>"] for f in lista]
    res = tradutor.translate_batch(
        fonte, target_prefix=[[NLLB_LING[para]]] * len(fonte), beam_size=4,
        max_decoding_length=int(max(len(f) for f in fonte) * 1.6) + 16,
        repetition_penalty=1.05, max_batch_size=8,
    )
    return " ".join(sp.decode(r.hypotheses[0][1:]) for r in res)


def traduzir_motor(texto, de, para, motor):
    if motor == "nllb":
        return traduzir_nllb(texto, de, para)
    return carregar().translate(texto, de, para)


# ------------------------------------------------------------ protecao de trechos
PROTEGER = [
    r"!\[\[[^\]]+\]\]",                 # ![[imagem]]
    r"\[\[[^\]]+\]\]",                  # [[link]]
    r"!\[[^\]]*\]\([^)]+\)",            # ![](img)
    r"\]\([^)]+\)",                     # (url) de [texto](url) — o texto e traduzido
    r"`[^`]+`",                         # `codigo`
    r"\$\$[^$]+\$\$|\$[^$\n]+\$",       # formulas
    r"https?://\S+|www\.\S+",           # URLs
    r"<[^>\n]+>",                       # HTML
    r"\[\^[^\]]+\]",                    # notas de rodape
    r"\[\d+(?:[,–\-]\s*\d+)*\]",        # citacoes [1], [12–14]
    r"\b10\.\d{4,9}/\S+",               # DOI
    r"\b[A-Za-z]+-?\d+(?:\.\d+)+[A-Za-z]?\b",   # codigos: IBMP-8.1, IBMP8.2 (o modelo poria virgula)
    r"(?<![\w*])\*[A-Za-z]{1,3}\*(?![\w*])",   # *n*, *P*  (italico curto)
    r"(?<!\w)_[A-Za-z]{1,3}_(?!\w)",            # _P_, _p_
]
RE_PROTEGER = re.compile("|".join(f"(?:{p})" for p in PROTEGER))


# ------------------------------------------------------------ plural e genero
def _sem_acento(s):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def plural_en(frase):
    *ini, ult = frase.split(" ")
    if re.search(r"[^aeiou]y$", ult):
        p = ult[:-1] + "ies"
    elif re.search(r"(s|x|z|ch|sh)$", ult):
        p = ult + "es"
    else:
        p = ult + "s"
    return " ".join(ini + [p])


PREP_PT = {"de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos", "para", "por", "com",
           "a", "ao", "à", "contra", "sem", "entre", "e", "ou", "-"}


PLURAL_IRREG = {"cão": "cães", "pão": "pães", "mão": "mãos", "irmão": "irmãos", "cidadão": "cidadãos",
                "órgão": "órgãos", "capitão": "capitães", "alemão": "alemães", "grão": "grãos"}


def _plural_pt_palavra(w):
    if w.lower() in PLURAL_IRREG:
        return _mesma_caixa(w, PLURAL_IRREG[w.lower()])
    if w.endswith("ão"):
        return w[:-2] + "ões"
    if w[-1].lower() in "aeiouáéíóúâêôãõ":
        return w + "s"
    if w.endswith("al"):
        return w[:-2] + "ais"
    if w.endswith("el"):
        return w[:-2] + ("eis" if _sem_acento(w) != w else "éis")
    if w.endswith("ol"):
        return w[:-2] + "óis"
    if w.endswith("ul"):
        return w[:-2] + "uis"
    if w.endswith("il"):
        return w[:-2] + "is"
    if w.endswith("m"):
        return w[:-1] + "ns"
    if w.endswith("ês"):
        return w[:-2] + "eses"
    if w.endswith(("r", "z", "n")):
        return w + "es"
    return w  # termina em s/x: invariavel


def plural_pt(frase):
    """'antígeno recombinante' -> 'antígenos recombinantes'; 'doença de Chagas' -> 'doenças de Chagas'."""
    out, parar = [], False
    for w in frase.split(" "):
        if w.lower() in PREP_PT:
            parar = True
        if parar or not w or w.isupper() or not re.match(r"[A-Za-zÀ-ÿ]", w):
            out.append(w)
        else:
            out.append(_plural_pt_palavra(w))
    return " ".join(out)


def plural(frase, lingua):
    return plural_pt(frase) if lingua == "pt" else plural_en(frase)


def ja_plural(frase, lingua):
    ult = frase.split(" ")[-1].lower()
    if lingua == "pt":
        return frase.split(" ")[0].lower().endswith("s")
    return ult.endswith("s") and not ult.endswith(("ss", "is", "us"))


FEM_FIM = ("cao", "sao", "dade", "encia", "ancia", "agem", "ose", "ite", "ise", "ude", "ie", "ura", "ola", "eza")
MASC_EM_A = ("sistema", "problema", "programa", "clima", "genoma", "dia", "mapa", "planeta", "esquema",
             "diagrama", "eletrocardiograma", "teorema", "tema", "idioma", "trauma", "carcinoma", "linfoma")


def genero_pt(frase, nota=""):
    if re.search(r"\((f|fem)\.?\)", nota or "", re.I):
        return "f"
    if re.search(r"\((m|masc)\.?\)", nota or "", re.I):
        return "m"
    w = _sem_acento(frase.split(" ")[0].lower())
    w = re.sub(r"(?<=[^s])s$", "", w)  # plural -> singular aproximado
    if w in MASC_EM_A:
        return "m"
    if w.endswith(FEM_FIM) or w.endswith("a"):
        return "f"
    return "m"


def numero_pt(frase):
    w = frase.split(" ")[0].lower()
    return "p" if re.search(r"[^s]s$", w) and not w.endswith(("is", "us", "ês")) else "s"


# artigos/contracoes: (masc. sing., fem. sing., masc. pl., fem. pl.)
# o modelo nao "ve" o termo protegido e erra genero/numero: "o soroprevalência", "ao tutores"
FAMILIAS_DET = [
    ("o", None, "os", None),            # "a"/"as" ficam de fora: tambem sao preposicao
    ("do", "da", "dos", "das"), ("no", "na", "nos", "nas"), ("ao", "à", "aos", "às"),
    ("pelo", "pela", "pelos", "pelas"), ("um", "uma", "uns", "umas"), ("num", "numa", "nuns", "numas"),
    ("este", "esta", "estes", "estas"), ("esse", "essa", "esses", "essas"), ("deste", "desta", "destes", "destas"),
    ("desse", "dessa", "desses", "dessas"), ("neste", "nesta", "nestes", "nestas"), ("nesse", "nessa", "nesses", "nessas"),
    ("seu", "sua", "seus", "suas"), ("todo", "toda", "todos", "todas"), ("nenhum", "nenhuma", None, None),
]
DET = {}
for fam in FAMILIAS_DET:
    for forma in fam:
        if forma:
            DET[forma] = fam
COMPLETA_O = ("o", "a", "os", "as")
RE_DET = re.compile(r"\b(" + "|".join(sorted(DET, key=len, reverse=True)) + r")(\s+)(X\s?Z\s?(\d+)\s?Q\s?X)", re.I)


def det_certo(det, genero, numero):
    fam = DET[det.lower()]
    if fam[0] == "o":
        fam = COMPLETA_O
    idx = {("m", "s"): 0, ("f", "s"): 1, ("m", "p"): 2, ("f", "p"): 3}[(genero, numero)]
    novo = fam[idx] or det.lower()
    return novo[:1].upper() + novo[1:] if det[:1].isupper() else novo


def marcador(i: int) -> str:
    # formato que os modelos OPUS/Argos tendem a copiar intacto
    return f"XZ{i}QX"


RE_MARCADOR = re.compile(r"X\s?Z\s?(\d+)\s?Q\s?X", re.I)


class Protetor:
    def __init__(self, glossario, nao_traduzir, de="en", para="pt"):
        self.itens = []
        self.genero = {}  # indice do marcador -> ("f"/"m", "s"/"p") (so em PT)
        self.minusc = {}  # indice -> forma minuscula (termo capitalizado por estar no inicio da frase)
        self.para = para
        termos = {}
        for g in glossario or []:
            a, b = (g.get("de") or "").strip(), (g.get("para") or "").strip()
            if not (a and b):
                continue
            nota = g.get("nota", "")
            termos.setdefault(a.lower(), (a, b, nota))
            # plural automatico: "sentinel"->"sentinela" tambem cobre "sentinels"->"sentinelas"
            if not ja_plural(a, de) and "(sem plural)" not in nota:
                termos.setdefault(plural(a, de).lower(), (plural(a, de), plural(b, para), nota))
        lista = [(a, b, n) for a, b, n in termos.values()]
        for t in nao_traduzir or []:
            # "colonias (f)" -> mantem "colonias" e usa feminino nos artigos ("nas colonias")
            m = re.match(r"^(.*?)\s*\((f|m)\)\s*$", t or "")
            t, g = (m.group(1), f"({m.group(2)})") if m else (t, "")
            if t:
                lista.append((t, None, g))  # None = manter exatamente como no texto
        # termos mais longos primeiro ("Trypanosoma cruzi" antes de "cruzi")
        lista.sort(key=lambda x: -len(x[0]))
        # fronteira = letra/numero/hifen (o "_" de _italico_ NAO conta como parte da palavra)
        self.termos = [(re.compile(r"(?<![^\W_]|-)" + re.escape(a) + r"(?![^\W_]|-)", re.I), a, b, n)
                       for a, b, n in lista]

    @staticmethod
    def _caixa(achado, fonte, destino):
        # so poe maiuscula se a maiuscula do texto NAO faz parte do termo (inicio de frase):
        # "Seropositivity was..." -> "Soropositividade foi...", mas "Chagas disease" -> "doença de Chagas"
        if achado[:1].isupper() and fonte[:1].islower() and destino[:1].islower():
            return destino[:1].upper() + destino[1:]
        return destino

    def guardar(self, valor, genero=None, minuscula=None):
        self.itens.append(valor)
        i = len(self.itens) - 1
        if genero:
            self.genero[i] = genero
        if minuscula:
            self.minusc[i] = minuscula  # forma a usar se o termo nao ficar no inicio da frase
        return marcador(i)

    def _termo(self, m, fonte, destino, nota):
        g = None
        if self.para == "pt" and (destino is not None or re.search(r"\((f|m)\)", nota or "")):
            base = destino if destino is not None else m.group(0)
            g = (genero_pt(base, nota), numero_pt(base) if destino is not None else
                 ("p" if m.group(0).lower().endswith("s") else "s"))
        if destino is None:
            return self.guardar(m.group(0), g)
        final = self._caixa(m.group(0), fonte, destino)
        return self.guardar(final, g, destino if final != destino else None)

    def concordar(self, t: str) -> str:
        """Ajusta artigos ao genero/numero do termo: 'o soroprevalência' -> 'a soroprevalência',
        'ao tutores' -> 'aos tutores', 'no colonias' -> 'nas colonias'."""
        def f(m):
            det, esp, mk, i = m.group(1), m.group(2), m.group(3), int(m.group(4))
            gn = self.genero.get(i)
            if not gn:
                return m.group(0)
            return det_certo(det, *gn) + esp + mk
        return RE_DET.sub(f, t) if self.para == "pt" else t

    def proteger(self, s: str) -> str:
        s = RE_PROTEGER.sub(lambda m: self.guardar(m.group(0)), s)
        for rx, fonte, destino, nota in self.termos:
            s = rx.sub(lambda m, f=fonte, d=destino, n=nota: self._termo(m, f, d, n), s)
        # _termo_ / *termo* : protege o termo JUNTO com os marcadores de italico/negrito
        def junto(m):
            i = int(m.group(2))
            mk = m.group(1)
            low = self.minusc.get(i)
            return self.guardar(mk + self.itens[i] + mk, self.genero.get(i), mk + low + mk if low else None)
        s = re.sub(r"(\*{1,2}|_{1,2})XZ(\d+)QX\1", junto, s)
        return s

    def restaurar(self, s: str, avisos: list) -> str:
        usados = set()

        def troca(m):
            i = int(m.group(1))
            usados.add(i)
            if i >= len(self.itens):
                return m.group(0)
            # termo que estava no inicio da frase mas o modelo moveu para o meio -> minuscula
            valor = self.itens[i]
            if i in self.minusc and not re.search(r"(^|[.!?:]\s+|^[\s\"“(*_]*)$", s[: m.start()]):
                valor = self.minusc[i]
            # _italico_ colado em palavra ("por_T. cruzi_em") -> separa com espaco
            if valor[:1] in "_*":
                if m.start() > 0 and s[m.start() - 1].isalnum():
                    valor = " " + valor
                if m.end() < len(s) and s[m.end()].isalnum():
                    valor = valor + " "
            return valor

        s = RE_MARCADOR.sub(troca, s)
        return s


# ------------------------------------------------------------ pos-correcao
# o modelo Argos EN->PT mistura portugues europeu: normaliza para o Brasil
PT_BR = {
    "indirecto": "indireto", "directo": "direto", "directamente": "diretamente", "facto": "fato",
    "acção": "ação", "acções": "ações", "objectivo": "objetivo", "objectivos": "objetivos",
    "efectivo": "efetivo", "efectiva": "efetiva", "efectivamente": "efetivamente", "selecção": "seleção",
    "contacto": "contato", "contactos": "contatos", "óptimo": "ótimo", "actual": "atual",
    "actualmente": "atualmente", "actuais": "atuais", "protecção": "proteção", "registo": "registro",
    "registos": "registros", "equipa": "equipe", "ficheiro": "arquivo", "utilizador": "usuário",
    "utilizadores": "usuários", "detecção": "detecção", "colecção": "coleção", "colectado": "coletado",
    "colectados": "coletados", "recolha": "coleta", "projecto": "projeto", "projectos": "projetos",
    "respectivo": "respectivo", "electrocardiograma": "eletrocardiograma", "eléctrico": "elétrico",
    "característica": "característica", "factor": "fator", "factores": "fatores", "sector": "setor",
    "infeccioso": "infeccioso", "génese": "gênese", "genómico": "genômico", "genoma": "genoma",
    "anónimo": "anônimo", "económico": "econômico", "fenómeno": "fenômeno", "período": "período",
    "prémio": "prêmio", "académico": "acadêmico", "ténue": "tênue", "proteína": "proteína",
    "bactéria": "bactéria", "conectado": "conectado", "estatisticamente": "estatisticamente",
    "comummente": "comumente", "facultativo": "facultativo", "adoptado": "adotado", "adopção": "adoção",
    "reflecte": "reflete", "reflectem": "refletem", "reflectir": "refletir", "detectado": "detectado",
    "receptor": "receptor", "excepção": "exceção", "excepto": "exceto", "exacto": "exato",
    "característico": "característico", "aspecto": "aspecto", "electrónico": "eletrônico",
    "electrónica": "eletrônica", "electrónicos": "eletrônicos", "tónico": "tônico", "crónico": "crônico",
    "crónica": "crônica", "crónicos": "crônicos", "crónicas": "crônicas", "anatómico": "anatômico",
    "imunológico": "imunológico", "polímero": "polímero", "cardíaco": "cardíaco", "seropositivo": "soropositivo",
    "seropositivos": "soropositivos", "seropositiva": "soropositiva", "seropositivas": "soropositivas",
    "seronegativo": "soronegativo", "seronegativos": "soronegativos", "seronegativa": "soronegativa",
    "seronegativas": "soronegativas", "serológico": "sorológico", "serológicos": "sorológicos",
    "serológica": "sorológica", "serológicas": "sorológicas", "seroprevalência": "soroprevalência",
    "secção": "seção", "secções": "seções", "facturação": "faturamento", "ganho": "ganho",
}
RE_PT_BR = re.compile(r"\b(" + "|".join(sorted(map(re.escape, PT_BR), key=len, reverse=True)) + r")\b", re.I)


def _mesma_caixa(original, novo):
    return novo[:1].upper() + novo[1:] if original[:1].isupper() and novo[:1].islower() else novo


def compilar_correcoes(correcoes):
    """Tabela 'Correções' do glossário: tradução errada -> certa, aplicada depois do modelo."""
    out = []
    for c in correcoes or []:
        a, b = (c.get("errado") or "").strip(), (c.get("certo") or "").strip()
        if a and b:
            out.append((re.compile(r"(?<![^\W_])" + re.escape(a) + r"(?![^\W_])", re.I), b))
    out.sort(key=lambda x: -len(x[0].pattern))
    return out


def pos_corrigir(t: str, para: str, correcoes=()) -> str:
    # *  texto  *  ->  *texto*   (o modelo separa os marcadores de enfase)
    # (o marcador de abertura precisa vir depois de espaco/inicio, senao confunde o FIM de um
    #  italico com o INICIO do proximo: "_T. cruzi_ em cães ... por _T. cruzi_")
    t = re.sub(r"(?<![^\s(\[])(\*{1,2}|_{1,2})\s+([^*_\n]{1,80}?)\s+\1(?![^\s.,;:)\]])", r"\1\2\1", t)
    t = re.sub(r"(?<![^\s(\[])(\*{1,2})\s+([^*\n]{1,80}?)\1(?=\W|$)", r"\1\2\1", t)
    # negrito longo (paragrafo inteiro, pode conter _italico_): "** Os cães … em **" -> "**Os cães … em**"
    t = re.sub(r"(?<![^\s(\[])\*\*\s+([^*\n]+?)\s+\*\*(?![^\s.,;:)\]])", r"**\1**", t)
    # espacos que o modelo come em volta de trechos em italico: ",_P_" / "_T. cruzi_baixo"
    t = re.sub(r"([,;:])(?=[_*][^\s_*])", r"\1 ", t)
    t = re.sub(r"((?:^|(?<=\s))_[^_\n\]]+?_)(?=[A-Za-zÀ-ÿ])", r"\1 ", t)
    if para == "pt":
        t = RE_PT_BR.sub(lambda m: _mesma_caixa(m.group(0), PT_BR[m.group(0).lower()]), t)
    for rx, certo in correcoes:
        t = rx.sub(lambda m, c=certo: _mesma_caixa(m.group(0), c), t)
    return t


# ------------------------------------------------------------ traducao linha a linha
RE_PREFIXO = re.compile(r"^(\s*(?:>\s*)*(?:\[![\w-]+\][+-]?\s*)?(?:#{1,6}\s+|[-*+]\s+(?:\[.\]\s+)?|\d+[.)]\s+)?)")
RE_NUM = re.compile(r"\d+(?:[.,]\d+)*")


def numeros(s):
    # so os digitos: 5.1 (EN) e 5,1 (PT) contam como o mesmo numero
    return sorted(re.sub(r"[.,]", "", n) for n in RE_NUM.findall(re.sub(r"XZ\d+QX", "", s)))


def limpar_entrada(s: str) -> str:
    """Defeitos comuns de texto vindo de PDF, antes de traduzir."""
    s = re.sub("­\\s*", "", s)                       # hifen invisivel: "oper­ ational" -> "operational"
    s = re.sub(r"\*\*\s*_\*\*(.+?)\*\*_\s*\*\*", r" _\1_ ", s)  # **... _**T. cruzi**_ ...** -> italico dentro do negrito
    s = re.sub(r"\*\*\s+\*\*", " ", s)                      # "linha** **linha" -> um so trecho em negrito
    return re.sub(r"[ \t]{2,}", " ", s)


def traduzir_trecho(txt, de, para, prot, avisos, correcoes=(), motor="argos"):
    if not re.search(r"[A-Za-zÀ-ÿ]{2,}", txt):
        return txt
    esp_ini = txt[: len(txt) - len(txt.lstrip())]
    esp_fim = txt[len(txt.rstrip()):]
    miolo = limpar_entrada(txt.strip())
    p = prot.proteger(miolo)
    if not re.search(r"[A-Za-zÀ-ÿ]{2,}", RE_MARCADOR.sub("", p)):
        # so tinha links/termos protegidos: nada para o modelo, mas os termos do
        # glossario ainda precisam ser trocados (ex.: celula "Free-roaming dog")
        t = pos_corrigir(prot.restaurar(p, avisos), para, correcoes)
        if miolo[:1].isupper() and t[:1].islower():
            t = t[:1].upper() + t[1:]
        return esp_ini + t + esp_fim
    t = traduzir_motor(p, de, para, motor)
    faltando = {int(m) for m in re.findall(r"XZ(\d+)QX", p)} - {int(m.group(1)) for m in RE_MARCADOR.finditer(t)}
    t = pos_corrigir(prot.restaurar(prot.concordar(t), avisos), para, correcoes)
    # decimais do original que o modelo separou: "5, 1%" -> "5,1%" (sep. decimal da lingua de destino)
    sep = "," if para == "pt" else "."
    # (so numeros soltos: "IBMP-8.1", "v3.22" sao codigos e ficam como estao)
    for inteiro, frac in set(re.findall(r"(?<![\w.,-])(\d+)[.,](\d+)(?![\w-])", miolo)):
        t = re.sub(rf"(?<![\w.,-]){inteiro}\s*[.,]\s*{frac}(?![\d\w-])", f"{inteiro}{sep}{frac}", t)
    if miolo[:1].isupper() and t[:1].islower():
        t = t[:1].upper() + t[1:]
    if faltando:
        perdidos = [prot.itens[i] for i in sorted(faltando)]
        t += " " + " ".join(perdidos)
        avisos.append(f"Trecho protegido reposicionado no fim da frase: {', '.join(perdidos)[:80]}")
    if numeros(miolo) != numeros(t):
        avisos.append(f"Números diferentes em: “{miolo[:70]}…”")
    return esp_ini + t + esp_fim


def traduzir(texto, de, para, glossario=None, nao_traduzir=None, correcoes=None, motor="argos"):
    prot = Protetor(glossario, nao_traduzir, de, para)
    corr = compilar_correcoes(correcoes)
    avisos = []
    linhas = texto.split("\n")
    out = []
    em_codigo = False
    em_front = bool(linhas and linhas[0].strip() == "---")
    for n, linha in enumerate(linhas):
        s = linha.strip()
        if em_front:
            out.append(linha)
            if n > 0 and s == "---":
                em_front = False
            continue
        if s.startswith("```"):
            em_codigo = not em_codigo
            out.append(linha)
            continue
        if em_codigo or not s or re.fullmatch(r"[-*_=\s|:]+", s):
            out.append(linha)
            continue
        if s.startswith("|"):  # linha de tabela: traduz celula a celula
            celulas = linha.split("|")
            out.append("|".join(traduzir_trecho(c, de, para, prot, avisos, corr, motor) if c.strip() else c
                                for c in celulas))
            continue
        pre = RE_PREFIXO.match(linha).group(1)
        out.append(pre + traduzir_trecho(linha[len(pre):], de, para, prot, avisos, corr, motor))
    # avisos repetidos so uma vez
    vistos, unicos = set(), []
    for a in avisos:
        if a not in vistos:
            vistos.add(a)
            unicos.append(a)
    return "\n".join(out), unicos


# ------------------------------------------------------------ servidor stdin/stdout
def servir():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    inicial = sys.argv[sys.argv.index("--motor") + 1] if "--motor" in sys.argv else "argos"
    try:
        carregar_nllb() if inicial == "nllb" else carregar()
        print(json.dumps({"pronto": True, "motor": inicial,
                          "nllb": (NLLB_DIR / "model.bin").exists()}), flush=True)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"pronto": False, "erro": str(e)}), flush=True)
        return
    for linha in sys.stdin:
        if not linha.strip():
            continue
        req = {}
        try:
            req = json.loads(linha)
            texto, avisos = traduzir(req["texto"], req.get("de", "en"), req.get("para", "pt"),
                                     req.get("glossario"), req.get("naoTraduzir"), req.get("correcoes"),
                                     req.get("motor", "argos"))
            resp = {"id": req.get("id"), "ok": True, "texto": texto, "avisos": avisos}
        except Exception as e:  # noqa: BLE001
            resp = {"id": req.get("id") if isinstance(req, dict) else None, "ok": False, "erro": str(e)}
        print(json.dumps(resp, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if "--teste" in sys.argv:
        sys.stdout.reconfigure(encoding="utf-8")
        exemplo = (
            "## Results\n"
            "> [!info] Key finding\n"
            "> Seropositivity was identified in 9 dogs (5.1%) using indirect ELISA [12].\n"
            "Domestic dogs are sentinels of *Trypanosoma cruzi* infection, see [[Doença de Chagas]].\n"
            "| Variable | Positive n (%) |\n|---|---|\n| Female dogs | 7 (77.8) |"
        )
        motor = sys.argv[sys.argv.index("--motor") + 1] if "--motor" in sys.argv else "argos"
        t, av = traduzir(exemplo, "en", "pt",
                         [{"de": "sentinels", "para": "sentinelas epidemiológicos"},
                          {"de": "seropositivity", "para": "soropositividade"}],
                         ["ELISA", "Trypanosoma cruzi"], motor=motor)
        print(t)
        print("AVISOS:", av)
    else:
        servir()
