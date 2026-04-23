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
