"""
Pruebas Unitarias de la Primera Generación de Herramientas Reales de Agentes.
Fase II — Prioridad 3.
"""

import sys
import unittest
import tempfile
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.agents.tools import (
    ReadFileTool,
    WriteFileTool,
    SearchFilesTool,
    ExecutePythonTool,
    ShellCommandTool,
    JsonTool,
    MarkdownTool,
)


class TestRealAgentTools(unittest.TestCase):

    def test_01_file_tools_workflow(self):
        """Verifica el flujo de WriteFileTool, ReadFileTool y SearchFilesTool confinados al workspace."""
        with tempfile.TemporaryDirectory() as tmpdir:
            write_tool = WriteFileTool(workspace_root=tmpdir)
            read_tool = ReadFileTool(workspace_root=tmpdir)
            search_tool = SearchFilesTool(workspace_root=tmpdir)

            self.assertTrue(write_tool.requires_confirmation)
            self.assertFalse(read_tool.requires_confirmation)

            ws_dir = Path(tmpdir) / "ws_test"
            ws_dir.mkdir(parents=True, exist_ok=True)
            test_file = ws_dir / "test_doc.txt"

            # 1. Escribir
            w_res = write_tool.execute("ws_test", {"file_path": str(test_file), "content": "Contenido de prueba JARVIS AI."})
            self.assertTrue(w_res.success)

            # 2. Leer
            r_res = read_tool.execute("ws_test", {"file_path": str(test_file)})
            self.assertTrue(r_res.success)
            self.assertIn("Contenido de prueba JARVIS AI.", r_res.output_text)

            # 3. Buscar
            s_res = search_tool.execute("ws_test", {"directory": str(ws_dir), "pattern": "*.txt"})
            self.assertTrue(s_res.success)
            self.assertEqual(len(s_res.data["matches"]), 1)

    def test_02_execute_python_tool(self):
        """Verifica la ejecución de código Python en subproceso y confirmación ADR-002 obligatoria (TASK-B3)."""
        py_tool = ExecutePythonTool()
        self.assertTrue(py_tool.requires_confirmation)

        code = "print(21 + 21)"
        res = py_tool.execute("ws_test", {"code": code})
        self.assertTrue(res.success)
        self.assertIn("42", res.output_text)

    def test_03_shell_command_tool(self):
        """Verifica la ejecución de comandos shell y su requerimiento de confirmación ADR-002."""
        shell_tool = ShellCommandTool()
        self.assertTrue(shell_tool.requires_confirmation)

        res = shell_tool.execute("ws_test", {"command": "echo Hola JARVIS"})
        self.assertTrue(res.success)
        self.assertIn("Hola JARVIS", res.output_text)

    def test_04_data_tools(self):
        """Verifica JsonTool y MarkdownTool."""
        json_tool = JsonTool()
        md_tool = MarkdownTool()

        # JSON
        json_str = '{"name": "JARVIS", "version": 2.0}'
        j_res = json_tool.execute("ws_test", {"json_string": json_str, "action": "format"})
        self.assertTrue(j_res.success)
        self.assertEqual(j_res.data["parsed"]["name"], "JARVIS")

        # Markdown
        md_content = "# Titulo Principal\n\n## Subseccion 1\nTexto."
        m_res = md_tool.execute("ws_test", {"content": md_content})
        self.assertTrue(m_res.success)
        self.assertEqual(len(m_res.data["headers"]), 2)


if __name__ == "__main__":
    unittest.main()
