import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CliTests(unittest.TestCase):
    def run_cli(self, data: bytes, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "dpdp_shield", *args], input=data, capture_output=True)

    def test_stdio_and_json(self) -> None:
        result = self.run_cli("मेरा PAN AAAAA0000A".encode(), "--json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(json.loads(result.stdout)["text"], "मेरा PAN [PAN]")
        self.assertEqual(json.loads(result.stdout)["counts"], {"PAN": 1})

    def test_file_mode_preserves_output_line_endings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.txt"
            path.write_bytes(b"Aadhaar XXXX XXXX 1234\r\nDone.\r\n")
            result = self.run_cli(b"", str(path))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"Aadhaar [AADHAAR]\r\nDone.\r\n")

    def test_bad_input_has_no_stdout_or_value_echo(self) -> None:
        for data, code in ((b"ABC\xff", b"INVALID_TEXT"), (b"a" * 65537, b"INPUT_TOO_LARGE")):
            with self.subTest(code=code):
                result = self.run_cli(data, "--json")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                self.assertEqual(result.stderr.strip(), code)
