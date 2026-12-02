# 🌐 Tradutor Científico para Obsidian

Plugin do [Obsidian](https://obsidian.md) para traduzir textos científicos **inglês ⇄ português** sem sair da nota, com um **glossário que o tradutor é obrigado a seguir**.

Funciona **100% offline** (modelos locais, sem internet e sem custo) e, se você quiser, também com o **Claude** (API da Anthropic) para melhor qualidade.

![Painel do tradutor ao lado da nota](docs/prints/01-painel.png)

---

## ✨ O que ele faz

- **Três motores**, escolhidos no topo do painel:
  | Motor | Como funciona | Quando usar |
  |---|---|---|
  | **Rápido** | [Argos Translate](https://github.com/argosopentech/argos-translate) (OPUS-MT), local | Leitura do dia a dia: instantâneo |
  | **Offline+** | [NLLB-200 1.3B](https://huggingface.co/facebook/nllb-200-1.3B) da Meta via CTranslate2 (int8), local | Melhor qualidade sem internet (~1 s por frase) |
  | **Claude** | API da Anthropic (Opus / Sonnet / Haiku) | Texto para publicar; tirar dúvidas |
- **Glossário imposto**: uma nota do cofre (`Glossário de Tradução`) define termos que *sempre* serão traduzidos do mesmo jeito, termos que *não* devem ser traduzidos (espécies, siglas, marcas) e correções de erros recorrentes do modelo.
- **Preserva o Markdown do Obsidian**: `[[links]]`, `![[imagens]]`, `código`, blocos de código, fórmulas `$...$`, URLs, citações `[12]`, notas de rodapé, DOIs, frontmatter, tabelas, títulos, listas e callouts.
- **Confere a tradução sozinho**: avisa se algum número mudou, se um termo do glossário não foi respeitado ou se um link sumiu.
- **Ajustes para o português do Brasil**: converte formas de Portugal (*facto → fato*, *seropositivo → soropositivo*), corrige artigos (*o soroprevalência → a soroprevalência*), plural e gênero dos termos do glossário, e separador decimal (*5.1% → 5,1%*).

## 📸 Como usar

### 1. Painel lateral
Clique no ícone 🌐 da barra lateral (ou `Ctrl+P` → *Abrir painel do tradutor*). Cole um texto ou clique em **Usar seleção da nota**, e depois **Traduzir** (`Ctrl+Enter`).
O resultado é editável e pode ser **copiado**, **inserido abaixo** ou **substituir a seleção**. Depois de uma tradução offline, o botão **✨ Tirar dúvida: comparar com Claude** mostra as duas versões lado a lado.

### 2. Traduzir e colar abaixo — `Ctrl+Alt+T`
Selecione um trecho e aperte `Ctrl+Alt+T`. A tradução aparece logo abaixo, num bloco recolhível, e você pode continuar escrevendo enquanto ela é feita.

![Tradução colada abaixo do trecho](docs/prints/02-colar-abaixo.png)

### 3. Menu do botão direito
Com um texto selecionado: **Traduzir e colar abaixo**, **Traduzir seleção (painel)**, **Traduzir com Claude** (se houver chave) e **Adicionar ao glossário**.

<img src="docs/prints/03-menu-botao-direito.png" alt="Menu do botão direito" width="480">

### 4. Adicionar termos ao glossário
O termo selecionado já vem preenchido e o motor offline sugere a tradução. Dá para marcar **Não traduzir este termo**.

![Adicionar ao glossário](docs/prints/04-glossario-modal.png)

### 5. Traduzir a nota inteira
`Ctrl+P` → *Traduzir nota inteira* (ou o link no rodapé do painel). Cria `Nome da nota (PT).md` ao lado da original, com um cabeçalho e, no fim, a lista de **pontos para conferir**. Com o Claude, mostra antes o custo estimado.

![Nota inteira traduzida, com pontos para conferir](docs/prints/06-nota-inteira.png)

## 📘 O glossário

Crie uma nota chamada **`Glossário de Tradução`** em qualquer pasta do cofre (ou use *Abrir glossário*, que cria uma). O plugin lê três seções:

```markdown
## Termos

| Inglês | Português | Observação |
|---|---|---|
| seroprevalence | soroprevalência | |
| sentinel | sentinela | (f) |
| vector control | controle vetorial | (sem plural) |

## Não traduzir

- Trypanosoma cruzi
- ELISA
- colonias (f)

## Correções

| Tradução errada | Correta |
|---|---|
| parasita | parasito |
| estirpe | cepa |
```

- **Termos** valem nos dois sentidos. Escreva no singular: o plural é automático (*sentinel → sentinela* também cobre *sentinels → sentinelas*).
- `(f)` / `(m)` na observação corrige o gênero dos artigos; `(sem plural)` desliga o plural automático.
- Subtítulos `###` dentro de *Termos* podem organizar o glossário por tema.
- **Correções** são aplicadas depois do modelo (só EN→PT).

Há um glossário completo de parasitologia/epidemiologia (≈320 entradas) em [`exemplos/Glossário de Tradução.md`](exemplos/Glossário%20de%20Tradução.md).

## ⚙️ Como funciona por dentro

```
Obsidian (main.js)                          Python (motor-offline/tradutor_offline.py)
──────────────────                          ─────────────────────────────────────────
lê o glossário da nota  ─┐
divide o texto em blocos │  JSON por linha   protege links, código, fórmulas, termos
(sem cortar código)      ├────────────────►  (troca por marcadores XZ0QX…)
                         │  stdin / stdout   traduz linha a linha (Argos ou NLLB)
                         │◄────────────────  restaura, corrige artigos, PT-BR, decimais
confere números/termos/  │                   devolve {texto, avisos}
links e mostra avisos   ─┘
```

- O processo Python é aberto **uma vez** e fica com o modelo carregado (opção *Pré-carregar ao abrir o Obsidian*), então as traduções seguintes são imediatas.
- No modo **Claude**, o texto vai para a API com um prompt de tradutor científico que inclui o glossário; o prompt de sistema usa *prompt caching* para baratear pedidos repetidos.
- **Portátil**: o plugin procura uma pasta `.ferramentas` (com `python\python.exe`) subindo a partir do cofre, então funciona num HD externo com qualquer letra de unidade.

## 📦 Instalação

### Plugin
1. Copie `main.js`, `manifest.json`, `styles.css` e `painel.html` para `<seu cofre>/.obsidian/plugins/tradutor-cientifico/`.
2. Em *Configurações → Plugins da comunidade*, ative **Tradutor Científico**.

> Só funciona no Obsidian **desktop** (usa Python local).

### Motor offline (opcional, mas recomendado)
Requer Python 3.10+:

```powershell
pip install -r motor-offline/requirements.txt
```

1. **Modelos do Argos (Rápido)**: instale os pacotes `en→pt` e `pt→en`:
   ```powershell
   python -c "import argostranslate.package as p; p.update_package_index(); [p.install_from_path(x.download()) for x in p.get_available_packages() if {x.from_code, x.to_code} == {'en', 'pt'}]"
   ```
2. **NLLB-200 (Offline+)**: converta o modelo para CTranslate2 int8 e aponte a variável `NLLB_DIR` para a pasta (precisa conter `model.bin` e `sentencepiece.bpe.model`):
   ```powershell
   ct2-transformers-converter --model facebook/nllb-200-1.3B --quantization int8 --output_dir nllb-200-1.3B-int8
   ```
3. Nas configurações do plugin, preencha **Python** (caminho do `python.exe`) e **Script** (caminho de `tradutor_offline.py`) — ou use a estrutura portátil:
   ```
   <raiz>\obsidian\.ferramentas\python\python.exe
   <raiz>\obsidian\.ferramentas\tradutor\tradutor_offline.py
   <raiz>\ollama\argos-packages\         (modelos Argos)
   <raiz>\ollama\nllb-200-1.3B-int8\     (modelo NLLB)
   ```

Teste rápido do motor, sem o Obsidian:

```powershell
python motor-offline/tradutor_offline.py --teste
```

### Claude (opcional)
Coloque sua chave da API da Anthropic em *Configurações → Tradutor Científico*. A chave fica salva só no seu computador (`data.json` dentro da pasta do plugin) — **não suba esse arquivo para o Git**.

![Configurações](docs/prints/05-configuracoes.png)

## 🔒 Privacidade

- Nos modos **Rápido** e **Offline+**, nada sai do seu computador.
- No modo **Claude**, o trecho traduzido e o glossário são enviados à API da Anthropic.

## Licença

[MIT](LICENSE)
