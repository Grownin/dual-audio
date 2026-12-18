import runpy
import unittest
from pathlib import Path

app = runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/dual-audio'))
app['devices'][:] = ['test_front', 'test_rear']

class Audio(unittest.TestCase):
    def test_channels(self):
        m = app['mods']([[0]*10]*2)
        self.assertEqual(m[2]['args']['combine.props']['audio.position'], ['FL','FR'])
        self.assertEqual(m[3]['args']['combine.props']['audio.position'], ['FL','FR','RL','RR'])
        for pair in m[:2]:
            self.assertEqual(app['gains'](pair), [0]*10)

    def test_delays(self):
        for ms in (-1000,-25,0,25,1000):
            m = app['mods']([[0]*10]*2,ms)
            self.assertEqual(app['shift'](m),ms)
            self.assertEqual(min(app['delay_ms'](p) for p in m[:2]),0)

    def test_pan(self):
        for pan in range(-100,101):
            m = app['mods']([[0]*10]*2,pans=[pan,0])
            self.assertEqual(app['pan_pad'](m[0]),(pan,False))
            self.assertEqual(app['pan_pad'](m[1]),(0,False))
