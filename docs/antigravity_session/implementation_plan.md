# Implementação da Centralização de Indexação (Task 5)

## Objetivo
Atualmente, o Firekeeper cria uma collection separada no ChromaDB para cada Persona. Isso fragmenta o banco de dados e dificulta operações futuras de conhecimento compartilhado ou buscas cross-persona.
A Task 5 consiste em migrar a arquitetura para uma collection única chamada `firekeeper_knowledge` e usar o campo `metadata["persona"]` para segmentar os dados.

## Proposed Changes

### `tools/ingestor.py`
- Alterar `get_collection` para sempre usar `name="firekeeper_knowledge"`.
- Modificar os metadados inseridos (`metas.append(...)`) para garantir que o campo `"persona": collection_name` esteja sempre presente, além dos metadados já existentes.

### `tools/searcher.py`
- Alterar `get_collection` para buscar apenas `firekeeper_knowledge`.
- Modificar `collection.query(...)` e `collection.get(...)` para incluir o argumento `where={"persona": persona}`.
- O CLI continuará recebendo `--collection <persona_slug>`, mas internamente trataremos isso como um filtro de metadados, não como o nome da coleção física.

### `tools/persona_manager.py`
- **Criação**: Continua criando o registro no JSON/MD, mas a criação inicial da collection física apenas garante que `firekeeper_knowledge` exista.
- **Deleção**: Não usaremos mais `client.delete_collection`. Ao invés disso, faremos `col.get(where={"persona": name})` e depois `col.delete(ids=...)` para apagar apenas as memórias associadas à persona que está sendo deletada.
- **Lista**: Para listar o número de chunks por persona, faremos um agrupamento ou usaremos `col.get(where={"persona": p}, include=[])` e contaremos os itens.

### `tools/persona_memory_sync.py`
- Alterar a obtenção da collection para `firekeeper_knowledge`.
- Quando atualizar um documento, injetar `{"persona": persona}` nos novos metadados.

### `tools/lobotomizer.py`
- Buscar a collection `firekeeper_knowledge`.
- Modificar os filtros para sempre incluir `where={"persona": persona}` no `get` e `delete`.

### `app.py`
- Alterar o método `delete_doc_from_memory` para obter `firekeeper_knowledge` em vez do slug da persona direto.

## Verification Plan
1. Após a refatoração, vamos criar uma Persona nova ("teste_centralizado").
2. Ensinar uma URL para essa persona.
3. Verificar se no log o `ingestor` reporta sucesso.
4. Fazer uma busca via "O que X sabe sobre Y" e garantir que apenas o conhecimento daquela persona retorne.
5. Deletar a persona via CLI ou painel para validar se apaga corretamente do `firekeeper_knowledge`.

## Open Questions

> [!WARNING]
> **Migração de Dados Antigos:** 
> Com esta mudança, as personas antigas e suas collections (como a `proadi-susi` se ela tiver uma collection isolada) não serão migradas automaticamente neste script. O banco de dados iniciará o armazenamento centralizado a partir de agora. Se você quiser um script de migração, me avise; caso contrário, os treinamentos podem precisar ser refeitos, ou você perderá acesso ao histórico antigo de chunks.
> Posso criar um pequeno bloco de migração automática no `app.py` ao iniciar, ou podemos seguir apenas para as indexações futuras. O que acha?
