# AmperoStompII-MCP

Dois servidores MCP para controlar, pelo Claude, uma pedaleira **Hotone Ampero II Stomp** e um controlador
**M-Vave Chocolate Plus**, ambos ligados no PC por USB MIDI.

*Read in English: [README.md](README.md)*

**App para celular:** [Ampero Remoto](https://github.com/JuliaNazka/ampero-remoto), o mesmo protocolo em JavaScript (PWA com Web MIDI) para controlar a pedaleira pelo Android. [Abrir o app](https://julianazka.github.io/ampero-remoto/).

Projeto pessoal, sem relação com a Hotone nem com a M-Vave. O protocolo SysEx dos dois aparelhos foi decifrado
observando o tráfego dos editores oficiais; use por sua conta.

## Por que este projeto existe

```mermaid
flowchart TD
    P1["Ampero II Stomp<br/>o manual só documenta CCs;<br/>cena, knob, modelo e salvar<br/>só pelo editor do Windows"]
    P2["Chocolate Plus<br/>configuração só pelo CubeSuite;<br/>o firmware 010 ignorava o<br/>modo avançado que ele gravava"]
    P3["Objetivo<br/>pedir mudanças em linguagem natural<br/>e tocar ao vivo sem PC"]
    D["Decifrar os protocolos SysEx<br/>observando os editores oficiais"]
    M["Dois servidores MCP<br/>o Claude lê e grava os dois aparelhos"]
    A["App Ampero Remoto<br/>o mesmo protocolo no celular Android"]
    L["Chocolate liga e desliga slots da Ampero<br/>por Bluetooth, sem PC no palco"]
    P1 --> D
    P2 --> D
    P3 --> D
    D --> M
    D --> A
    M --> L
```

## Arquitetura

```mermaid
flowchart TB
    C["Claude<br/>(Claude Code / Desktop)"]

    subgraph PC["PC"]
        direction LR
        subgraph AMP["ampero_mcp.py"]
            H["hotone.py<br/>quadros SysEx, nibbles, soma"]
            Z["lzo.py<br/>dump do patch em LZO1X"]
            J["models.json<br/>gerado pelo make_models.py"]
        end
        subgraph CHO["chocolate_mcp.py"]
            K["choco.py<br/>empacotamento 7 bits, mapa da memória"]
            B["backups .fcp"]
        end
        R["mido + python-rtmidi"]
        E["Editores oficiais<br/>editor Ampero II, CubeSuite<br/>(só referência do protocolo)"]
    end

    S["Hotone Ampero II Stomp"]
    F["M-Vave Chocolate Plus"]
    X["Receptor Bluetooth MS1"]
    W["Ampero Remoto<br/>Chrome no Android, Web MIDI"]

    C -- "MCP por stdio" --> AMP
    C -- "MCP por stdio" --> CHO
    AMP --> R
    CHO --> R
    E -. "banco de modelos do editor" .-> J
    R -- "USB MIDI: CC + SysEx" --> S
    R -- "USB MIDI: SysEx lê/grava memória" --> F
    F -- "MIDI Bluetooth: CC 48-59" --> X
    X -- "DIN MIDI IN" --> S
    W -- "USB OTG: mesmo SysEx" --> S
```

## ampero: Hotone Ampero II Stomp

Testado com firmware 2.4.0 e editor 1.4.0.

- **CC (tabela do manual 1.3.0):** `select_patch`, `step_patch`, `step_bank`, `set_slot` (liga e desliga A1–B6),
  `tuner`, `set_tempo`, `tap_tempo`, `set_patch_volume`, `expression`, `quick_access`, `looper`, `device_mode`,
  `send_raw`.
- **SysEx:** `read_patch` (cadeia, modelos, knobs, liga/desliga e volume do patch por cena), `list_patches`, `select_scene`,
  `set_param`, `set_model`, `save_patch`, `list_models`.
- `listen` mostra o que a pedaleira manda.

Mudanças de knob, modelo e cena valem na hora, mas só ficam no patch com `save_patch`.
O volume do patch fica guardado por cena. As cenas 2 e 3 usam o volume da cena 1 até que `set_patch_volume` seja
enviado com essa cena ativa.

Na Stomp: GLOBAL > MIDI > MIDI IN SOURCE em "USB Only" ou "Mixed". O canal de entrada USB tem que bater com
a variável `AMPERO_CHANNEL` (padrão 5).

**models.json** (nomes dos modelos e parâmetros) não está no repositório, porque os dados são da Hotone. Com o
editor oficial instalado, gere com:

```
python ampero/make_models.py
```

Ele escolhe sozinho o banco mais novo do editor e guarda também a descrição e o equipamento original de cada modelo, para a IA buscar pelo nome do pedal ou amplificador. Quem gerou o `models.json` antes precisa rodar de novo.

**rig.md** guarda o seu equipamento. Copie `ampero/rig.example.md` para `ampero/rig.md` e preencha guitarra, captadores, efeitos externos no FX loop e caminho de saída. A IA lê o arquivo antes de montar um timbre e também pode editá-lo durante a conversa (o conteúdo anterior vai para `rig.md.bak`). O arquivo fica só no seu PC e não entra no git.

**Medição de volume.** O `measure_level` precisa do ffmpeg. Ele grava a entrada de áudio USB da pedaleira por alguns segundos e guarda só os números de volume, não a gravação. Use `AMPERO_AUDIO_DEVICE` ou `AMPERO_FFMPEG` para trocar o nome da entrada ou o caminho do ffmpeg.

Detalhes do protocolo no topo de `ampero/hotone.py`. O dump de patch vem comprimido em LZO1X (`ampero/lzo.py`).

## chocolate: M-Vave Chocolate Plus

Lê e grava a configuração dos pedais pela USB, como o CubeSuite faz. A chave do Chocolate tem que estar em **U**.

- `read_buttons` / `set_button`: modo Advanced custom (modo de pisada e até 16 mensagens por banco).
  Funciona no firmware 012; o 010 não lê esse formato.
- `read_stomp` / `set_stomp`: modo Custom, um CC por pedal, alternando 127/0 a cada pisada.
- `listen`, `backup`, `restore`: escuta as pisadas e salva ou volta a memória inteira (arquivo .fcp, igual ao
  Export do CubeSuite).

Os backups ficam em `chocolate/backups/` (fora do repositório). Protocolo e mapa da memória no topo de
`chocolate/choco.py`.

## Instalação

### Como plugin do Claude Code

Você precisa de Windows, do editor oficial da Hotone para o Ampero II (as ferramentas leem a lista de modelos dele) e
do Claude Code 2.1.275 ou mais novo.

1. Instale o [uv](https://docs.astral.sh/uv/) uma vez. Ele busca um Python adequado e os pacotes do servidor:

   ```
   winget install --id astral-sh.uv -e
   ```

   Depois feche o terminal e abra de novo, para o Claude Code começar com o novo `PATH`.

2. No Claude Code, instale o plugin:

   ```
   /plugin install ampero-talkbox --marketplace YoonRain99/ampero-talkbox
   ```

   O Claude Code pede três configurações: uma pasta de dados, o firmware da pedaleira (as escritas só abrem com
   `2.5.0`) e o canal MIDI USB da pedaleira. Backups, log de erros, `rig.md` e `models.json` ficam na pasta de dados,
   então escolha uma pasta fora do plugin, por exemplo em Documentos. Se o resumo da instalação disser
   `Run /reload-plugins to apply`, rode esse comando. Não precisa reiniciar.

3. A primeira partida demora um pouco mais: o uv instala os pacotes e o servidor gera o `models.json` na pasta de
   dados a partir dos dados do editor. O `status` mostra a pasta de dados e se o `models.json` carregou.

### À mão

Você precisa de Windows, Python 3.11 ou 3.12 (o python-rtmidi ainda não tem pacotes Windows para versões mais novas)
e do editor oficial da Hotone para o Ampero II (as ferramentas leem a lista de modelos dele). Por padrão o servidor
guarda backups, log de erros, `rig.md` e `models.json` na pasta `ampero`; defina `AMPERO_HOME` para usar outra pasta.

1. Crie um ambiente virtual na pasta do repositório e instale os pacotes:

   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install mido python-rtmidi "mcp>=2"
   ```

2. Gere o `ampero/models.json` a partir dos dados do editor. O arquivo fica no seu PC e não vai para o repositório:

   ```
   .venv\Scripts\python ampero\make_models.py
   ```

3. Opcional: copie `ampero/rig.example.md` para `ampero/rig.md` e descreva seu equipamento; a ferramenta `rig` lê
   esse arquivo. `measure_level` precisa do [ffmpeg](https://ffmpeg.org/) (`AMPERO_FFMPEG` define o caminho e
   `AMPERO_AUDIO_DEVICE`, o dispositivo de gravação).

4. Registre o servidor no Claude Code. Escreva os caminhos com barras normais (`/`): se o comando rodar com o prefixo
   `!` do Claude Code, o bash apaga as barras invertidas e o caminho quebra.

   ```
   claude mcp add ampero -s user -e AMPERO_FIRMWARE=2.5.0 -e AMPERO_CHANNEL=5 -- C:/caminho/para/ampero-talkbox/.venv/Scripts/python.exe C:/caminho/para/ampero-talkbox/ampero/ampero_mcp.py
   ```

   `AMPERO_CHANNEL` é o canal de entrada MIDI USB da pedaleira (veja a configuração da Stomp acima).
   `AMPERO_FIRMWARE` libera as escritas descritas na seção sobre escritas deste fork.

5. Reinicie o Claude Code. Uma sessão já aberta não carrega um servidor adicionado depois que ela começou. Confira
   o registro com `claude mcp get ampero`: deve aparecer `Connected`.

Também dá para registrar à mão no `~/.claude.json`, em `mcpServers`:

```json
"ampero": {
  "type": "stdio",
  "command": "C:/caminho/para/ampero-talkbox/.venv/Scripts/python.exe",
  "args": ["C:/caminho/para/ampero-talkbox/ampero/ampero_mcp.py"],
  "env": { "AMPERO_CHANNEL": "5", "AMPERO_FIRMWARE": "2.5.0" }
},
"chocolate": {
  "type": "stdio",
  "command": "C:/caminho/para/ampero-talkbox/.venv/Scripts/python.exe",
  "args": ["C:/caminho/para/ampero-talkbox/chocolate/chocolate_mcp.py"]
}
```

Com o Python da Microsoft Store, rode com `-E` antes do caminho do script.
