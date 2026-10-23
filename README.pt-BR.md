# pichau-aqua-240x-linux-driver

Driver não-oficial para Linux do display da bomba do water cooler **Pichau Aqua 240X**.

Não existe driver oficial para Linux desse dispositivo — o fabricante só disponibiliza um app pra
Windows ("PC SmartMonitor LED"). Sem ele, o mostrador da bomba fica travado mostrando **"88"** pra
sempre. Este projeto fez engenharia reversa do protocolo de comunicação do app oficial do Windows e
reimplementou ele do zero como um driver Python pequeno e independente, pra o display mostrar
estatísticas reais de CPU/GPU no Linux.

*(English: see [README.md](README.md) for the English version.)*

## Isso serve pro meu water cooler?

Isso foi construído e testado num **Pichau Aqua 240X**. O chip do display da bomba é um
QinHeng/WCH "Temp-DISP" (USB `1a86:484a`). Se o seu cooler usa exatamente esse mesmo chip — o que
acontece com produtos "rebrandeados", já que o fabricante (Guangzhou Haiji Intelligent Technology)
é um OEM/ODM que revende esse display com marca de vários lojistas diferentes — esse driver
provavelmente funciona pra você também. Confira com:

```bash
lsusb | grep -i 1a86
```

Se aparecer uma linha, você está com sorte. Se não aparecer, esse driver não vai ajudar (mas o
[documento do protocolo](docs/PROTOCOL.md) ainda pode te economizar tempo se você estiver fazendo
engenharia reversa de um dispositivo diferente com a mesma família de chip).

## Testado em

Sendo direto sobre isso em vez de só alegar compatibilidade ampla:

| Componente | Confirmado funcionando | Implementado, não verificado pessoalmente |
|---|---|---|
| Distro | Ubuntu 24.04 LTS | Debian, Mint, Pop!_OS, Fedora, RHEL/CentOS Stream, Arch, Manjaro, EndeavourOS, openSUSE, Alpine (qualquer distro baseada em systemd em que o `install.sh` detecte um gerenciador de pacotes) |
| CPU | Intel (via `coretemp`) | AMD (`k10temp`/`zenpower`) |
| GPU | NVIDIA (`nvidia-smi`) | AMD (`amdgpu` via sysfs) |

A coluna "não verificado pessoalmente" foi escrita corretamente até onde meu conhecimento de como
esses sistemas funcionam alcança (nomes reais de driver hwmon, nomes reais de pacote por distro,
etc.), e não há motivo conhecido pra não funcionar — mas nunca rodei nesse hardware/distro de
verdade. **Se você testar em algo dessa coluna, um relato (funcionou / não funcionou) numa issue do
GitHub é genuinamente útil** — ver [CONTRIBUTING.md](CONTRIBUTING.md) (em inglês).

## O que ele faz

- Detecta o display automaticamente (por vendor/product ID USB, não por um caminho fixo de
  dispositivo, então continua funcionando mesmo se o dispositivo aparecer com um nome diferente).
- Lê temperatura, frequência, utilização **reais** da CPU, e uso de RAM, direto do kernel Linux.
- Lê temperatura/utilização/clock/VRAM/fan **reais** da GPU — tenta NVIDIA primeiro (`nvidia-smi`),
  cai automaticamente pra AMD (`amdgpu` via sysfs) se não achar. Sem GPU, ou uma não suportada? O
  driver continua rodando normal, só manda `0` nesses campos.
- Manda uma atualização a cada 1 segundo — o mesmo intervalo que o app original do Windows usa
  (confirmado decompilando o binário).
- Roda como um serviço em segundo plano que inicia no boot e se mantém vivo sozinho.

## Instalação

```bash
git clone https://github.com/alexpedrozawd/pichau-aqua-240x-linux-driver.git
cd pichau-aqua-240x-linux-driver
./install.sh
```

O `install.sh` foi feito pra funcionar em qualquer distro baseada em systemd desde
aproximadamente 2020 (Debian, Ubuntu, Linux Mint, Pop!_OS, Fedora, RHEL/CentOS Stream, Arch,
Manjaro, EndeavourOS, openSUSE, e outras). Ele detecta seu gerenciador de pacotes (`apt`, `dnf`,
`yum`, `pacman`, `zypper`, ou `apk`) e:

