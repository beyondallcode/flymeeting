from __future__ import annotations

import json
import tempfile
import unittest
import wave
from pathlib import Path

from tools.make_test_audio import SAMPLE_RATE, generate


class SyntheticAudioTests(unittest.TestCase):
    def test_generator_writes_only_declared_deterministic_pcm_fixtures(self) -> None:
        with tempfile.TemporaryDirectory() as temp_name:
            output = Path(temp_name)
            first = generate(output)
            first_bytes = {path.name: path.read_bytes() for path in output.iterdir()}
            second = generate(output)
            second_bytes = {path.name: path.read_bytes() for path in output.iterdir()}

            self.assertEqual(first, second)
            self.assertEqual(first_bytes, second_bytes)
            self.assertEqual(set(first["files"]), set(first_bytes) - {"manifest.json"})
            self.assertEqual(json.loads(first_bytes["manifest.json"]), first)
            for name in first["files"]:
                with wave.open(str(output / name), "rb") as handle:
                    self.assertEqual(handle.getnchannels(), 1)
                    self.assertEqual(handle.getsampwidth(), 2)
                    self.assertEqual(handle.getframerate(), SAMPLE_RATE)
                    self.assertEqual(handle.getnframes(), SAMPLE_RATE * 3)


if __name__ == "__main__":
    unittest.main()
