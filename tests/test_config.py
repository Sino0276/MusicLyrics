"""설정 저장·불러오기 — 사용자의 키와 오프셋이 사라지지 않아야 함"""
import json
import unittest
from dataclasses import asdict
from pathlib import Path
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

    def _repair(self, registered: str, enabled: bool, installed: bool, existing: tuple = ()) -> str:
        """C:\\New의 앱을 시작한 뒤 자동 실행으로 등록된 명령"""
        values = {"LyricsOverlay": registered} if registered else {}

        def query(_key, name):
            if name not in values:
                raise FileNotFoundError
            return values[name], 1
        winreg = mock.MagicMock(
            QueryValueEx=query, DeleteValue=lambda _key, name: values.pop(name),
            SetValueEx=lambda _key, name, _zero, _kind, value: values.update({name: value}))
        with mock.patch.dict("sys.modules", winreg=winreg), \
                mock.patch.object(config.sys, "executable", r"C:\New\LyricsOverlay.exe"), \
                mock.patch.object(config.sys, "frozen", True, create=True), \
                mock.patch.object(Path, "exists", lambda path: str(path) in existing):
            config.repair_startup_registry(enabled, installed)
        return values.get("LyricsOverlay", "")

    def test_repair(self):
        """zip에서 설치 파일로 옮기거나 다시 설치하면, 설정은 켜짐인데 실행되지 않았음"""
        new, old = r'"C:\New\LyricsOverlay.exe"', r'"C:\Old\LyricsOverlay.exe"'
        script = r'"C:\Python\pythonw.exe" "C:\code\main.py"'
        for name, registered, enabled, installed, existing, expected in (
                ("다시 설치함", "", True, True, (), new),
                ("옛 폴더를 지움", old, True, False, (), new),
                ("옛 폴더가 남아 있음", old, True, True, (old.strip('"'),), new),
                ("zip을 한 번 실행해 봄", old, True, False, (old.strip('"'),), old),
                ("main.py로 쓰는 중", script, True, True, (r"C:\Python\pythonw.exe",), script),
                ("설정만 초기화함", new.lower(), False, True, (), ""),
                ("꺼 둠, 다른 폴더의 앱", old, False, True, (), old)):
            with self.subTest(name):
                self.assertEqual(self._repair(registered, enabled, installed, existing), expected)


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

    def test_broken_file_is_restored_from_copy(self):
        """깨지거나 비어 버린 설정 파일은 마지막으로 저장한 사본으로 되살림"""
        for data in (b"", b"\0" * 300, b'{"overlay": {', b"[]"):
            with self.subTest(data):
                save_config(self.cfg)
                config.CONFIG_PATH.write_bytes(data)
                self.assertEqual(asdict(load_config()), asdict(self.cfg))
                self.assertEqual(config.recovery, config.RESTORED)
                self.assertEqual(config.CONFIG_PATH.with_suffix(".broken.json").read_bytes(), data)
                self.assertEqual(asdict(load_config()), asdict(self.cfg))   # 파일도 고쳐 두어 다음에는 알리지 않음
                self.assertEqual(config.recovery, "")

    def test_broken_file_and_copy(self):
        """사본도 깨졌으면 기본값으로 시작"""
        save_config(self.cfg)
        config.CONFIG_PATH.write_text("x", encoding="utf-8")
        config._backup_path().write_text("x", encoding="utf-8")
        with mock.patch("src.config.system_language", return_value="ja"):
            self.assertEqual(asdict(load_config()), asdict(AppConfig(language="ja")))
        self.assertEqual(config.recovery, config.RESET)

    def test_deleted_file_is_not_restored(self):
        """사용자가 초기화하려고 지운 설정은 사본으로 되살리지 않음"""
        save_config(self.cfg)
        config.CONFIG_PATH.unlink()
        self.assertEqual(load_config().track_offsets, {})
        self.assertEqual(config.recovery, "")

    def test_unreadable_file(self):
        """내용이 멀쩡해도 읽을 수 없으면(디스크 오류, 잠김) 사본으로 실행하고, 사본도 읽을 수 없으면 기본값으로 시작"""
        save_config(self.cfg)
        real = Path.read_text
        for unreadable, failures, expected, recovery in [
            ({"config.json"}, 99, self.cfg, config.RESTORED),
            ({"config.json"}, 2, self.cfg, ""),   # 잠깐 잠겼으면 기다렸다가 읽음
            ({"config.json", "config.backup.json"}, 99, AppConfig(), config.RESET),
        ]:
            left = dict.fromkeys(unreadable, failures)

            def read_text(path, *args, **kwargs):
                if left.get(path.name, 0) > 0:
                    left[path.name] -= 1
                    raise PermissionError
                return real(path, *args, **kwargs)
            with self.subTest(unreadable=unreadable, failures=failures), \
                    mock.patch.object(Path, "read_text", read_text), mock.patch("src.config.time.sleep"), \
                    mock.patch("src.config.system_language", return_value=AppConfig().language), \
                    mock.patch("src.config.os.replace", side_effect=PermissionError):
                self.assertEqual(load_config().track_offsets, expected.track_offsets)
                self.assertEqual(config.recovery, recovery)
        self.assertEqual(asdict(load_config()), asdict(self.cfg))   # 읽지 못한 파일은 그대로 남음

    def test_unreadable_settings_are_not_overwritten(self):
        """잠겨서 기본값으로 시작했으면, 멀쩡할 수 있는 이전 설정을 따로 보관한 뒤에만 새 설정을 저장"""
        save_config(self.cfg)
        original = config.CONFIG_PATH.read_bytes()
        locked = mock.patch("src.config.os.replace", side_effect=PermissionError)
        with mock.patch.object(Path, "read_text", side_effect=PermissionError), mock.patch("src.config.time.sleep"), locked:
            defaults = load_config()
        with locked, self.assertRaises(OSError):
            save_config(defaults)
        self.assertEqual(config.CONFIG_PATH.read_bytes(), original)
        for _ in range(2):   # 풀린 뒤 처음 저장할 때 보관하고, 그다음 저장이 보관한 파일을 덮지 않음
            save_config(defaults)
            self.assertEqual(config.CONFIG_PATH.with_suffix(".broken.json").read_bytes(), original)
        self.assertEqual(load_config().track_offsets, {})

    def test_restored_settings_are_used_when_disk_is_full(self):
        """되살린 내용을 파일에 쓰지 못해도 그 설정으로 실행"""
        save_config(self.cfg)
        config.CONFIG_PATH.write_text("x", encoding="utf-8")
        with mock.patch("src.config.os.replace", side_effect=OSError):
            self.assertEqual(asdict(load_config()), asdict(self.cfg))
        self.assertEqual(asdict(load_config()), asdict(self.cfg))

    def test_copy_follows_every_save(self):
        """지운 API 키가 사본에 남지 않게 함"""
        save_config(self.cfg)
        self.cfg.translation.deepl_api_key = ""
        save_config(self.cfg)
        self.assertEqual(config._backup_path().read_bytes(), config.CONFIG_PATH.read_bytes())

    def test_failed_copy_does_not_fail_save(self):
        real = config.os.replace

        def _replace(source, target):
            if target == config._backup_path():
                raise PermissionError
            real(source, target)
        with mock.patch("src.config.os.replace", side_effect=_replace):
            save_config(self.cfg)
        self.assertEqual(asdict(load_config()), asdict(self.cfg))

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

    def test_new_services_are_turned_on_once(self):
        """새로 지원하는 서비스는 켜고, 사용자가 끈 서비스는 다시 켜지 않음"""
        self._edit(lambda data: (data.update(allowed_services=["youtube_music", "other"]), data.pop("known_services")))
        loaded = load_config()
        self.assertEqual(loaded.allowed_services, ["youtube_music", "other", "apple_music", "flo"])
        loaded.allowed_services.remove("flo")
        save_config(loaded)
        self.assertEqual(load_config().allowed_services, ["youtube_music", "other", "apple_music"])


if __name__ == "__main__":
    unittest.main()