1. Instala `python3` (e opcionalmente `pyserial`, embora o driver inclua uma implementação
   nativa com zero dependências externas usando `termios`/`fcntl`/`os` da biblioteca padrão).
2. Instala uma regra `udev` pra seu usuário acessar o dispositivo sem `sudo`, tanto agora quanto
   depois de reboots futuros.
3. Instala o driver e um serviço `systemd --user` que inicia ele automaticamente.

Vai pedir sua senha de `sudo` — necessária pra exatamente três coisas: instalar pacotes de sistema
que faltarem, escrever a regra `udev`, e adicionar seu usuário ao grupo `dialout`. O script nunca
roda como root ele mesmo, e não mexe em nada fora desses três passos.

**Nada do aplicativo original do Windows está incluído ou é necessário.** Só o conhecimento do
protocolo obtido analisando ele (documentado em [docs/PROTOCOL.md](docs/PROTOCOL.md)) foi usado
pra escrever esse cliente independente.

### Desinstalação

```bash
./uninstall.sh
```

Remove o serviço, os arquivos do driver instalados, e a regra `udev`. Deixa `python3`/`pyserial` e
sua participação no grupo `dialout` intactos (são de uso geral, não é papel deste projeto tirar).

## Confiabilidade: sobrevive a reboot e queda de energia?

Sim — isso foi um requisito real durante a construção, não uma reflexão tardia. Três coisas fazem
isso funcionar:

1. **Serviço `systemd --user`, `enabled` + `Restart=always`.** Se o driver travar ou o dispositivo
   USB ficar temporariamente indisponível, o systemd reinicia ele automaticamente a cada 5
   segundos até dar certo.
2. **`loginctl enable-linger`**, aplicado automaticamente pelo `install.sh`. Normalmente um
   serviço `--user` do systemd só roda enquanto você está logado. O linger diz pro `systemd`
   iniciar o gerenciador de serviços do seu usuário no boot independente de você algum dia logar —
   o que importa muito depois de uma queda de energia onde ninguém está por perto pra abrir uma
   sessão.
3. **Uma regra `udev` que não depende de sessão de desktop ativa.** O jeito ingênuo de dar
   permissão de dispositivo (só `TAG+="uaccess"`) só se aplica enquanto existe uma sessão de
   login/seat real ativa. Num boot a frio sem ninguém logado, isso sozinho deixaria o serviço sem
   conseguir abrir o dispositivo. O `install.sh` define a regra com `MODE="0666"` e configura o
   grupo `dialout`, garantindo que o serviço em background acesse o dispositivo mesmo antes do login.
4. **Zero dependências externas / Resiliência a atualizações do SO.** O driver implementa
   comunicação serial POSIX nativa usando a biblioteca padrão do Python (`termios`, `fcntl`, `os`),
   eliminando a dependência obrigatória de `pyserial`. Atualizações de sistema, upgrades de versão
   menor do Python (ex.: 3.14 -> 3.15) e distros imutáveis (Fedora Atomic / Bazzite) não quebram o driver.

Resultado prático: desliga a energia, liga de novo, a máquina inicia, e — assim que o próprio Linux
tiver iniciado e o subsistema de desktop/USB estiver de pé — o display volta a mostrar estatísticas
reais sem ninguém tocar em teclado.

Uma ressalva que é só como permissão de grupo do Linux funciona em qualquer lugar: se essa for sua
*primeira* instalação, a participação no grupo `dialout` só entra em vigor completamente no
**próximo login** (ou reboot). O `install.sh` contorna isso pra sessão *atual* com uma concessão de
ACL única, então o serviço já começa a funcionar logo depois da instalação também — mas se você
ver um erro de permissão na primeira execução, desloga e loga de novo uma vez, e depois disso fica
permanente.

## Como o monitoramento funciona

Uma vez rodando, o driver fica num loop infinito (até ser parado) fazendo isso, uma vez por
segundo:

1. Lê a temperatura da CPU (`/sys/class/hwmon`, tenta `coretemp` da Intel depois
   `k10temp`/`zenpower` da AMD, cai pro sensor genérico `acpitz` se nenhum for encontrado),
   frequência (`/proc/cpuinfo`), utilização (delta de `/proc/stat`), e uso de RAM
   (`/proc/meminfo`) — tudo lido direto do kernel, sem precisar de pacote extra.
