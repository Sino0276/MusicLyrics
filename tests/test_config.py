"""설정 저장·불러오기 — 사용자의 키와 오프셋이 사라지지 않아야 함"""
import json
import unittest
from dataclasses import asdict
from unittest import mock

from src import config
from src.config import AppConfig, load_config, save_config


class StartupTest(unittest.TestCase):
    def test_command(self):
        """배포한 실행 파일이면 그 파일을, 아니면 pythonw로 main.py를 실행"""
        with mock.patch.object(config.sys, "executable", r"C:\My App\LyricsOverlay.exe"):
            with mock.patch.object(config.sys, "frozen", True, create=True):
                self.assertEqual(config._startup_command(), r'"C:\My App\LyricsOverlay.exe"')
            command = config._startup_command()
        self.assertTrue(command.startswith(r'"C:\My App\pythonw.exe" "'))
        self.assertTrue(command.endswith(r'\main.py"'))


class ConfigTest(unittest.TestCase):
    def setUp(self):
        for path in config.CONFIG_PATH.parent.glob("config*"):
            path.unlink()
        self.cfg = AppConfig()
        self.cfg.translation.deepl_api_key = "test-key"
        self.cfg.track_offsets["가수::곡"] = 300
        self.cfg.overlay.width = 700

    def _edit(self, change):
        """저장된 설정 파일을 직접 고침"""
        save_config(self.cfg)
        data = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8"))
        change(data)
        config.CONFIG_PATH.write_text(json.dumps(data), encoding="utf-8")

    def test_round_trip(self):
        save_config(self.cfg)
        self.assertEqual(asdict(load_config()), asdict(self.cfg))

    def test_keys_are_encrypted_in_file(self):
        self.cfg.translation.claude_api_key = "한글 key"
        save_config(self.cfg)
        text = config.CONFIG_PATH.read_text(encoding="utf-8")
        for key in ("test-key", "한글 key"):
            self.assertNotIn(key, text)
        self.assertEqual(asdict(load_config()), asdict(self.cfg))

    def test_plain_key_is_encrypted_on_load(self):
        """예전 버전이 그대로 저장한 키는 값을 유지한 채 바로 암호화"""
        self._edit(lambda data: data["translation"].update(deepl_api_key="old-key"))
        self.cfg.translation.deepl_api_key = "old-key"
        self.assertEqual(asdict(load_config()), asdict(self.cfg))
        self.assertNotIn("old-key", config.CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(asdict(load_config()), asdict(self.cfg))

    def test_failed_encryption_keeps_previous_file(self):
        """암호화하지 못하면 키를 그대로 적지 않고, 기존 파일을 유지"""
        self._edit(lambda data: data["translation"].update(deepl_api_key="old-key"))
        before = config.CONFIG_PATH.read_bytes()
        with mock.patch("src.protect.encrypt", side_effect=OSError):
            self.assertEqual(load_config().translation.deepl_api_key, "old-key")
        self.assertEqual(config.CONFIG_PATH.read_bytes(), before)

    def test_unreadable_key_is_cleared(self):
        """다른 PC에서 옮긴 설정은 키만 비우고 나머지는 유지"""
        self.cfg.translation.deepl_api_key = ""
        for value in ("dpapi:AAAA", "dpapi:***"):
            with self.subTest(value):
                self._edit(lambda data: data["translation"].update(deepl_api_key=value))
                self.assertEqual(asdict(load_config()), asdict(self.cfg))

    def test_missing_file(self):
        """처음 실행이면 Windows의 언어로 시작하고 안내를 보여 줌"""
        for language in ("ko", "ja"):
            with mock.patch("src.config.system_language", return_value=language):
                self.assertEqual(asdict(load_config()), asdict(AppConfig(language=language)))

    def test_existing_user_skips_welcome(self):
        """안내가 생기기 전의 설정 파일에는 그 항목이 없음. 안내를 끝내지 않은 파일은 다시 보여 줌"""
        for text, done in (("{}", True), ('{"welcome_done": false}', False), ('{"welcome_done": true}', True)):
            config.CONFIG_PATH.write_text(text, encoding="utf-8")
            self.assertEqual(load_config().welcome_done, done, text)

    def test_unknown_field_is_ignored(self):
        """다른 버전이 저장한 모르는 항목이 있어도 나머지 값은 유지"""
        def change(data):
            data["overlay"]["new_field"] = 1
            data["new_section"] = {"a": 1}
        self._edit(change)
        self.assertEqual(asdict(load_config()), asdict(self.cfg))

    def test_wrong_type_falls_back_only_for_that_field(self):
        def change(data):
            data["overlay"]["font_size"] = "크게"
            data["overlay"]["click_through"] = 1
            data["hotkeys"] = None
        self._edit(change)
        self.assertEqual(asdict(load_config()), asdict(self.cfg))

    def test_integer_for_float_is_accepted(self):
        """투명도 100%는 1로 저장될 수 있음"""
        self._edit(lambda data: data["overlay"].update(opacity=1))
        self.assertEqual(load_config().overlay.opacity, 1)

    def test_broken_file_is_kept(self):
        """읽을 수 없는 파일은 다음 저장 때 덮어쓰지 않도록 따로 보관"""
        for text in ('{"overlay": {', "[]"):
            with self.subTest(text):
                config.CONFIG_PATH.write_text(text, encoding="utf-8")
                save_config(load_config())
                kept = config.CONFIG_PATH.with_suffix(".broken.json")
                self.assertEqual(kept.read_text(encoding="utf-8"), text)

    def test_failed_save_keeps_previous_file(self):
        """저장 도중 실패해도 기존 파일은 그대로"""
        save_config(self.cfg)
        with mock.patch("src.config.os.replace", side_effect=OSError), self.assertRaises(OSError):
            save_config(AppConfig())
        self.assertEqual(asdict(load_config()), asdict(self.cfg))

    def test_sources_follow_current_version(self):
        """이제 없는 소스는 빼고, 새로 생긴 소스는 끝에 넣음. 사용자가 정한 순서는 유지"""
        for saved, expected in (
            (["lrclib", "netease", "musixmatch", "local", "genius", "azlyrics"], ["lrclib", "netease", "local"]),
            (["netease", "genius"], ["netease", "lrclib", "local"]),
            ([], ["lrclib", "local", "netease"]),
        ):
            with self.subTest(saved):
                self._edit(lambda data: data["lyrics"].update(source_priority=saved, genius_api_key="old-key"))
                loaded = load_config()
                self.assertEqual(loaded.lyrics.source_priority, expected)
                save_config(loaded)   # 쓰지 않는 키는 파일에 남기지 않음
                self.assertNotIn("genius", config.CONFIG_PATH.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
