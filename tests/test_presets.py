import copy
import json
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

app = runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/dual-audio'))
app['devices'][:] = ['test_front', 'test_rear']


class Presets(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(app['preset_path'].__globals__, PRESET_DIR=Path(temp.name)))
        self.mix = [dict(device='out'+str(i),pan=-10*i,output=20*i,level=110+i)
                    for i in range(3)]
        self.eq = [dict(eq=[-1.4]*16,centers=app['freqs'][:],pad=False,range=[80.5,12299.9],slope=24)
                   for _ in range(3)]

    def test_legacy_storage_format(self):
        for bank,rows in [('mix',self.mix),('eq',self.eq)]:
            for i in range(5):
                self.assertIsNone(app['load_preset'](bank,i))
                app['save_preset'](bank,i,f'Тест {i}',rows)
        self.mix[1]['level']=154
        app['save_preset']('mix',2,'Новый',self.mix)
        for i in range(5):
            self.assertEqual(app['load_preset']('eq',i)['rows'],self.eq)
            saved=app['load_preset']('mix',i)
            self.assertEqual(saved['rows'][1]['level'],154 if i==2 else 111)
            self.assertEqual(saved['name'],'Новый' if i==2 else f'Тест {i}')
        with self.assertRaises(ValueError):
            app['save_preset']('mix',5,'шестой',self.mix)

    def test_fifth_slot_roundtrip_does_not_modify_others(self):
        original = app['save_slot_pair'](3,'Fourth',self.mix,self.eq)
        trial = app['save_slot_pair'](4,'Test 05',self.mix,self.eq)
        self.assertEqual(trial['parts'], original['parts'])
        changed = copy.deepcopy(self.eq)
        changed[1]['eq'][3] = -2.0
        app['save_slot_pair'](4,'Trial',self.mix,changed)
        self.assertEqual(app['load_slot'](3),original)
        self.assertEqual(app['load_slot'](4)['parts']['eq'],changed)
        self.assertTrue(app['preset_path']('mix',4).name=='mix-5.json')

    def test_invalid_data_does_not_overwrite(self):
        for bank,rows,bad in [
            ('mix',self.mix,[dict(level=201),dict(output=-1),dict(pan=101),dict(level=float('nan'))]),
            ('eq',self.eq,[dict(slope=36),dict(range=[20,10]),dict(eq=[1]*9),dict(centers=[20001]*16)])
        ]:
            saved=app['save_preset'](bank,0,'Тест',rows)
            for change in bad:
                invalid=copy.deepcopy(rows)
                invalid[-1].update(change)
                with self.assertRaises(ValueError):
                    app['save_preset'](bank,0,'Ошибка',invalid)
                self.assertEqual(app['load_preset'](bank,0),saved)
        app['preset_path']('mix',1).write_text('{')
        with self.assertRaises(ValueError):
            app['load_preset']('mix',1)

    def test_disconnected_device(self):
        self.mix[2].update(device='',output=None)
        app['save_preset']('mix',0,'',self.mix)
        self.assertEqual(app['load_preset']('mix',0)['rows'],self.mix)


    def test_linked_presets_and_legacy_slots(self):
        self.assertIsNone(app['load_slot'](0))
        app['save_preset']('mix',0,'Mixer',self.mix)
        self.assertEqual(app['load_slot'](0)['parts'],dict(mix=self.mix))
        app['save_preset']('eq',0,'Tone',self.eq)
        both=app['load_slot'](0)
        self.assertEqual(both,dict(name='Tone',parts=dict(mix=self.mix,eq=self.eq)))
        app['save_slot_pair'](1,'Музыка',self.mix,self.eq)
        self.assertEqual(app['load_slot'](1)['parts'],both['parts'])
        for bank in ('mix','eq'):
            self.assertEqual(app['load_preset'](bank,1)['name'],'Музыка')
        app['preset_path']('eq',0).write_text('{')
        with self.assertRaises(ValueError):
            app['load_slot'](0)

    def test_linked_save_preserves_both_halves_on_failure(self):
        original=app['save_slot_pair'](2,'Прежний',self.mix,self.eq)
        self.mix[2]['level']=95
        with self.assertRaises(ValueError):
            app['save_slot_pair'](2,'Новый',self.mix,self.eq[:2])
        self.assertEqual(app['load_slot'](2),original)
        replace=Path.replace
        def fail(src,dst):
            if src.name=='eq-3.json':
                raise OSError('test')
            return replace(src,dst)
        with patch.object(Path,'replace',fail), self.assertRaises(OSError):
            app['save_slot_pair'](2,'Новый',self.mix,self.eq)
        self.assertEqual(app['load_slot'](2),original)

    def test_combined_recall_and_device_mismatch(self):
        record=app['save_slot_pair'](0,'Вечер',self.mix,self.eq)
        volumes={key:[Mock() for _ in range(3)] for key in ['output','level','pan']}
        tones=[([Mock() for _ in range(16)],[Mock() for _ in range(16)],Mock(),Mock(),Mock())
               for _ in range(3)]
        band=Mock()
        skip=app['restore_slot'](record,['out0','out1','different'],volumes,tones,band)
        self.assertEqual(skip,[2])
        for key,controls in volumes.items():
            for i in (0,1):
                controls[i].set_value.assert_called_once_with(self.mix[i][key])
            controls[2].set_value.assert_not_called()
        self.assertEqual(band.call_count,3)
        for i,(gains,centers,pad,cut,steep) in enumerate(tones):
            for j in range(16):
                gains[j].set_value.assert_called_once_with(self.eq[i]['eq'][j])
                centers[j].set_value.assert_called_once_with(self.eq[i]['centers'][j])
            pad.set_active.assert_called_once_with(False)
            steep.set_active.assert_called_once_with(True)
            band.assert_any_call(cut,self.eq[i]['range'])


    def test_old_slots_expand_only_in_memory(self):
        old = copy.deepcopy(self.eq)
        for row in old:
            row.update(eq=list(range(10)), centers=[40,70,120,230,480,950,1800,3200,7000,14000])
        app['save_preset']('eq',0,'Старый',old)
        path = app['preset_path']('eq',0)
        raw = path.read_bytes()
        rows = app['load_slot'](0)['parts']['eq']
        self.assertEqual(path.read_bytes(),raw)
        for row in rows:
            self.assertEqual(row['centers'][10:13],[1800,2400,3200])
            self.assertEqual(row['eq'][10:13],[6,0,7])
            self.assertEqual(len(row['eq']),16)
            self.assertEqual([row['eq'][app['bands'].index('eq'+str(i+1))] for i in range(10)],list(range(10)))
            self.assertEqual([row['eq'][app['bands'].index(b)] for b in app['new_bands']],[0]*6)
        rows[0]['eq'][11]=1.2
        rows[1]['centers'][11]=2384.3
        app['save_slot_pair'](0,'Тест',self.mix,rows)
        self.assertEqual(app['load_slot'](0)['parts']['eq'],rows)
        rows[2]['centers']=rows[2]['centers'][:10]
        with self.assertRaises(ValueError):
            app['save_slot_pair'](0,'Ошибка',self.mix,rows)

    def test_all_three_chains_and_live_midpoint(self):
        opts=dict(app['stereo_defaults'](),device='alsa_output.third')
        m=app['mods']([[0]*16]*2,stereo=opts)
        for i in [0,1,5]:
            for side in 'LR':
                eq=[n for n in app['filters'](m[i]) if n['name'].startswith(side+'eq')]
                self.assertEqual(len(eq),16)
                self.assertEqual([n['label'] for n in eq],['bq_lowshelf']+['bq_peaking']*14+['bq_highshelf'])
                self.assertEqual([n['control']['Freq'] for n in eq],app['freqs'])
        new=copy.deepcopy(m)
        for n in app['filters'](new[5]):
            if n['name'][1:]=='eq15':
                n['control']['Gain']=1.1
        props={'dual.audio.version':'5'}
        nodes={'dual_range_rear':{'id':7,'info':{'props':props}}}
        run=Mock(return_value='')
        with patch.dict(app['update_filters'].__globals__,live_nodes=lambda:nodes,run=run):
            with self.assertRaisesRegex(RuntimeError,'10 полос'):
                app['update_filters'](new,m)
            run.assert_not_called()
            props['dual.audio.version']=app['EQ_VERSION']
            app['update_filters'](new,m)
            self.assertEqual(json.loads(run.call_args.args[-1])['params'],['Leq15:Gain',1.1,'Req15:Gain',1.1])


    def test_detect_actual_controls_on_delayed_node_properties(self):
        key='desk_eq'
        props={'dual.audio.version':3}
        node={'id':23,'info':{'props':props}}
        self.assertEqual(app['filter_version'](key,node),'3')
        props.clear()
        self.assertEqual(app['filter_version'](key,node),'')
        node['info']['params']={'Props':[{'params':['Leq16:Gain',0.0,'Req16:Gain',0.0]}]}
        self.assertEqual(app['filter_version'](key,node),app['EQ_VERSION'])
        props['dual.audio.version']='3'
        self.assertEqual(app['filter_version'](key,node),app['EQ_VERSION'])
        self.assertEqual(app['filter_version']('dual_range_b',node),'3')
        m=app['mods']([[0]*16]*2)
        new=copy.deepcopy(m)
        for n in app['filters'](new[0]):
            if n['name'][1:]=='eq16':
                n['control']['Gain']=0.6
        run=Mock(return_value='')
        with patch.dict(app['update_filters'].__globals__,live_nodes=lambda:{key:node},run=run):
            app['update_filters'](new,m)
            self.assertEqual(json.loads(run.call_args.args[-1])['params'],['Leq16:Gain',0.6,'Req16:Gain',0.6])


