"""Recover from a versioned Codex binary removed by a desktop app update."""
import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

assert 'qa' in Path(os.environ['BEIKE_HOME']).parts, 'Never test on the live library'
from beike.config import DATA, find_codex
from beike.store import uid
from beike import recognition


class CodexDiscoveryTests(unittest.TestCase):
    def test_stale_path_falls_back_to_latest_existing_app_binary(self):
        root = DATA / ('app-location-' + uid())
        old = root / 'OpenAI/Codex/bin/old/codex.exe'
        new = root / 'OpenAI/Codex/bin/new/codex.exe'
        for path in (old, new):
            path.parent.mkdir(parents=True)
            path.write_bytes(b'QA fixture, not an executable')
        os.utime(old, (1, 1))
        os.utime(new, (2, 2))
        with patch.dict(os.environ, {'LOCALAPPDATA': str(root)}), patch('beike.config.shutil.which', return_value=str(old)):
            self.assertEqual(find_codex(), str(old))
            old.rename(old.with_suffix('.retired'))
            self.assertEqual(find_codex(), str(new))

    def test_missing_binary_is_unavailable_without_launching_a_process(self):
        with patch('beike.recognition.find_codex', return_value=None), patch('beike.recognition.subprocess.run') as run:
            self.assertFalse(recognition.login_status(True)['available'])
            with self.assertRaisesRegex(ValueError, '没有找到'):
                recognition.open_login()
            run.assert_not_called()

    def test_binary_change_invalidates_cached_login_failure(self):
        with patch('beike.recognition._status_cache', (time.time(), False, 'old.exe')):
            with patch('beike.recognition.find_codex', return_value='new.exe'), patch('beike.recognition.subprocess.run', return_value=subprocess.CompletedProcess([], 0)) as run:
                self.assertTrue(recognition.login_status()['logged_in'])
                self.assertEqual(run.call_args.args[0], ['new.exe', 'login', 'status'])

    def test_login_uses_resolved_path_and_skips_login_when_already_authenticated(self):
        with patch('beike.recognition.find_codex', return_value='F:/QA/current/codex.exe'), patch('beike.recognition.subprocess.Popen') as launch:
            with patch('beike.recognition.login_status', return_value={'logged_in': True}):
                self.assertIn('无需重复登录', recognition.open_login()['message'])
                launch.assert_not_called()
            with patch('beike.recognition.login_status', return_value={'logged_in': False}):
                recognition.open_login()
                self.assertIn("& 'F:/QA/current/codex.exe' login", launch.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
