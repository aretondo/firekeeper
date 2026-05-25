# Checklist: Task 5 (Indexação Centralizada)

- [x] Wipe de dados (ChromaDB, plans, markdown, personas).
- [x] Refatorar `tools/ingestor.py` para usar `firekeeper_knowledge` e injetar `persona` metadata.
- [x] Refatorar `tools/searcher.py` para buscar na `firekeeper_knowledge` via filtro `where`.
- [x] Refatorar `tools/persona_manager.py` (criação e deleção via metadata).
- [x] Refatorar `tools/persona_memory_sync.py` (sync de chunks na collection central).
- [x] Refatorar `tools/lobotomizer.py` (buscar e deletar documentos pelo doc_id e persona).
- [x] Refatorar utilitários e `app.py` (`qa.py`, `reasoner.py`, delete_doc_from_memory).
- [x] Smoke test da aplicação com a nova lógica.