2. Lê estatísticas da GPU via `nvidia-smi` se presente, ou os arquivos sysfs do driver `amdgpu`
   caso contrário.
3. Empacota tudo isso no frame de 23 bytes que o display espera (ver
   [docs/PROTOCOL.md](docs/PROTOCOL.md)), ofusca do mesmo jeito que o app original faz, e escreve
   na porta serial do dispositivo.
4. Imprime uma linha de status no log (`journalctl --user -u pichau-display.service -f`) e dorme
   1 segundo.

Se a escrita falhar (ex.: você desconectou o cabo), ele fecha a porta, espera, e tenta reconectar —
não trava nem precisa ser reiniciado manualmente.

## Teste manual / uso avançado

`tools/test_frame.py` manda um valor específico (ou fica mandando em loop) sem mexer no serviço
que já está rodando — útil pra confirmar que o display responde, ou pra depurar um dispositivo que
não é o Aqua 240X mas compartilha o mesmo chip:

```bash
python3 tools/test_frame.py --scan                         # onde está o dispositivo?
python3 tools/test_frame.py --cpu-temp 42 --gpu-temp 55     # manda uma vez
python3 tools/test_frame.py --cpu-temp 42 --gpu-temp 55 --loop   # manda a cada 1s até Ctrl+C
```

O driver principal também roda sozinho se você não quiser o serviço systemd:

```bash
python3 pichau_display_driver.py
```

## Rodando a suíte de testes

```bash
pip install pytest   # ou: sudo apt install python3-pytest / equivalente pra sua distro
python3 -m pytest tests/
```

Os testes cobrem a lógica de montagem/clamp do frame e o leitor de sensores com estado, e não
precisam do display (nem de nenhum hardware específico) pra rodar. Também rodam automaticamente a
cada push via [GitHub Actions](.github/workflows/ci.yml), junto com `shellcheck` nos scripts de
instalação.

## Contribuindo

Ver [CONTRIBUTING.md](CONTRIBUTING.md) (em inglês) — a coisa mais valiosa agora é testar em
hardware/distro fora da linha "confirmado funcionando" da tabela acima e reportar de volta, dando
certo ou não. Mudanças são registradas em [CHANGELOG.md](CHANGELOG.md).

## Resolução de problemas

- **Nada acontece / display continua em "88":** confirme que o dispositivo aparece
  (`lsusb | grep 1a86`) e que `/dev/ttyACM*` existe (`ls /dev/ttyACM*`). Se só aparecer
  `/dev/hidraw*` e nenhum `/dev/ttyACM*`, seu kernel pode não ter o driver USB CDC-ACM carregado —
  confira `dmesg | tail` depois de plugar o cabo.
- **Permissão negada:** veja a seção de confiabilidade acima — desloga/loga uma vez depois da
  primeira instalação.
- **Serviço não está rodando:** `systemctl --user status pichau-display.service` e
  `journalctl --user -u pichau-display.service -f` pros logs.
- **Números da GPU sempre mostram 0:** ou você está numa GPU de fabricante não suportado (só
  NVIDIA e AMD estão implementados) ou `nvidia-smi`/o driver `amdgpu` não está disponível no seu
  ambiente.

## Aviso legal

Este é um projeto independente e não-oficial, sem afiliação com a Pichau, o fabricante OEM do
display, ou o autor do aplicativo original do Windows. Foi construído observando como um
dispositivo legalmente comprado se comunica via USB e fazendo engenharia reversa do software
acompanhante para fins de interoperabilidade, o que é prática padrão na comunidade de hardware
open-source (ver [OpenRGB](https://openrgb.org/), [liquidctl](https://github.com/liquidctl/liquidctl),
e projetos similares). Nenhum código ou binário proprietário está incluído.

Fornecido como está, sem garantia. Mandar dados malformados pra um dispositivo USB é muito
improvável de danificar qualquer coisa (esse protocolo só controla o que um pequeno display
numérico mostra), mas você está usando por sua conta e risco.

## Licença

[MIT](LICENSE)
