# Patchwork TIFF

Aplicação web local para preparar artes de patchwork/estampa para impressão em tecido.
Você envia várias imagens, informa o tamanho de cada uma em **centímetros**, e o sistema gera:

- um **TIFF por peça**, no tamanho exato em cm (DPI gravado no arquivo);
- uma **montagem.tif** com todas as peças **encaixadas automaticamente pelo contorno** (nesting), para gastar o mínimo de tecido;
- uma prévia em PNG e um relatório com o DPI real de cada peça.

## Como abrir

| Sistema | Arquivo |
|---|---|
| macOS | clique duas vezes em `iniciar.command` (na 1ª vez: botão direito › Abrir) |
| Windows | clique duas vezes em `iniciar.bat` |

### Mac: "iniciar.command não foi aberto"

Arquivos baixados da internet ficam em quarentena no macOS (Gatekeeper). Libere **uma única vez**:

- **macOS 15 ou mais novo:** dê dois cliques (aparece o aviso, clique em *Concluído*), abra
  *Ajustes do Sistema › Privacidade e Segurança*, role até o fim e clique em **Abrir Mesmo Assim**.
- **macOS 14 ou anterior:** botão direito no arquivo › **Abrir** › **Abrir**.
- **Pelo Terminal** (libera a pasta toda):
  ```bash
  xattr -dr com.apple.quarantine /caminho/para/patchwork-tiff
  ```

Quem baixa com `git clone` não passa por isso.

Requer Python 3.9+ (funciona com o comando `python`, `python3` ou `py`).
O lançador cria o ambiente, instala as bibliotecas e abre o navegador em `http://127.0.0.1:8765`.

## Recursos

- Upload de várias imagens (arrastar e soltar), com miniatura e campos de largura/altura em cm
- Opção "Manter proporção" (liga/desliga por imagem), encaixe (ajustar / preencher / esticar), rotação, remoção de fundo branco
- Selo de qualidade com os DPI reais no tamanho pedido
- Encaixe automático: peças pequenas entram nos vãos das grandes, com giro opcional de 90°/180° na folha;
  sem largura definida, o sistema escolhe a largura de folha mais econômica
- Prévia da montagem ao vivo (mesmo algoritmo da saída final) com % de aproveitamento da folha
- Editor da folha: clique e arraste as peças para posicioná-las à mão, gire 90° a peça selecionada;
  sobreposições ficam marcadas em vermelho; ao mudar medidas a folha é reotimizada automaticamente
- 150 / 300 / 600 DPI; espaço entre peças garantido; largura máxima da folha (ex.: rolo DTF)

## Qualidade

Reamostragem Lanczos com alfa pré-multiplicado, rotação feita já no tamanho final, cores convertidas
para sRGB com perfil ICC embutido. Arquivos sem perda e leves: TIFF Deflate + preditor (padrão, ~40-50% menor
que TIFF LZW comum), TIFF LZW + preditor (compatibilidade máxima) ou PNG — todos idênticos pixel a pixel.

## Estrutura

```
iniciar.bat / iniciar.command   lançadores
sistema/
  app.py               servidor web (Flask)
  processamento.py     dimensionamento, remoção de fundo e montagem
  templates/index.html interface
  requirements.txt
```
