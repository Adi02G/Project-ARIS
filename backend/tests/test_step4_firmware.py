"""Phase 1 Step 4 tests verifying firmware secrets and build artifacts are excluded from Git and workspace."""

from pathlib import Path
import subprocess
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class TestStep4FirmwareCredentialHygiene(unittest.TestCase):
    """Verify Step 4 firmware secret exclusion, artifact removal, and source preservation."""

    def test_root_gitignore_has_required_firmware_rules(self):
        gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        lines = {line.strip() for line in gitignore.splitlines() if line.strip() and not line.strip().startswith("#")}
        self.assertIn("**/secrets.h", lines)
        self.assertIn("**/build/", lines)
        self.assertIn("firmware/**/build/", lines)

    def test_git_check_ignore_excludes_firmware_secrets_and_builds(self):
        targets = [
            "firmware/esp32_s3_aris/secrets.h",
            "firmware/esp32_s3_d3_3_diag/secrets.h",
            "firmware/esp32_s3_aris/build/firmware.bin",
            "firmware/esp32_s3_d3_3_diag/build/esp32_s3_d3_3_diag.ino.bin",
        ]
        for target in targets:
            res = subprocess.run(
                ["git", "check-ignore", "-q", target],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, f"Expected Git to ignore {target}")

    def test_no_tracked_secrets_or_build_binaries_in_git(self):
        res = subprocess.run(
            ["git", "ls-files"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        tracked = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        for rel in tracked:
            lower = rel.lower()
            self.assertFalse(lower.endswith("/secrets.h") or lower == "secrets.h", f"Tracked secrets.h: {rel}")
            self.assertNotIn("/build/", f"/{lower}/", f"Tracked build artifact: {rel}")
            if lower.startswith("firmware/"):
                self.assertFalse(lower.endswith((".bin", ".elf", ".map")), f"Tracked firmware binary: {rel}")

    def test_no_compiled_build_binaries_or_real_secrets_left_on_disk(self):
        fw_root = REPO_ROOT / "firmware"
        self.assertEqual(list(fw_root.rglob("build")), [], "Compiled build/ directories should be removed.")
        self.assertEqual(list(fw_root.rglob("secrets.h")), [], "Exposed local secrets.h files should be removed until rotated.")
        self.assertEqual(list(fw_root.rglob("*.bin")), [])
        self.assertEqual(list(fw_root.rglob("*.elf")), [])

        # Preserve example configs and firmware source files
        self.assertTrue((fw_root / "esp32_s3_aris" / "esp32_s3_aris.ino").is_file())
        self.assertTrue((fw_root / "esp32_s3_aris" / "secrets.example.h").is_file())
        self.assertTrue((fw_root / "esp32_s3_d3_3_diag" / "esp32_s3_d3_3_diag.ino").is_file())
        self.assertTrue((fw_root / "esp32_s3_d3_3_diag" / "secrets.example.h").is_file())


if __name__ == "__main__":
    unittest.main()
