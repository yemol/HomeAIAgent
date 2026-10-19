#!/usr/bin/env python3
import json
import tempfile
from pathlib import Path

from security.device_auth import AuthContext, DeviceAuthManager


def write_json(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding='utf-8')


def manager(root: Path) -> DeviceAuthManager:
    reg = root/'cfg'/'devices.json'
    sec = root/'cfg'/'secrets.json'
    audit = root/'data'/'security.log'
    runtime = root/'data'/'device_status.json'
    write_json(reg, {'version':1,'devices':{'known':{'enabled':True,'role':'companion','scopes':[],'label':''}}})
    write_json(sec, {'version':1,'secrets':{}})
    return DeviceAuthManager(mode='observe', registry_file=reg, secrets_file=sec, audit_log=audit, runtime_file=runtime)


def test_gateway_start_prunes_unknown():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td); m=manager(root)
        write_json(m.runtime_file, {'version':1,'devices':{
            'known':{'connected':True,'authenticated':True,'state':'ok'},
            'KitchenTerminal-iPadMini-262143':{'role':'kitchen','connected':False,'state':'offline'},
        }})
        m.mark_gateway_start()
        snap=m.runtime_snapshot()['devices']
        assert 'KitchenTerminal-iPadMini-262143' not in snap
        assert snap['known']['connected'] is False
        assert snap['known']['authenticated'] is False
        assert snap['known']['state']=='offline'


def test_unknown_disconnect_is_removed():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td); m=manager(root)
        unknown='KitchenTerminal-iPadMini-797295'
        write_json(m.runtime_file, {'version':1,'devices':{unknown:{'role':'kitchen','connected':True,'connection_id':'abc'}}})
        ctx=AuthContext(device_id=unknown, role='kitchen', peer='127.0.0.1', connection_id='abc')
        m.mark_disconnected(ctx)
        assert unknown not in m.runtime_snapshot()['devices']


def test_registered_disconnect_is_retained():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td); m=manager(root)
        write_json(m.runtime_file, {'version':1,'devices':{'known':{'connected':True,'connection_id':'abc'}}})
        ctx=AuthContext(device_id='known', role='companion', peer='127.0.0.1', connection_id='abc')
        m.mark_disconnected(ctx)
        row=m.runtime_snapshot()['devices']['known']
        assert row['connected'] is False
        assert row['state']=='offline'


if __name__ == '__main__':
    test_gateway_start_prunes_unknown()
    test_unknown_disconnect_is_removed()
    test_registered_disconnect_is_retained()
    print('PASS security runtime unknown cleanup')
