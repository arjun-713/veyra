import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from runtime import computer


class ComputerTests(unittest.TestCase):
    def setUp(self):
        computer.describe.cache_clear()
        self.addCleanup(computer.describe.cache_clear)

    def test_the_profile_follows_memory_and_graphics(self):
        self.assertEqual(computer.suggest(16.0, 10, True), "quality")
        self.assertEqual(computer.suggest(15.4, 8, True), "quality")
        self.assertEqual(computer.suggest(8.0, 8, True), "balanced")
        self.assertEqual(computer.suggest(32.0, 16, False), "balanced")
        self.assertEqual(computer.suggest(4.0, 8, True), "performance")
        self.assertEqual(computer.suggest(16.0, 2, False), "performance")
        self.assertEqual(computer.suggest(None, None, True), "balanced")

    def describe(self, platform, machine, nvidia, cuda):
        computer.describe.cache_clear()
        with (
            mock.patch.object(computer.sys, "platform", platform),
            mock.patch.object(computer.platform, "machine", return_value=machine),
            mock.patch.object(computer, "nvidia_name", return_value=nvidia),
            mock.patch.object(computer, "torch_has_cuda", return_value=cuda),
            mock.patch.object(computer, "memory_gb", return_value=32.0),
            mock.patch.object(computer, "_ask", return_value="Apple M5"),
        ):
            return computer.describe()

    def test_says_where_the_network_runs(self):
        mac = self.describe("darwin", "arm64", None, False)
        self.assertEqual((mac["network"], mac["gpu"]), ("mps", "the Apple M5 GPU"))
        linux = self.describe("linux", "x86_64", "NVIDIA RTX 4070", True)
        self.assertEqual((linux["network"], linux["profile"]), ("cuda", "quality"))
        plain = self.describe("linux", "x86_64", None, False)
        self.assertEqual((plain["network"], plain["profile"]), ("cpu", "balanced"))

    def test_an_nvidia_gpu_pytorch_cannot_use_is_named(self):
        found = self.describe("win32", "AMD64", "NVIDIA RTX 4070", False)
        self.assertEqual(found["network"], "cpu")
        self.assertEqual(found["gpu_unused"], "NVIDIA RTX 4070")
        self.assertIsNone(found["gpu"])

    def test_cuda_support_is_read_from_the_installed_files(self):
        with tempfile.TemporaryDirectory() as folder:
            spec = SimpleNamespace(submodule_search_locations=[folder])
            with mock.patch.object(computer, "find_spec", return_value=spec):
                self.assertFalse(computer.torch_has_cuda())
                library = Path(folder) / "lib" / "torch_cuda.dll"
                library.parent.mkdir()
                library.touch()
                self.assertTrue(computer.torch_has_cuda())
        with mock.patch.object(computer, "find_spec", return_value=None):
            self.assertFalse(computer.torch_has_cuda())

    def test_this_computer_can_be_described(self):
        found = computer.describe()
        self.assertIn(found["profile"], ("quality", "balanced", "performance"))
        self.assertGreater(found["memory_gb"], 0.5)
