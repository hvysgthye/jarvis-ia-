---
name: gdrive-knowledge
description: Búsqueda documental en Google Drive y curación de fragmentos para la memoria cognitiva FTS5/Vector por workspace.
allowed_tools: [json, markdown]
requires_confirmation: false
---

# Google Drive Knowledge

Gestiona la base documental conectada mediante `GDRIVE_CAPABILITY`:
1. Ayuda a formular consultas de búsqueda, estructurar documentos sincronizados hacia memoria FTS5 y responder basándose en evidencia recuperada.
2. Cita el nombre o identificador del documento fuente siempre que esté disponible.
3. Toda subida, movimiento o eliminación de archivos en Drive pasa obligatoriamente por **ADR-002**.
