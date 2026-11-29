import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import transcription


class TranscriptionResolverTests(unittest.TestCase):
    def test_repository_discovery_is_independent_of_cwd(self):
        with mock.patch.object(transcription, "DEFAULT_BIN", Path(transcription.ROOT) / "tools/whisper.cpp-b5454/Release/whisper-cli.exe"), mock.patch.object(transcription, "DEFAULT_MODEL", Path(transcription.ROOT) / "models/ggml-base.bin"):
            if not transcription.DEFAULT_BIN.is_file() or not transcription.DEFAULT_MODEL.is_file():
                with self.assertRaises(transcription.TranscriptionUnavailable):
                    transcription.resolve_executable(env={})
                with self.assertRaises(transcription.TranscriptionUnavailable):
                    transcription.resolve_model(env={})
                return
            executable, source = transcription.resolve_executable(env={})
            model, model_source = transcription.resolve_model(env={})
        self.assertEqual(source, "repository"); self.assertEqual(model_source, "repository")
        self.assertTrue(executable.is_file()); self.assertTrue(model.is_file())

    def test_invalid_explicit_configuration_is_not_silently_overridden(self):
        with self.assertRaises(transcription.TranscriptionUnavailable): transcription.resolve_executable(env={"WHISPER_CPP_BIN": "C:/does-not-exist/whisper.exe"})
        with self.assertRaises(transcription.TranscriptionUnavailable): transcription.resolve_model(env={"WHISPER_CPP_MODEL": "C:/does-not-exist/model.bin"})

    def test_part_model_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            part = Path(directory) / "model.bin.part"; part.write_bytes(b"incomplete")
            with self.assertRaises(transcription.TranscriptionUnavailable): transcription.resolve_model(str(part), env={})

    def test_readiness_reports_independent_runtime_state(self):
        status = transcription.readiness()
        self.assertTrue(status["ffmpeg"]); self.assertTrue(status["ffprobe"])
        if status["whisper_executable"] and status["model"]:
            self.assertTrue(status["runtime_validated"])
            self.assertIn(status["configuration"]["executable_source"], {"repository", "explicit", "PATH"})
        else:
            self.assertFalse(status["runtime_validated"])
            self.assertTrue(status["reason"])

    def test_transcript_validation_rejects_invalid_json_shape(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"; path.write_text(json.dumps({"not": "whisper"}), encoding="utf-8")
            with self.assertRaises(Exception):
                from core.semantic_highlights import load_transcript
                load_transcript(path)


if __name__ == "__main__": unittest.main()
