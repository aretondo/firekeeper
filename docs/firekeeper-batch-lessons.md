# Firekeeper Batch Lessons

Licoes aprendidas durante a implementacao e estabilizacao de `downloader.py` + `batch_manager.py`.

## Principais pontos

- Evitar `frontmatter.dumps` para manifests de batch quando precisar formato estavel; em alguns cenarios ele serializa sob chave `metadata:` e quebra loaders esperados.
- Manter compatibilidade de leitura com manifests legados (`items` no body) e com paths Windows (`\\`) que podem quebrar parse YAML padrao.
- Em `downloader --resume`, se o MP3 ja existir no destino, marcar item como `done` sem redownload para retomada resiliente.
- O manifest deixou de ser apenas um tracker de download: cada item agora pode ter `tasks` por etapa (`download`, `transcribe`, `chunk`, `embed`).
- `transcriber.py` ja integra com o batch: marca `transcribe` como `processing`, `done` ou `skipped` quando encontra o item correspondente pelo `downloaded_file`.
- Recuperacao parcial tambem precisa refletir no batch: quando `_raw` e reconstruido a partir do `_timestamp`, a task `transcribe` continua consistente sem nova execucao do Whisper.

## Impacto pratico

- Menos risco de batch inconsistente (arquivo baixado com status pendente).
- Retomada mais robusta para uso futuro com cron.
- Melhor compatibilidade entre batches antigos e novos.
- Base pronta para que as proximas tools atualizem o mesmo item do batch sem inventar trackers paralelos.

---

## Bug: batch_id mismatch em playlist expansion (2026-05-01)

### Sintoma
Ao processar uma playlist do SoundCloud, o `formatter` falha com:
```
Pasta do batch 20260501_173815 não encontrada. Buscando alternativa para o slug 'item_0'...
Item 0 ('item_0') não encontrado no batch 20260501_173815 ou arredores.
```

### Causa raiz
O pipeline de playlist cria dois batches distintos:
1. **Batch da playlist** (`20260501_173815`): criado pelo downloader no passo 0, contém apenas o manifest com as URLs dos 9 itens. Itens têm slugs genéricos como `item_0`, `item_1`, etc.
2. **Batch individual** (`20260501_173838`): criado pelo downloader ao baixar o item 0 individualmente. O MP3 e o `.txt` de transcrição ficam NESSA pasta.

O executor expande o plano para 81 steps (9 itens × 9 steps), injetando `batch_id: '20260501_173815'` literalmente em todos os steps. Quando o formatter roda com esse `batch_id`, busca o `_raw.txt` em `data/raw/romano/20260501_173815/` — pasta que não existe (nenhum arquivo de áudio foi baixado lá).

O fallback de busca usa o slug `item_0` (genérico do batch da playlist) para glob `item_0*_raw.txt`, mas o arquivo real é `01052026_cap_vi_o_cristo..._small_raw.txt` — não casa.

### Correção aplicada
1. **`tools/pipeline_library.py`**: A step do `formatter` agora inclui `"raw_file": "{raw_file}"` nos `cli_args`. Esse template é resolvido no runtime pelo executor a partir do output do `transcriber` (`context["raw_file"]`).

2. **`tools/executor.py`**: Adicionado `"raw_file"` ao `_TOOL_VALID_ARGS["formatter"]` para que o argumento não seja filtrado pelo sanitizador.

3. **`tools/formatter.py`**: Adicionado argumento `--raw-file` e lógica de bypass em `read_batch_item`: quando o path é fornecido e o arquivo existe, usa-o diretamente sem precisar encontrar o arquivo via batch lookup. Os metadados (title, url, slug) ainda vêm do batch manifest quando disponíveis.

### Fluxo corrigido
```
transcriber → emite raw_file="data/raw/romano/20260501_173838/01052026...raw.txt"
            → _enrich_meta_context seta context["raw_file"] = esse path

formatter step tem cli_args["raw_file"] = "{raw_file}"  (template)
           → _substitute_template_vars resolve para o path real
           → formatter recebe --raw-file <path_real>
           → read_batch_item detecta raw_file_override → usa diretamente ✓
```

### Lição
Quando o executor expande um plano de playlist e injeta `batch_id` literal nos steps, qualquer tool que precise encontrar arquivos pelo `batch_id` pode quebrar se os arquivos residem em um batch diferente do que o manifest da playlist. A solução é sempre passar o path resolvido diretamente via template `{raw_file}` em vez de depender da descoberta pelo `batch_id`.

