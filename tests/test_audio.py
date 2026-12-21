import runpy
import unittest
from pathlib import Path

app = runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/dual-audio'))
app['devices'][:] = ['test_front', 'test_rear']

class Audio(unittest.TestCase):
    def test_channels(self):
        m = app['mods']([[0]*16]*2)
        self.assertEqual(m[2]['args']['combine.props']['audio.position'], ['FL','FR'])
        self.assertEqual(list(app['modes']),['dual_stereo'])
        streams=m[2]['args']['stream.rules']
        self.assertEqual([r['matches'][0]['node.name'] for r in streams],app['stereo_keys'][:2])
        for r in streams:
            route=r['actions']['create-stream']
            self.assertEqual(route['combine.audio.position'], ['FL','FR'])
            self.assertEqual(route['audio.position'], ['FL','FR'])
        for pair in m[:2]:
            self.assertEqual(app['gains'](pair), [0]*16)

    def test_delays(self):
        for ms in (-1000,-25,0,25,1000):
            m = app['mods']([[0]*16]*2,ms)
            self.assertEqual(app['shift'](m),ms)
            self.assertEqual(min(app['delay_ms'](p) for p in m[:2]),0)

    def test_pan(self):
        for pan in range(-100,101):
            m = app['mods']([[0]*16]*2,pans=[pan,0])
            self.assertEqual(app['pan_pad'](m[0]),(pan,False))
            self.assertEqual(app['pan_pad'](m[1]),(0,False))

    def test_remove_old_virtual_sink_only(self):
        from unittest.mock import patch
        opts=dict(app['stereo_defaults'](),device='alsa_output.dual_green',delay=202)
        current=app['mods']([[1]*16,[2]*16],-202,stereo=opts)
        old={'name':'libpipewire-module-combine-stream','args':{'node.name':'quad_40'}}
        stored=current[:3]+[old]+current[3:]
        def save(data):stored[:]=data
        with patch.dict(app['upgrade_routes'].__globals__,settings=lambda:stored,save_modules=save):
            app['upgrade_routes']()
            app['upgrade_routes']()
        self.assertEqual(stored,current)

    def test_mixer_mute_only_touches_the_selected_virtual_sink(self):
        from unittest.mock import Mock,patch
        mute=app['set_mix_mute']
        run=Mock(return_value='')
        with patch.dict(mute.__globals__,run=run,sinks=lambda:{'shanling_eq':{'mute':False}}):
            self.assertFalse(mute('shanling_eq',False)['shanling_eq']['mute'])
            run.assert_called_once_with('pactl','set-sink-mute','shanling_eq','0')
            mute('dual_range_rear',True)
            run.assert_called_with('pactl','set-sink-mute','dual_range_rear','1')
            for key in ['dual_stage','dual_stereo',*app['devices']]:
                with self.assertRaises(ValueError):mute(key,False)
            self.assertEqual(run.call_count,2)

    def test_player(self):
        for sink in ['desk_eq','shanling_eq','dual_stereo']:
            cmd = app['test_command']('stereo.wav',sink)
            self.assertEqual(cmd[1], '--device='+sink)
            self.assertEqual(Path(cmd[-1]).name, 'stereo.wav')

    def test_stereo_filter_lifecycle(self):
        from unittest.mock import patch, Mock
        route = app['StageRoute']()
        active = {'serpantinum_sink': {}, 'dual_stage': {}}
        with patch.dict(route.sync.__globals__, run=Mock(), sinks=lambda: {}), patch.object(app['sp'], 'run') as start:
            ctl = route.sync.__globals__['run']
            route.sync('dual_stereo',active)
            route.sync('dual_stage',{})
            route.restore()
            ctl.assert_not_called()
            start.assert_not_called()
            route.sync('dual_stage',active)
            route.sync('dual_stage',{})
            ctl.assert_called_once_with('serpantinum-audio','ctl','quit')
            self.assertTrue(route.paused)
            route.sync('dual_stereo',{})
            route.restore()
            start.assert_called_once()
            self.assertEqual(start.call_args.args[0], ['serpantinum-audio','start'])
            self.assertFalse(route.paused)

    def test_restore_on_failed_probe(self):
        from unittest.mock import patch, Mock
        route = app['StageRoute']()
        with patch.dict(route.sync.__globals__, run=Mock(), sinks=Mock(side_effect=RuntimeError('pipewire'))), patch.object(app['sp'], 'run') as start:
            with self.assertRaisesRegex(RuntimeError, 'pipewire'):
                route.sync('dual_stage', {'serpantinum_sink': {}})
            start.assert_called_once()
            self.assertFalse(route.paused)

    def test_dual_routes_and_rear_disconnect(self):
        opts = app['stereo_defaults']()
        m = app['mods']([[0]*16]*2, -198, False, [-66,0], [False,False])
        self.assertEqual(len(m), 5)
        self.assertEqual(app['shift'](m), -198)
        self.assertEqual(app['pan_pad'](m[0]), (-66,False))
        opts.update(device='alsa_output.usb-Example', level=25, pan=40, delay=120,
                    ranges=[[80,0],[0,80],[80,12000]])
        n = app['stereo_modules'](m,opts)
        self.assertEqual(n[:2],m[:2])
        self.assertEqual(n[2]['args']['combine.props'],m[2]['args']['combine.props'])
        self.assertEqual(len(n),6)
        rules = n[2]['args']['stream.rules']
        self.assertEqual([r['matches'][0]['node.name'] for r in rules], app['stereo_keys'])
        for i,target in enumerate(app['pairs']+[opts['device']]):
            self.assertEqual(rules[i]['actions']['create-stream']['combine.audio.position'], ['FL','FR'])
            playback = n[3+i]['args']['playback.props']
            self.assertEqual(playback['target.object'],target)
            self.assertTrue(playback['node.dont-fallback'])
        ctl = app['params'](n[5])
        self.assertEqual(ctl['Rinput:Gain 1'],0.25)
        self.assertAlmostEqual(ctl['Linput:Gain 1'],0.15)
        self.assertEqual(ctl['Rsync:Delay (s)'],0.12)
        opts['device']=''
        off=app['stereo_modules'](n,opts)
        self.assertEqual(len(off),5)
        self.assertEqual(len(off[2]['args']['stream.rules']),2)
        self.assertEqual(app['stereo_settings'](off),opts)
        self.assertTrue(app['stereo_settings'](n)['device'])

    def test_range_bypass_and_validation(self):
        for limits in [[0,0],[80,0],[0,80],[20,20000]]:
            ctl=app['params']({'args':{'filter.graph':app['range_graph'](limits)}})
            for side in 'LR':
                for band,cutoff in zip(['hp','lp'],limits):
                    self.assertEqual(ctl[side+band+'mix:Gain 1'],float(not cutoff))
                    self.assertEqual(ctl[side+band+'mix:Gain 2'],float(bool(cutoff)))
                    if cutoff:self.assertEqual(ctl[side+band+':Freq'],cutoff)
        for limits in [[0,12],[80,80],[1000,100],[10,15000],[0,21000]]:
            with self.assertRaises(ValueError):app['range_graph'](limits)

    def test_free_stereo_devices(self):
        stereo={'volume':{'front-left':{},'front-right':{}}}
        sample={key:stereo for key in app['pairs']+app['stereo_keys']+app['devices']+
                ['serpantinum_sink','dual_stereo','dual_stage','alsa_output.free','bluez_output.example']}
        sample['alsa_output.mono']={'volume':{'mono':{}}}
        self.assertEqual(set(app['rear_outputs'](sample)), {'alsa_output.free','bluez_output.example'})
        for bad in app['devices']+['dual_stereo','desk_eq','serpantinum_sink']:
            with self.assertRaises(ValueError):
                app['mods']([[0]*16]*2,stereo=dict(app['stereo_defaults'](),device=bad))

    def test_range_live_changes_only_the_requested_pair(self):
        from unittest.mock import patch,Mock
        m=app['mods']([[0]*16]*2)
        opts=app['stereo_defaults']()
        opts['ranges'][1]=[0,120]
        new=app['stereo_modules'](m,opts)
        nodes={'dual_range_b':{'id':17,'info':{'props':{'dual.audio.version':'3'}}}}
        run=Mock(return_value='')
        with patch.dict(app['update_filters'].__globals__,live_nodes=lambda:nodes,run=run):
            app['update_filters'](new,m)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[:4],('pw-cli','set-param','17','Props'))
        self.assertIn('Rlp:Freq',run.call_args.args[-1])

    def test_linked_delay(self):
        opts = dict(app['stereo_defaults'](),device='alsa_output.usb-Third',delay=17,link_front=True)
        for shift in (-1000,-198,0,55,1000):
            m = app['mods']([[0]*16]*2,shift,stereo=opts)
            self.assertEqual(app['delay_ms'](m[5]),max(0,-shift))
            self.assertEqual(app['delay_ms'](m[0]),app['delay_ms'](m[5]))
            self.assertEqual(app['stereo_settings'](m)['delay'],max(0,-shift))
            self.assertEqual(app['shift'](m),shift)
        self.assertEqual(opts['delay'],17)
        opts['link_front']=False
        m = app['mods']([[0]*16]*2,-198,stereo=opts)
        self.assertEqual(app['delay_ms'](m[5]),17)

    def test_link_updates_live(self):
        from unittest.mock import patch,Mock
        opts = dict(app['stereo_defaults'](),device='alsa_output.usb-Third',link_front=True)
        before = app['mods']([[0]*16]*2,-198,stereo=opts)
        after = app['mods']([[0]*16]*2,-112,stereo=opts)
        nodes={key:{'id':idx,'info':{'props':{'dual.audio.version':'4' if key=='dual_range_rear' else '3'}}}
               for idx,key in enumerate(['desk_eq','dual_range_rear'])}
        run=Mock(return_value='')
        with patch.dict(app['update_filters'].__globals__,live_nodes=lambda:nodes,run=run):
            app['update_filters'](after,before)
        self.assertEqual([call.args[2] for call in run.call_args_list], ['0','1'])
        for call in run.call_args_list:
            self.assertIn('0.112',call.args[-1])

    def test_rear_eq_boost_and_isolation(self):
        gains=[0,2,-2,1,0,6,-3,0,0,0,0,1,2,0,1,0]
        opts=dict(app['stereo_defaults'](),device='alsa_output.third',eq=gains,
                  level=150,link_front=True)
        base=app['mods']([[0]*16]*2,-196)
        n=app['stereo_modules'](base,opts)
        self.assertEqual(n[:2],base[:2])
        self.assertEqual(n[3:5],base[3:5])
        self.assertEqual(app['delay_ms'](n[5]),196)
        params=app['params'](n[5])
        for side in 'LR':
            self.assertEqual([params[side+band+':Gain'] for band in app['bands']],gains)
            self.assertAlmostEqual(params[side+'input:Gain 1'],1.5**3)
        off=app['stereo_modules'](n,dict(opts,device=''))
        self.assertEqual(app['stereo_settings'](off)['eq'],gains)
        for level in [0,25,100,110,150,200]:
            self.assertAlmostEqual(app['rear_gain'](level),level/100 if level<=100 else (level/100)**3)
        with self.assertRaises(ValueError):app['stereo_modules'](n,dict(opts,level=201))
        with self.assertRaises(ValueError):app['stereo_modules'](n,dict(opts,eq=[19]*16))

    def test_rear_eq_live_change(self):
        from unittest.mock import Mock,patch
        opts=dict(app['stereo_defaults'](),device='alsa_output.third')
        m=app['mods']([[0]*16]*2,stereo=opts)
        n=app['stereo_modules'](m,dict(opts,eq=[0]*8+[4]+[0]*7))
        nodes={'dual_range_rear':{'id':99,'info':{'props':{'dual.audio.version':'4'}}}}
        run=Mock(return_value='')
        with patch.dict(app['update_filters'].__globals__,live_nodes=lambda:nodes,run=run):
            app['update_filters'](n,m)
            run.assert_called_once()
            self.assertIn('Leq6:Gain',run.call_args.args[-1])
            self.assertIn('Req6:Gain',run.call_args.args[-1])
            nodes['dual_range_rear']['info']['props']['dual.audio.version']='3'
            with self.assertRaisesRegex(RuntimeError,'Перезапустить звук'):
                app['update_filters'](n,m)
