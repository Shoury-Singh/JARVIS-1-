"""Tests for developer-only, test-before-diff source patch proposals."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.filesystem import WorkspaceFileTools
from tools.project_editor import ProjectFileTools, developer_mode_enabled
from tools.registry import build_default_registry


class ProjectFileToolsTests(unittest.TestCase):
    def _project(self, root: Path) -> tuple[Path, Path, Path]:
        project = root / "project"
        (project / "core").mkdir(parents=True)
        (project / "tests").mkdir()
        tests = project / "tests" / "test_feature.py"
        tests.write_text(
            "import unittest\n"
            "from core.feature import value\n"
            "class FeatureTests(unittest.TestCase):\n"
            "    def test_value(self):\n"
            "        self.assertEqual(value, 1)\n",
            encoding="utf-8",
        )
        return project, root / "proposals", tests

    def test_tests_pass_before_patch_is_saved_and_live_source_is_unchanged(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project, proposals, _tests = self._project(root)
            source = project / "core" / "feature.py"
            source.write_text("value = 0\n", encoding="utf-8")
            tools = ProjectFileTools(project, proposals)

            result = tools.update_file(
                {"path": "core/feature.py", "content": "value = 1\n"}
            )

            self.assertIn("Automated unit tests passed (1 test)", result)
            self.assertIn("No live source file was changed", result)
            self.assertEqual(source.read_text(encoding="utf-8"), "value = 0\n")
            patch_files = list(proposals.glob("*.patch"))
            self.assertEqual(len(patch_files), 1)
            patch_text = patch_files[0].read_text(encoding="utf-8")
            self.assertIn("--- a/core/feature.py", patch_text)
            self.assertIn("+++ b/core/feature.py", patch_text)
            self.assertIn("+value = 1", patch_text)
            self.assertIn(patch_files[0].as_posix(), result.replace("\\", "/"))
            git = shutil.which("git")
            if git is not None:
                subprocess.run(
                    [git, "init", "--quiet"],
                    cwd=project,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                checked = subprocess.run(
                    [git, "apply", "--check", str(patch_files[0])],
                    cwd=project,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_failed_tests_discard_patch_and_hide_diff(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project, proposals, _tests = self._project(root)
            source = project / "core" / "feature.py"
            source.write_text("value = 0\n", encoding="utf-8")
            tools = ProjectFileTools(project, proposals)

            with self.assertRaisesRegex(ValueError, "Automated unit tests failed"):
                tools.update_file(
                    {"path": "core/feature.py", "content": "value = 2\n"}
                )

            self.assertEqual(source.read_text(encoding="utf-8"), "value = 0\n")
            self.assertFalse(proposals.exists())

    def test_new_file_proposal_is_a_valid_git_patch(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project, proposals, _tests = self._project(root)
            tools = ProjectFileTools(project, proposals)

            result = tools.update_file(
                {"path": "core/feature.py", "content": "value = 1\n"}
            )

            patch_file = next(proposals.glob("*.patch"))
            patch_text = patch_file.read_text(encoding="utf-8")
            self.assertIn("--- /dev/null", patch_text)
            self.assertIn("+++ b/core/feature.py", patch_text)
            self.assertIn("Automated unit tests passed (1 test)", result)
            git = shutil.which("git")
            if git is not None:
                subprocess.run(
                    [git, "init", "--quiet"],
                    cwd=project,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                checked = subprocess.run(
                    [git, "apply", "--check", str(patch_file)],
                    cwd=project,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_rejects_paths_and_oversized_content_before_running_tests(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project, proposals, _tests = self._project(root)
            (project / "security").mkdir()
            tools = ProjectFileTools(project, proposals)

            with patch.object(tools, "_run_tests") as run_tests:
                with self.assertRaisesRegex(ValueError, "limited"):
                    tools.update_file(
                        {"path": "security/permissions.py", "content": "unsafe = True\n"}
                    )
                with self.assertRaisesRegex(ValueError, "cannot be self-edited"):
                    tools.update_file(
                        {"path": "core/brain.py", "content": "unsafe = True\n"}
                    )
                with self.assertRaisesRegex(ValueError, "64,000"):
                    tools.update_file({"path": "README.md", "content": "x" * 64_001})
                run_tests.assert_not_called()

    def test_invalid_python_is_rejected_without_changing_live_source(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            project, proposals, _tests = self._project(root)
            source = project / "core" / "feature.py"
            source.write_text("value = 0\n", encoding="utf-8")
            tools = ProjectFileTools(project, proposals)
            with patch.object(tools, "_run_tests") as run_tests:
                with self.assertRaisesRegex(ValueError, "syntactically valid"):
                    tools.update_file(
                        {"path": "core/feature.py", "content": "def broken(:\n"}
                    )
                run_tests.assert_not_called()
            self.assertEqual(source.read_text(encoding="utf-8"), "value = 0\n")

    def test_proposal_directory_must_be_outside_live_project(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with self.assertRaisesRegex(ValueError, "outside the live project"):
                ProjectFileTools(root, root / "proposals")

    def test_project_edit_tool_is_disabled_unless_developer_mode_is_enabled(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            file_tools = WorkspaceFileTools(root / "workspace")
            project_tools = ProjectFileTools(root, root.parent / "proposals")

            disabled = build_default_registry(file_tools, project_tools)
            enabled = build_default_registry(
                file_tools,
                project_tools,
                developer_mode=True,
            )

        self.assertNotIn("update_project_file", disabled.all())
        self.assertIn("update_project_file", enabled.all())

    def test_developer_mode_requires_exact_opt_in_value(self) -> None:
        with patch.dict(os.environ, {"JARVIS_DEVELOPER_MODE": "true"}):
            self.assertFalse(developer_mode_enabled())
        with patch.dict(os.environ, {"JARVIS_DEVELOPER_MODE": "1"}):
            self.assertTrue(developer_mode_enabled())


if __name__ == "__main__":
    unittest.main()
