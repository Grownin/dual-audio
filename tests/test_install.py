import json
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import install
class Installer(unittest.TestCase):
    def test_fresh_install_and_upgrade_preserve_profile(self):
        app=runpy.run_path(str(ROOT/'src/dual-audio'))
        with tempfile.TemporaryDirectory() as d:
            t=Path(d);home=t/'home';home.mkdir();stage=t/'assets';stage.mkdir()
            conf=home/'config'/'85-dual-audio.conf';registry=home/'config'/'outputs.json'
            app['path']=conf;app['device_file']=registry
            targets=['alsa_output.fixture.desk','bluez_output.fixture.main','']
            with patch.multiple(install,HOME=home,APP=home/'share',BIN=home/'bin'/'dual-audio',ENTRY=home/'app'/'dual-audio.desktop'):
                self.assertIsNone(install.ensure_profile(app,False))
                install.build_assets(stage)
                files=install.plan_assets(stage,app,targets,False)
                install.publish(files)
                old=conf.read_bytes();reg=registry.read_bytes()
                self.assertEqual(app['route_targets'](json.loads(old.decode().split('=',1)[1])),targets)
                self.assertTrue(install.BIN.stat().st_mode&0o100)
                with self.assertRaises(RuntimeError):install.ensure_profile(app,False)
                upgraded=install.plan_assets(stage,app,targets,True)
                self.assertNotIn(conf,upgraded);self.assertNotIn(registry,upgraded)
                install.publish(upgraded,replace=True)
                self.assertEqual(conf.read_bytes(),old);self.assertEqual(registry.read_bytes(),reg)
    def test_failure_restores_previous_files_and_new_file_removed(self):
        with tempfile.TemporaryDirectory() as d:
            a,b,c=[Path(d)/k for k in ('a','b','c')]
            a.write_bytes(b'old');c.write_bytes(b'original')
            original=install.atomic_file
            def fail(dest,*args):
                if dest==c and args[0]==b'new':raise OSError('simulated')
                return original(dest,*args)
            with patch.object(install,'atomic_file',side_effect=fail),self.assertRaises(OSError):
                install.publish({a:(b'new',0o600),b:(b'new',0o600),c:(b'new',0o600)},replace=True)
            self.assertEqual(a.read_bytes(),b'old');self.assertFalse(b.exists());self.assertEqual(c.read_bytes(),b'original')
    def test_refuse_symlink_without_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=[Path(d)/n for n in ('a','b')]
            a.write_bytes(b'keep');b.symlink_to(a)
            with self.assertRaises(RuntimeError):install.publish({b:(b'new',0o600)},replace=True)
            self.assertEqual(a.read_bytes(),b'keep')
