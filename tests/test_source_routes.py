import copy
import json
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
a=runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/dual-audio'))
desk='alsa_output.fixture.usb-desk'
main='alsa_output.fixture.hdmi'
rear='bluez_output.fixture.stereo'
extra='alsa_output.fixture.analog'
def sink(label,channels=2,state='RUNNING',**properties):
    return {'description':label,'volume':{str(i):{'value':65536} for i in range(channels)},'state':state,'properties':properties}
class Routes(unittest.TestCase):
    def setUp(self):
        a['devices'][:]=[desk,main]
        self.available={desk:sink('USB desk'),main:sink('HDMI'),rear:sink('Bluetooth'),extra:sink('USB desk'),
                        'alsa_output.fixture.quad':sink('4ch',4),'alsa_output.platform-snd_aloop.0.pro-output-0':sink('loop'),
                        'dual_stereo':sink('mixer'),'bluez_output.off':sink('off',state='UNAVAILABLE'),
                        'alsa_output.fixture.virtual':sink('virtual',**{'node.virtual':True})}
        self.old=a['mods']([[3]*16,[-2]*16],-123,True,pans=[10,-20],pads=[True,False],
                           stereo=dict(a['stereo_defaults'](),device=rear,level=78,delay=91,
                                       eq=[1.5]*16,ranges=[[40,0],[0,20000],[0,90]],slopes=[12,24,24]))
    def test_source_names_eligibility_and_duplicates(self):
        self.assertEqual(a['eligible_sources'](self.available),{desk:'USB desk',main:'HDMI',rear:'Bluetooth',extra:'USB desk'})
        labels=a['source_display_labels'](a['eligible_sources'](self.available))
        self.assertNotEqual(labels[desk],labels[extra])
        self.available[desk]['active_port']='unplugged'
        self.available[desk]['ports']=[{'name':'unplugged','availability':'no'}]
        self.assertNotIn(desk,a['eligible_sources'](self.available))
    def test_swap_preserves_every_filter(self):
        before=copy.deepcopy(self.old)
        new=a['remap_routes'](self.old,[main,desk,rear],self.available)
        self.assertEqual(a['route_targets'](new),[main,desk,rear])
        self.assertEqual(before,self.old)
        self.assertEqual(a['devices'],[desk,main])
        for prior,after in zip(self.old,new):
            if 'filter.graph' in prior['args']:self.assertEqual(prior['args']['filter.graph'],after['args']['filter.graph'])
        self.assertEqual(a['stereo_settings'](new),a['stereo_settings'](before))
    def test_third_pair_and_reconnect(self):
        new=a['remap_routes'](self.old,[desk,main,extra],self.available)
        self.assertEqual(a['route_targets'](new),[desk,main,extra])
        self.assertEqual(a['filter_modules'](new)['dual_range_rear']['args']['filter.graph'],a['filter_modules'](self.old)['dual_range_rear']['args']['filter.graph'])
        off=a['remap_routes'](new,[desk,main,''],self.available)
        self.assertNotIn('dual_range_rear',a['filter_modules'](off))
        restored=a['remap_routes'](off,[desk,main,rear],self.available)
        self.assertEqual(a['route_targets'](restored),[desk,main,rear])
        self.assertEqual(a['stereo_settings'](restored),a['stereo_settings'](self.old))
    def test_invalid_routes(self):
        for targets in ([desk,desk,rear],[desk,'',rear],[desk,main,'dual_stereo'],[desk,main,'bluez_output.off'],[desk,main,'alsa_output.platform-snd_aloop.0.pro-output-0']):
            with self.subTest(targets=targets),self.assertRaises(ValueError):a['remap_routes'](self.old,targets,self.available)
        with self.assertRaises(ValueError):a['route_targets']([])
        with self.assertRaises(ValueError):a['route_targets'](self.old[1:])
    def test_exact_stage_channel_mapping(self):
        def record(target,position=None):
            p={'target.object':target}
            if position is not None:p['combine.audio.position']=json.dumps(position)
            return {'info':{'props':p}}
        targets=[desk,main,rear]
        nodes={k+'_output':record(t) for k,t in zip(a['pairs']+[a['stereo_keys'][2]],targets)}
        nodes['dual_stage_output']=record('dual_stage_bus')
        for target,pos in zip([main,desk,rear],[['FL','FR'],['SL','SR'],['RL','RR']]):
            nodes['output.dual_stage_bus_'+target]=record(target,pos)
        self.assertTrue(a['verified_routes'](targets,nodes,spatial=True))
        nodes['output.dual_stage_bus_'+desk]=record(desk,['FL','FR'])
        self.assertFalse(a['verified_routes'](targets,nodes,spatial=True))
        self.assertTrue(a['verified_routes'](targets,nodes))
        self.assertFalse(a['verified_routes']([main,desk,rear],nodes))
    def test_registry_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'outputs.json'
            with patch.dict(a['write_device_registry'].__globals__,device_file=path):
                a['write_device_registry']([main,desk])
                self.assertEqual(json.loads(path.read_text()),[main,desk])
