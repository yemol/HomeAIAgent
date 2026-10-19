#!/usr/bin/env python3
"""Toggle R2 sentence-to-sentence gapless playback without touching secrets."""
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ENV_KEY = 'OPENCLAW_VOICE_SMOOTH_PLAYBACK'


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {'status', 'on', 'off'}:
        print('Usage: python3 tools/toggle_openclaw_voice_smooth.py status|on|off')
        return 2
    path = Path(os.getenv('HOMEAI_CONFIG_FILE', str(Path(os.getenv(
        'HOMEAI_CONFIG_DIR', '~/.config/HomeAIAgent')).expanduser() / 'gateway.env'))).expanduser()
    if not path.is_file() or path.is_symlink():
        print('[FAIL] persistent env missing or unsafe: {}'.format(path))
        return 2
    content = path.read_text(encoding='utf-8')
    lines = re.findall(r'^{}=(.*)$'.format(ENV_KEY), content, flags=re.M)
    current = lines[-1] if lines else 'true (R2 default, unset)'
    if sys.argv[1] == 'status':
        print('[VOICE-SMOOTH] current={} file={}'.format(current, path))
        return 0
    target = 'true' if sys.argv[1] == 'on' else 'false'
    backup = path.with_name(path.name + '.before_voice_smooth_' + datetime.now().strftime('%Y%m%d_%H%M%S'))
    shutil.copy2(path, backup)
    os.chmod(backup, 0o600)
    out = [line for line in content.splitlines(keepends=True) if not re.match(r'^{}\s*='.format(ENV_KEY), line)]
    if out and not out[-1].endswith('\n'):
        out.append('\n')
    out.append('{}={}\n'.format(ENV_KEY, target))
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.gateway_voice_smooth_')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(''.join(out))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print('[VOICE-SMOOTH] set={} file={} backup={}'.format(target, path, backup))
    print('Restart the ONLY HomeAIAgent Gateway with your normal procedure.')
    return 0

if __name__ == '__main__':
    sys.exit(main())
