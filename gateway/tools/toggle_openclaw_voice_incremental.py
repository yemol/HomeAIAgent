#!/usr/bin/env python3
"""Safely toggle the R1 stream feature; never restart or touch credentials."""
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {'status', 'on', 'off'}:
        print('Usage: python3 tools/toggle_openclaw_voice_incremental.py status|on|off')
        return 2
    path = Path(os.getenv('HOMEAI_CONFIG_FILE', str(Path(os.getenv('HOMEAI_CONFIG_DIR', '~/.config/HomeAIAgent')).expanduser() / 'gateway.env'))).expanduser()
    if not path.is_file() or path.is_symlink():
        print(f'[FAIL] persistent env missing or unsafe: {path}')
        return 2
    content = path.read_text(encoding='utf-8')
    found = re.findall(r'^OPENCLAW_VOICE_INCREMENTAL=(.*)$',content,flags=re.M)
    value = found[-1] if found else 'false (unset)'
    if sys.argv[1] == 'status':
        print(f'[VOICE-STREAM] current={value} file={path}')
        return 0
    wanted = 'true' if sys.argv[1]=='on' else 'false'
    backup = path.with_name(path.name+'.before_voice_stream_'+datetime.now().strftime('%Y%m%d_%H%M%S'))
    shutil.copy2(path, backup)
    os.chmod(backup,0o600)
    lines = content.splitlines(keepends=True)
    output = [line for line in lines if not re.match(r'^OPENCLAW_VOICE_INCREMENTAL\s*=',line)]
    if output and not output[-1].endswith('\n'):
        output.append('\n')
    output.append('OPENCLAW_VOICE_INCREMENTAL='+wanted+'\n')
    fd,tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.gateway_voice_stream_')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as handle:
            handle.write(''.join(output))
        os.chmod(tmp,0o600)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    print(f'[VOICE-STREAM] set={wanted} file={path} backup={backup}')
    print('Restart the single HomeAIAgent Gateway with your normal deployment procedure.')
    return 0

if __name__ == '__main__':
    sys.exit(main())