class Frequency(unittest.TestCase):
    def test_log_range_and_attenuation(self):
        for hz in [20,31.5,80.5,300.1,8000.3,19999.9,20000]:
            self.assertEqual(app['scale_hz'](app['log_hz'](hz)),hz)
            self.assertEqual(app['cutoff_db'](hz,0,0,12),0)
            self.assertAlmostEqual(app['cutoff_db'](hz,0,hz,12),-3.0103,4)
            self.assertAlmostEqual(app['cutoff_db'](hz,hz,0,24),-6.0206,4)
        self.assertAlmostEqual(app['cutoff_db'](160,0,80.5,24),-24.407,2)

    def test_steep_cut_and_bypass(self):
        for slope in [12,24]:
            for limits in [[0,0],[80.5,0],[0,80.5],[72.4,11099.3]]:
                graph=app['range_graph'](limits,slope=slope)
                ports=[link['input'] for link in graph['links']]
                self.assertEqual(len(ports),len(set(ports)))
                for side in 'LR':
                    nodes={n['name']:n['control'] for n in graph['nodes']}
                    for tag,hz in zip(['hp','lp'],limits):
                        key=side+tag
                        self.assertEqual(nodes[key]['Freq'],hz or 80)
                        self.assertEqual(nodes[key],nodes[key+'2'])
                        self.assertEqual(sum(nodes[key+'mix'].values()),1)
                        path=1 if not hz else 2 if slope==12 else 3
                        self.assertEqual(nodes[key+'mix'][f'Gain {path}'],1)
        with self.assertRaises(ValueError):
            app['range_graph']([0,0],slope=48)

    def test_frequency_changes_do_not_alter_delays_or_routes(self):
        tone=[app['freqs'][:] for _ in range(3)]
        for i in range(3):tone[i][1]=73.4+i
        opts=dict(app['stereo_defaults'](),centers=tone,device='alsa_output.third',link_front=True)
        neutral=app['mods']([[0]*16]*2,-202)
        m=app['mods']([[0]*16]*2,-202,stereo=opts)
        for i,chain in enumerate((m[0],m[1],m[5])):
            for side in 'LR':
                self.assertEqual(app['params'](chain)[side+'eq11:Freq'],tone[i][1])
        self.assertEqual(m[2]['args']['combine.props'],neutral[2]['args']['combine.props'])
        self.assertEqual(app['shift'](m),-202)
        self.assertEqual(app['delay_ms'](m[5]),202)

    def test_live_filter_upgrade(self):
        plain=app['mods']([[0]*16]*2)
        opts=app['stereo_defaults']()
        opts['ranges'][0]=[80.5,0]
        low=app['stereo_modules'](plain,opts)
        high=app['stereo_modules'](plain,dict(opts,slopes=[24,12,12]))
        props={'dual.audio.version':'3'}
        nodes={'dual_range_a':{'id':8,'info':{'props':props}}}
        run=Mock(return_value='')
        with patch.dict(app['update_filters'].__globals__,live_nodes=lambda:nodes,run=run):
            app['update_filters'](low,plain)
            self.assertNotIn('hp2:Freq',run.call_args.args[-1])
            with self.assertRaisesRegex(RuntimeError,'Перезапустить звук'):
                app['update_filters'](high,low)
            props['dual.audio.version']='5'
            app['update_filters'](high,plain)
            values=iter(json.loads(run.call_args.args[-1])['params'])
            params=dict(zip(values,values))
            for side in 'LR':
                self.assertEqual(params[side+'hp2:Freq'],80.5)
                self.assertEqual(params[side+'hpmix:Gain 3'],1)
