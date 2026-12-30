"""Use only temporary projects and an isolated in-memory credential backend."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ex_skill.errors import ExSkillError
from ex_skill.storage import Store
from ex_skill import web_settings as settings
from ex_skill.web_settings import _vault as resolve_native


KEY = "fake-settings-key"
REMOTE = {"provider": "custom", "model": "demo", "base_url": "https://test.example/v1/"}


class FakeVault:
    def __init__(self):
        self.items = {}

    def get_password(self, service, account):
        return self.items.get((service, account))

    def set_password(self, service, account, value):
        self.items[service, account] = value

    def delete_password(self, service, account):
        del self.items[service, account]


class WebSettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root / "项目 A" / "exes")
        self.folder = self.store.base_dir / ".ex-skill-settings"
        self.path = self.folder / "model.json"
        self.vault = FakeVault()
        backend = patch.object(settings, "_vault", return_value=self.vault)
        self.native = backend.start()
        self.addCleanup(backend.stop)

    def save(self, remember=True, key=KEY):
        return settings.save_settings(self.store, dict(REMOTE, api_key=key), remember)

    def test_first_read_and_empty_forget_have_no_side_effects(self):
        info = settings.get_settings(self.store)
        self.assertIsNone(info["config"])
        self.assertEqual(info["presets"]["ollama"]["base_url"], "http://127.0.0.1:11434/v1")
        self.assertEqual(set(info["presets"]),
                         {"deepseek", "qwen", "custom", "ollama", "openai", "glm", "gemini", "mistral"})
        self.assertEqual(settings.forget_settings(self.store), info)
        self.assertFalse(self.store.base_dir.exists())
        self.native.assert_not_called()

    def test_remembered_keys_cannot_follow_model_or_provider_changes(self):
        for name in ("openai", "glm", "gemini", "mistral"):
            config = {"provider": name, "api_key": KEY}
            saved = settings.save_settings(self.store, config, True)["config"]
            self.assertEqual(settings.get_provider(self.store, saved)._key, KEY)
            self.native.reset_mock()
            for changed in [dict(saved, model="different"), {"provider": "deepseek", "remembered": True}]:
                with self.assertRaises(ExSkillError):
                    settings.get_provider(self.store, changed)
            self.native.assert_not_called()

    def test_console_url_from_an_older_version_can_be_fixed_without_using_its_key(self):
        self.save()
        self.native.reset_mock()
        legacy = dict(REMOTE, base_url="https://platform.openai.com/api-keys", model="openai",
                      remembered=True)
        self.path.write_text(json.dumps(legacy), encoding="utf-8")
        self.assertEqual(settings.get_settings(self.store)["config"], legacy)
        with self.assertRaisesRegex(ExSkillError, "管理网页"):
            settings.get_provider(self.store, legacy)
        with self.assertRaisesRegex(ExSkillError, "管理网页"):
            settings.save_settings(self.store, legacy, True)
        with self.assertRaisesRegex(ExSkillError, "API Key 栏"):
            settings.save_settings(self.store, {"provider": "openai", "api_key": legacy["base_url"]}, True)
        self.native.assert_not_called()
        fixed = settings.save_settings(self.store, {"provider": "openai", "api_key": KEY}, False)
        self.assertEqual(fixed["config"]["base_url"], "https://api.openai.com/v1")
        self.assertFalse(self.vault.items)

    def test_only_platform_native_backend_is_imported(self):
        for platform, module, name in (
            ("linux", "SecretService", "Keyring"), ("win32", "Windows", "WinVaultKeyring"),
            ("darwin", "macOS", "Keyring"),
        ):
            with patch.object(settings.sys, "platform", platform), \
                    patch.object(settings.importlib, "import_module") as load:
                getattr(load.return_value, name).return_value = self.vault
                self.assertIs(resolve_native(), self.vault)
                load.assert_called_once_with("keyring.backends." + module)
                load.side_effect = ImportError(KEY)
                with self.assertRaises(ExSkillError) as exc:
                    resolve_native()
                self.assertNotIn(KEY, str(exc.exception))
                self.assertIn("取消勾选", str(exc.exception))

    def test_local_and_ephemeral_configs_need_no_keyring(self):
        info = self.save(False)
        self.assertFalse(info["config"]["remembered"])
        self.assertNotIn(KEY, repr(info))
        self.assertNotIn(KEY, self.path.read_text(encoding="utf-8"))
        with self.assertRaises(ExSkillError):
            settings.get_provider(self.store, info["config"])
        client = settings.get_provider(self.store, dict(info["config"], api_key=KEY))
        self.assertEqual(client._key, KEY)
        settings.save_settings(self.store, {"provider": "ollama"}, False)
        self.assertEqual(settings.get_provider(self.store, {"provider": "ollama"})._key, "")
        settings.forget_settings(self.store)
        self.native.assert_not_called()

    def test_remember_and_reopen_never_return_or_write_the_key(self):
        info = self.save()
        self.assertEqual(info["config"], dict(REMOTE, base_url="https://test.example/v1", remembered=True))
        self.assertEqual(settings.get_settings(Store(self.store.base_dir)), info)
        self.assertEqual(self.native.call_count, 1)  # public reads never unlock the vault
        self.assertEqual(settings.get_provider(self.store, info["config"])._key, KEY)
        self.assertEqual(settings.save_settings(self.store, info["config"], True), info)
        self.assertEqual(len(self.vault.items), 1)
        self.assertNotIn(KEY, repr(info))
        self.assertNotIn(KEY, repr(settings.get_provider(self.store, info["config"])))
        for file in self.folder.iterdir():
            self.assertNotIn(KEY.encode(), file.read_bytes())
        if os.name == "posix":
            self.assertEqual(self.folder.stat().st_mode & 0o077, 0)
            self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_stale_or_modified_config_cannot_redirect_saved_key(self):
        cfg = self.save()["config"]
        other = dict(cfg, base_url="https://alternate.example/v1")
        self.native.reset_mock()
        for modified in [other, dict(cfg, model="changed"), {"provider": "deepseek", "remembered": True}]:
            with self.assertRaises(ExSkillError):
                settings.get_provider(self.store, modified)
            with self.assertRaises(ExSkillError):
                settings.save_settings(self.store, modified, True)
        self.native.assert_not_called()
        self.path.write_text(json.dumps(other), encoding="utf-8")
        with self.assertRaises(ExSkillError):
            settings.get_provider(self.store, other)
        with self.assertRaises(ExSkillError):
            settings.get_provider(self.store, cfg)

    def test_distinct_projects_and_key_rotation(self):
        second = Store(self.root / "B")
        cfg = self.save()["config"]
        with self.assertRaises(ExSkillError):
            settings.get_provider(second, cfg)
        settings.save_settings(second, dict(REMOTE, api_key="project-two"), True)
        self.save(key="rotated-key")
        self.assertEqual(settings.get_provider(second, cfg)._key, "project-two")
        self.assertEqual(settings.get_provider(self.store, cfg)._key, "rotated-key")
        self.assertEqual(len(self.vault.items), 2)
        self.assertNotIn(KEY, repr(self.vault.items))
        self.assertIsNone(settings.forget_settings(self.store)["config"])
        self.assertEqual(len(self.vault.items), 1)
        self.assertEqual(settings.get_provider(second, cfg)._key, "project-two")

    def test_switch_and_uncheck_revoke_previous_secret(self):
        saved = self.save()["config"]
        settings.save_settings(self.store, saved, False)
        self.assertFalse(self.vault.items)
        self.save()
        settings.save_settings(self.store, {"provider": "ollama"}, False)
        self.assertFalse(self.vault.items)
        with self.assertRaises(ExSkillError):
            settings.get_provider(self.store, saved)
        self.save()
        settings.forget_settings(self.store)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.vault.items)

    def test_no_fallback_or_secret_in_backend_errors(self):
        self.native.side_effect = ExSkillError("凭据库不可用。")
        with self.assertRaises(ExSkillError):
            self.save()
        self.assertFalse(self.path.exists())
        self.save(False)
        self.native.side_effect = None
        with patch.object(self.vault, "set_password", side_effect=RuntimeError(KEY)):
            with self.assertRaises(ExSkillError) as exc:
                self.save()
            self.assertNotIn(KEY, str(exc.exception))
        self.assertFalse(settings.get_settings(self.store)["config"]["remembered"])
        self.assertFalse(self.vault.items)

    def test_failed_file_publication_restores_old_secret_and_config(self):
        old = self.save()["config"]
        with patch.object(settings.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(ExSkillError):
                self.save(key="replacement-key")
            with self.assertRaises(ExSkillError):
                self.save(False)
        self.assertEqual(settings.get_provider(self.store, old)._key, KEY)
        self.assertEqual(list(self.folder.iterdir()), [self.path])
        with patch.object(self.vault, "delete_password", side_effect=RuntimeError(KEY)):
            with self.assertRaises(ExSkillError):
                settings.forget_settings(self.store)
        self.assertEqual(settings.get_provider(self.store, old)._key, KEY)

    def test_missing_key_and_invalid_fields_are_rejected(self):
        for value in (None, 0, 1, "true", {}):
            with self.assertRaises(ExSkillError):
                self.save(value)
        for cfg in [None, {}, REMOTE, {"provider": "ollama"}, dict(REMOTE, remembered=1),
                    dict(REMOTE, api_key=KEY, model=KEY), dict(REMOTE, api_key=KEY, base_url="http://remote")]:
            with self.assertRaises(ExSkillError):
                settings.save_settings(self.store, cfg, True)
        self.native.assert_not_called()
        cfg = self.save()["config"]
        self.vault.items.clear()
        with self.assertRaises(ExSkillError):
            settings.get_provider(self.store, cfg)
        self.assertIsNone(settings.forget_settings(self.store)["config"])

    def test_untrusted_file_fields_and_links_are_not_followed(self):
        cfg = self.save()["config"]
        self.native.reset_mock()
        self.path.write_text(json.dumps(dict(cfg, service="untrusted", account="other")), encoding="utf-8")
        with self.assertRaises(ExSkillError):
            settings.get_provider(self.store, cfg)
        outside = self.root / "outside.json"
        self.path.rename(outside)
        try:
            self.path.symlink_to(outside)
        except (NotImplementedError, OSError):
            self.skipTest("no symlinks")
        with self.assertRaises(ExSkillError):
            self.save()
        with self.assertRaises(ExSkillError):
            settings.forget_settings(self.store)
        self.assertTrue(outside.exists())
        self.native.assert_not_called()

    def test_concurrent_saves_keep_secrets_paired_with_model(self):
        def update(i):
            name = f"model-{i}"
            settings.save_settings(
                self.store, dict(REMOTE, model=name, api_key=f"secret-{name}"), True)

        with ThreadPoolExecutor(max_workers=5) as threads:
            list(threads.map(update, range(10)))
        cfg = settings.get_settings(self.store)["config"]
        self.assertEqual(settings.get_provider(self.store, cfg)._key, "secret-" + cfg["model"])
        self.assertEqual(len(self.vault.items), 1)
