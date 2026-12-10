# Сторонний MCP при разработке

MCP означает Model Context Protocol. Клиент с его помощью находит и вызывает инструменты внешнего сервера. Для MusicMAI это способ получить официальный материал для QA IndexedDB. Сервис рекомендаций продолжает работать при отключённом MCP.

## Воспроизведённый вызов

8 декабря 2026 года выполнены `initialize`, `notifications/initialized`, `tools/list` и `tools/call` по Streamable HTTP к Microsoft Learn MCP. Инструмент `microsoft_docs_search` получил запрос `Microsoft Edge DevTools IndexedDB Application tool view and refresh object store`. Первый результат — «View and change IndexedDB data». Для сценария QA это означает, что после добавления WAV нужно обновить отображение object store `audio` в панели Application, чтобы увидеть актуальный список записей.

[Документация IndexedDB из ответа инструмента](https://learn.microsoft.com/microsoft-edge/devtools/storage/indexeddb#refresh-indexeddb-data)  
[Фактический вывод команды](mcp-transcript.txt)  
[Снимок вывода, открытого в Chromium](mcp-screenshot.png)

## Повтор через терминал

```bash
python3 scripts/check_mcp.py
# полный ответ сервера
python3 scripts/check_mcp.py --json
```

Команда требует сети. На скриншоте для сдачи должны читаться имя инструмента, запрос и URL из ответа. Токены для этого сервера не нужны.

## Повтор через VS Code

1. Откройте весь каталог проекта. В [.vscode/mcp.json](../.vscode/mcp.json) уже указан сервер `microsoft-learn`.
2. В палитре команд выберите **MCP: List Servers**, затем сервер **microsoft-learn** и **Start Server**. При необходимости подтвердите доверие к этому серверу. В чате Copilot включите инструмент `microsoft_docs_search` в настройках инструментов сессии.
3. Отправьте: «Вызови microsoft_docs_search на сервере microsoft-learn с запросом Microsoft Edge DevTools IndexedDB Application tool view and refresh object store. Покажи заголовок и ссылку первого результата».
4. Разверните карточку вызова и ответа. Если преподаватель просит скриншот именно IDE, сделайте снимок этой карточки и замените `docs/mcp-screenshot.png`. Уже приложенный снимок показывает результат вызова из терминального клиента.

[Официальная инструкция VS Code](https://code.visualstudio.com/docs/agent-customization/mcp-servers)  
[Схема mcp.json для Streamable HTTP](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)
