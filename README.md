# Capi Voz

Protótipo local para gerar WAVs com duas abordagens experimentais: perturbação otimizada para Whisper Base e inversão de fase estéreo. Nenhuma delas garante que um reconhecedor deixe de transcrever o conteúdo.

## Iniciar no Windows

1. Confirme que o Python 3.11 e o FFmpeg estão instalados. O comando `ffmpeg -version` deve funcionar no PowerShell.
2. Dê duplo clique em `Abrir Capi Voz.bat` para a primeira execução. O iniciador cria ou atualiza o atalho **Capi Voz** no Desktop da conta atual.
3. O iniciador prepara as dependências, encontra uma porta local disponível e abre o navegador. Na primeira execução, o Whisper Base pode ser baixado e a primeira otimização pode demorar alguns minutos.
4. Depois, abra o aplicativo pelo atalho do Desktop. Mantenha aberta a janela do iniciador durante o uso; para encerrar, pressione Enter nela.

O iniciador usa `work/python311/python.exe` se estiver disponível no ambiente de desenvolvimento. Em uma instalação limpa, cria `.venv` com Python 3.11. O cache de modelos e pacotes fica fora do controle de versão. O áudio é processado pelo aplicativo localmente e não é enviado a serviços externos. Na primeira execução, o iniciador pode baixar os componentes Python e o modelo Whisper. Por padrão, o servidor escuta somente em `127.0.0.1`, portanto outros computadores e celulares não acessam esta instância. Mantenha a pasta do projeto no mesmo local após criar o atalho; se movê-la, abra o iniciador uma vez para atualizar o atalho.

## Usar o aplicativo

1. Envie um arquivo de áudio ou vídeo. O limite é 100 MB e 3 minutos.
2. Escolha o método no painel à direita:
   - **PGD direcionado ao Whisper Base:** executa uma otimização experimental contra esse reconhecedor.
   - **Fase estéreo oposta:** cria canais esquerdo e direito em oposição de fase; o downmix para mono cancela o sinal. Selecionar um canal ainda permite reconhecer a fala.
3. Se usar PGD, escolha o idioma quando souber qual é. Isso pode ajudar a transcrição inicial.
4. Baixe o WAV gerado. A transcrição exibida é apenas uma referência do Whisper antes da alteração, não um teste de eficácia.

Entradas aceitas pelo servidor: WAV, MP3, M4A, AAC, FLAC, OGG, OPUS, WEBM, MP4, MOV, MKV e AVI. O resultado é WAV PCM de 24 bits. Os arquivos temporários dos jobs são removidos ao descartar o resultado, no encerramento normal do aplicativo ou após 24 horas.

## Executar os testes locais

Com as dependências do projeto instaladas, abra o PowerShell nesta pasta e rode:

```powershell
& ..\..\work\python311\python.exe -m unittest discover -s tests -v
```

Em um clone que criou o ambiente virtual, use `& .\.venv\Scripts\python.exe -m unittest discover -s tests -v`.

Os testes usam áudio sintético e um vídeo MP4 sintético. Exercitam os handlers de upload e download, o efeito de fase, extração de áudio de vídeo, exclusão de jobs e rejeição de tipo, método, tamanho ou duração inválidos. A suíte não abre uma porta de rede nem carrega o modelo Whisper; ela não envia arquivos a serviços externos e não gera cobrança. FFmpeg precisa estar no PATH para os testes de integração de mídia.

## Publicar no Git

O `.gitignore` exclui ambientes Python, caches, chaves, mídia e a pasta `results/`. Antes de publicar, confira o que será enviado:

```powershell
git status --short
```

Não adicione os vídeos/áudios de teste, transcrições de clientes, chaves de API, modelos baixados, `.venv` ou relatórios com conteúdo privado. O `requirements.txt` instala as dependências necessárias ao aplicativo. Os testes usam áudio sintético e as dependências já instaladas pelo projeto.

Para criar o repositório local:

```powershell
git init
git add .
git status --short
git commit -m "Initial Capi Voz release"
```

Revise a saída de `git status` antes do primeiro envio remoto. Escolha repositório privado ou público de acordo com o conteúdo que pretende compartilhar e defina uma licença antes de permitir reutilização por terceiros.

## Limites e segurança

- O efeito de fase deste protótipo é um padrão observável nos arquivos comparados; não há informação pública suficiente para afirmar que ele reproduz o algoritmo interno do VoxShield.
- Os dois exemplos testados perdem voz no downmix para mono, mas preservam fala em cada canal. O efeito não bloqueia reconhecedores que escolhem um canal.
- O PGD foi otimizado para Whisper Base; transferência para outros modelos, compressão ou denoising não está garantida.
- Use somente vozes que você tem autorização para processar.
