#!/usr/bin/env python3
"""Enable/disable opt-in R3 dynamic buffering, keeping persistent credentials."""
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

KEY = 'OPENCLAW_VOICE_DYNAMIC_PLAYBACK'

def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {'status', 'on', 'off'}:
        print('Usage: python3 tools/toggle_openclaw_voice_dynamic.py status|on|off')
        return 2
    path = Path(os.getenv('HOMEAI_CONFIG_FILE', str(Path(os.getenv(
        'HOMEAI_CONFIG_DIR', '~/.config/HomeAIAgent')).expanduser() / 'gateway.env'))).expanduser()
    if not path.is_file() or path.is_symlink():
        print('[FAIL] persistent env missing or unsafe: {}'.format(path))
        return 2
    content = path.read_text(encoding='utf-8')
    values = re.findall(r'^{}=(.*)$'.format(KEY), content, flags=re.M)
    current = values[-1] if values else 'false (R3 default, unset)'
    if sys.argv[1] == 'status':
        print('[VOICE-DYNAMIC] current={} file={}'.format(current, path))
        return 0
    target = 'true' if sys.argv[1] == 'on' else 'false'
    backup = path.with_name(path.name + '.before_voice_dynamic_' + datetime.now().strftime('%Y%m%d_%H%M%S'))
    shutil.copy2(path, backup)
    os.chmod(backup, 0o600)
    out = [line for line in content.splitlines(keepends=True) if not re.match(r'^{}\s*='.format(KEY), line)]
    if out and not out[-1].endswith('\n'):
        out.append('\n')
    out.append('{}={}\n'.format(KEY, target))
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.gateway_voice_dynamic_')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(''.join(out))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print('[VOICE-DYNAMIC] set={} file={} backup={}'.format(target, path, backup))
    print('Restart the one and only Gateway using the normal procedure.')
    return 0

if __name__ == '__main__':
    sys.exit(main())
