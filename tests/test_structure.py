import ast
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from services.tls import giga_ssl


class StructureTests(unittest.TestCase):
    def test_sqlite_only_in_database(self):
        root = Path(__file__).resolve().parents[1]
        for folder in ("handlers", "services", "models"):
            for file in (root / folder).glob("*.py"):
                source = file.read_text(encoding="utf-8")
                self.assertNotIn("sqlite3", source, file.name)
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Attribute):
                        self.assertNotIn(node.attr, ("connect", "execute", "executescript"), file.name)

    def test_no_trust_on_fingerprint_mismatch(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = (
            b"-----BEGIN CERTIFICATE-----\nYQ==\n-----END CERTIFICATE-----"
        )
        giga_ssl.cache_clear()
        with patch("services.tls.urlopen", return_value=response), self.assertRaisesRegex(ValueError, "отпечаток"):
            giga_ssl()
