#!/usr/bin/env python3
from pathlib import Path
import tempfile
from tools.tune_followup_window import update_window


def test_config_preservation():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td)/'gateway.env'
        p.write_text('ASR_PROVIDER=voice_edge\nTTS_PROVIDER=voice_edge\nHOMEAI_FOLLOWUP_TIMEOUT_SEC=10\nSECURITY_MODE=observe\nSECRET_KEEP=not-displayed\n', encoding='utf-8')
        p.chmod(0o600)
        backup = update_window(p, 15)
        assert backup.exists()
        assert backup.read_text().count('HOMEAI_FOLLOWUP_TIMEOUT_SEC=10') == 1
        text = p.read_text()
        assert 'HOMEAI_FOLLOWUP_TIMEOUT_SEC=15' in text
        assert 'ASR_PROVIDER=voice_edge' in text
        assert 'TTS_PROVIDER=voice_edge' in text
        assert 'SECURITY_MODE=observe' in text
        assert 'SECRET_KEEP=not-displayed' in text
        assert p.stat().st_mode & 0o777 == 0o600
        assert update_window(p, 15) == p
        try:
            update_window(p, 31)
        except ValueError:
            pass
        else:
            raise AssertionError('unbounded followup window allowed')


if __name__ == '__main__':
    test_config_preservation()
    print('[PASS] followup config tool preserves unrelated settings and backups')
