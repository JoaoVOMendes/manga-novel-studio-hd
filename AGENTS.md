# Regras Operacionais do Agente (AGENTS.md)

## 1. Estrutura do Projeto (IdeaForge v2)
- `.ideaforge/project.json`: Metadados autodescritivos do projeto.
- `BRIEFING_ANTIGRAVITY.md` e `briefings/`: Especificação de escopo, marcos e critérios de aceite.
- `NEXT.md`: Fonte da verdade para a tela "Hoje" e card do IdeaForge. Deve conter sempre **uma única próxima ação clara**.
- `DECISIONS.md`: Histórico enxuto de decisões de arquitetura e stack.
- `research/` e `assets/`: Estudos de referência e mídia estática.
- `code_workspace/`: Repositório Git principal onde reside o código-fonte executável.

## 2. Diretrizes de Engenharia e Stack
- **Local-First e Custo Zero**: Priorize execução local (SQLite, arquivos locais, Ollama em `http://127.0.0.1:11434`) sem depender de APIs pagas externas, salvo se explicitamente autorizado no briefing.
- **Reuso Obrigatório (`shared/`)**: Antes de implementar reconhecimento de fala (STT), síntese de voz (TTS), OCR ou clientes de LLM local, verifique `e:/IdeaForge/shared/`.
- **Segurança**: Servidor local deve escutar apenas em `127.0.0.1`. Nunca grave segredos fora do `.env` e nunca versione `.env` ou chaves OAuth. Use `execFile`/`spawn` com array de argumentos (jamais interpolação de shell).

## 3. Protocolo Obrigatório de Fechamento de Sessão
Antes de finalizar qualquer resposta em que código foi criado ou modificado:
1. Rode os testes ou verificação de sintaxe do módulo alterado.
2. Atualize `NEXT.md` na raiz do projeto com a próxima ação imediata.
3. Registre em `DECISIONS.md` qualquer decisão técnica relevante tomada na sessão.
