"""Exercise the actual LADSPA render callback without changing system audio."""
import ctypes as ct
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

SRC=Path(__file__).resolve().parents[1]/'src'
spec=importlib.util.spec_from_file_location('stage',SRC/'stage.py')
stage=importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)
TARGETS=['main','desk','rear']


class Configuration(unittest.TestCase):
    def test_migrate_once(self):
        with tempfile.TemporaryDirectory() as directory:
            d=Path(directory)
            with patch.multiple(stage,CONFIG=d/'stage.json',FRAGMENT=d/'87.conf',LIBRARY=SRC/'stage.c'):
                old=d/'85.conf'
                old.write_text('unchanged')
                s=stage.prepare(TARGETS,-202,202)
                self.assertEqual(stage.times(s),[0,0,204.33236,204.33236,204.62391,204.62391])
                s['speakers'][0]['db']=-4
                stage.persist(s,TARGETS)
                self.assertEqual(stage.prepare(TARGETS,0,0),s)
                self.assertEqual(old.read_text(),'unchanged')
                self.assertEqual(json.loads(stage.FRAGMENT.read_text().split('=',1)[1]),stage.modules(s,TARGETS))
                stage.FRAGMENT.write_text('unrelated')
                with self.assertRaises(ValueError):stage.persist(s,TARGETS)
                self.assertEqual(stage.FRAGMENT.read_text(),'unrelated')
                s['Fast']=True
                self.assertEqual(stage.times(s),[0,0,0,0,.29155,.29155])

    def test_old_file_and_pair_level_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            d=Path(directory)
            with patch.multiple(stage,CONFIG=d/'stage.json',FRAGMENT=d/'87.conf',LIBRARY=SRC/'stage.c'):
                old=stage.defaults(-202,202)
                old['speakers'][2].update(db=2,invert=True)
                original=stage.controls(old)
                del old['pair_db'],old['pair_mute']
                stage.CONFIG.write_text(json.dumps(old))
                s=stage.prepare(TARGETS,0,0)
                self.assertEqual(stage.controls(s),original)
                s['pair_db'][1]=1.5
                s['pair_mute'][2]=True
                stage.persist(s,TARGETS)
                self.assertEqual(stage.prepare(TARGETS,0,0),s)
                ctl=stage.controls(s)
                self.assertAlmostEqual(ctl['Gain2'],-10**(3.5/20))
                self.assertAlmostEqual(ctl['Gain3'],10**(1.5/20))
                self.assertEqual((ctl['Gain4'],ctl['Gain5']),(0,0))
                self.assertEqual(ctl['Gain0'],original['Gain0'])
                self.assertEqual(s['speakers'],old['speakers'])

    def test_pair_limit_preserves_balance(self):
        s=stage.defaults(0,0)
        s['speakers'][2]['db']=9
        s['pair_db'][1]=12
        self.assertEqual(stage.pair_max(s,1),3)
        c=stage.controls(s)
        self.assertLess(c['Gain2'],4)
        self.assertAlmostEqual(c['Gain2']/c['Gain3'],10**(.45))
        for key,value in [('pair_db',[float('nan'),0,0]),('pair_mute',[False,0,True]),
                          ('pair_db',[1,2]),('pair_db',[0,13,0])]:
            with self.assertRaises(ValueError):stage.controls(dict(s,**{key:value}))

    def test_pair_mute_and_restore_live(self):
        s=stage.defaults(0,0)
        s['pair_db'][1]=1.5
        nodes={stage.BUS:{},stage.SINK:{'id':23},'main':{}}
        run=Mock(return_value='')
        panel=stage.Panel(s,lambda:TARGETS,run,lambda:nodes,lambda:nodes,None,None)
        panel.save=Mock()
        panel.update()
        for mute in [True,False]:
            s['pair_mute'][1]=mute
            panel.update()
            v=0 if mute else 10**(1.5/20)
            self.assertEqual(json.loads(run.call_args.args[-1])['params'],['stage:Gain2',v,'stage:Gain3',v])
        self.assertEqual(s['pair_db'],[0,1.5,0])

    def test_speaker_map_sides_and_card_spacing(self):
        rows=stage.defaults(0,0)['speakers']
        rows[0]['cm']=163
        for width,height in ((320,240),(680,285),(1000,370),(1480,650)):
            wide,x,y,scale,points,cards=stage.map_layout(rows,width,height)
            self.assertEqual(wide,width>=680)
            for i,((px,py),(cx,cy,w,h)) in enumerate(zip(points,cards)):
                self.assertEqual(px<x,i%2==0)
                self.assertEqual(py<y,i<4)
                self.assertAlmostEqual(math.hypot(px-x,py-y)/scale,rows[i]['cm'])
                self.assertTrue(0<=cx<cx+w<=width and 0<=cy<cy+h<=height)
                self.assertTrue(cx+w<px if i%2==0 else px<cx)
                for ox,oy,ow,oh in cards[:i]:
                    self.assertTrue(cx+w<=ox or ox+ow<=cx or cy+h<=oy or oy+oh<=cy)

    def test_cabinet_direction_is_visual_only(self):
        s=stage.defaults(-202,202)
        with tempfile.TemporaryDirectory() as directory:
            d=Path(directory)
            with patch.multiple(stage,CONFIG=d/'stage.json',FRAGMENT=d/'87.conf',LIBRARY=SRC/'stage.c'):
                before=stage.modules(s,TARGETS)
                stage.persist(s,TARGETS)
                s['speakers'][3]['aim']=-24
                stage.persist(s,TARGETS)
                self.assertEqual(stage.prepare(TARGETS,0,0)['speakers'][3]['aim'],-24)
                self.assertEqual(stage.modules(s,TARGETS),before)
                s['speakers'][0]['aim']=float('nan')
                with self.assertRaises(ValueError):stage.controls(s)

    def test_channel_map(self):
        s=stage.defaults(0,0)
        bus,fx=(m['args'] for m in stage.modules(s,TARGETS))
        self.assertEqual(fx['filter.graph']['outputs'],['stage:'+p for p in
            ('MainL','MainR','DeskL','DeskR','RearL','RearR')])
        self.assertEqual(fx['playback.props']['audio.position'],stage.CHANNELS)
        for i,r in enumerate(bus['stream.rules']):
            self.assertEqual(r['matches'][0]['node.name'],TARGETS[i])
            props=r['actions']['create-stream']
            self.assertEqual(props['combine.audio.position'],stage.CHANNELS[i*2:i*2+2])
            self.assertEqual(props['audio.position'],['FL','FR'])
        with self.assertRaises(ValueError):stage.modules(s,['x','x','y'])

    def test_internal_bus_has_no_second_master(self):
        bus,fx=(m['args'] for m in stage.modules(stage.defaults(-202,202),TARGETS))
        self.assertEqual(bus['combine.props']['media.name'],bus['media.name'])
        self.assertNotIn(bus['media.name'],('Combine stream',fx['media.name']))
        for key in (bus['combine.props'],bus['stream.props'],fx['playback.props']):
            self.assertIs(key['state.restore-props'],False)
            self.assertIs(key['state.restore-target'],False)
        self.assertNotIn('state.restore-props',fx['capture.props'])
        self.assertEqual(fx['playback.props']['target.object'],stage.BUS)

    def test_desk_send_range_preserves_existing_settings(self):
        s=stage.defaults(0,0)
        for v in (0,8,42,60,100):
            s['Early']=v
            self.assertEqual(stage.controls(s)['Early'],v/100)
            self.assertEqual(stage.controls(s)['Rear'],.22)
        s['Early']=101
        with self.assertRaises(ValueError):stage.controls(s)

    def test_ab_controls_remain_live(self):
        s=stage.defaults(0,0)
        nodes={stage.BUS:{},stage.SINK:{'id':23},'main':{}}
        run=Mock(return_value='')
        panel=stage.Panel(s,lambda:TARGETS,run,lambda:nodes,lambda:nodes,None,None)
        panel.save=Mock()
        panel.describe=Mock()
        panel.choose(True)
        self.assertTrue(s['Spatial'])
        self.assertEqual(run.call_args.args[2],'23')
        s['Width']=135
        panel.update()
        self.assertEqual(json.loads(run.call_args.args[-1])['params'],['stage:Width',1.35])
        panel.choose(False)
        self.assertFalse(s['Spatial'])
        s['Bass']=True
        with self.assertRaises(RuntimeError):panel.choose(True)

    def test_calibration(self):
        s=stage.defaults(-202,202)
        pink=stage.test_audio(s,'pink',3)
        self.assertEqual([i for i in range(6) if any(pink[i::6])],[3])
        phase=stage.test_audio(s,'phase',0)
        for start,sign in [(6000,1),(68000,-1)]:
            left=phase[start*6:(start+100)*6:6]
            self.assertTrue(any(left))
            self.assertEqual(list(left),[sign*x for x in phase[start*6+1:(start+100)*6:6]])
        sync=stage.test_audio(s,'sync',0)
        first=[next(k for k,x in enumerate(sync[j::6]) if x) for j in range(6)]
        self.assertEqual([x-first[0] for x in first],[round(v*48) for v in stage.times(s)])


class ScenePresets(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.state=stage.defaults(-202,202)
        self.state.update(Spatial=True,Width=108,Early=85,Master=-3.3)
        self.state['speakers'][2].update(db=2,aim=18)
        self.state['pair_db'][1]=1.5
        self.bank=stage.SceneBank(self.folder,self.state)

    def test_four_slots_and_permanent_defaults(self):
        self.assertEqual(list(self.bank.slots),['A1','A2','B1','B2'])
        self.assertEqual(self.bank.load('B1'),self.state)
        self.assertEqual(self.bank.load('A1'),dict(self.state,Spatial=False))
        self.assertTrue(self.bank.load('A2')['Fast'])
        self.assertGreater(self.bank.load('B2')['pair_db'][1],1.5)
        self.state['speakers'][2]['db']=3
        self.state['pair_mute'][1]=True
        self.bank.store('B1','Фильм',self.state)
        self.state['speakers'][2]['db']=4
        reopened=stage.SceneBank(self.folder,self.state)
        self.assertEqual(reopened.load('B1')['speakers'][2]['db'],3)
        self.assertTrue(reopened.load('B1')['pair_mute'][1])
        self.assertEqual(reopened.default(True)['speakers'][2]['db'],2)
        self.assertFalse(reopened.default(False)['pair_mute'][1])
        self.assertEqual(reopened.default(True)['speakers'][2]['aim'],18)
        self.assertEqual(reopened.load('A1'),reopened.default(False))
        self.assertEqual(reopened.slots['B1']['name'],'Фильм')
        self.assertEqual(reopened.default(True)['Master'],-3.3)

    def test_invalid_save_leaves_slots_intact(self):
        data=self.bank.path.read_bytes()
        for key,name in [('A2','Чужой режим'),('B3','Нет слота'),('B1',' '),('B1','X'*17)]:
            with self.assertRaises(ValueError):self.bank.store(key,name,self.state)
        self.state['pair_db'][0]=float('nan')
        with self.assertRaises(ValueError):self.bank.store('B1','Неверный',self.state)
        self.assertEqual(data,self.bank.path.read_bytes())

    def panel(self):
        nodes={stage.BUS:{},stage.SINK:{'id':12},'main':{},'desk':{},'rear':{}}
        panel=stage.Panel(self.state,lambda:TARGETS,Mock(return_value=''),
                          lambda:nodes,lambda:nodes,None,None)
        panel.bank=self.bank
        panel.save=Mock()
        panel.describe=Mock()
        panel.sync_widgets=Mock()
        return panel

    def test_independent_modes_recall_and_reset(self):
        panel=self.panel()
        self.state['Width']=116
        panel.choose(False,self.bank.load('A2'))
        self.assertFalse(self.state['Spatial'])
        self.assertTrue(self.state['Fast'])
        self.state['Master']=-11
        panel.choose(True)
        self.assertEqual(self.state['Width'],116)
        self.assertFalse(self.state['Fast'])
        panel.choose(False)
        self.assertEqual(self.state['Master'],-11)
        panel.choose(True,self.bank.default(True))
        self.assertEqual(self.state,self.bank.load('B1'))
        self.assertEqual(panel.sync_widgets.call_count,4)
        self.assertEqual(panel.run.call_count,4)

    def test_failed_load_keeps_widgets_and_state(self):
        panel=self.panel()
        before=self.bank.default(True)
        panel.sinks=lambda:{stage.BUS:{},stage.SINK:{},'main':{}}
        with self.assertRaises(RuntimeError):panel.choose(False,self.bank.load('A2'))
        self.assertEqual(self.state,before)
        panel.run.side_effect=RuntimeError('failure')
        with self.assertRaises(RuntimeError):panel.choose(False,self.bank.load('A1'))
        panel.sync_widgets.assert_not_called()
        self.assertEqual(self.state,before)


class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        so=Path(tmp.name)/'test.so'
        wrapper="""
        #include "stage.c"
        void *make(unsigned rate){Stage *s=create(&plugin,rate);activate(s);return s;}
        void drop(void *s){free(s);}
        void process(void *s,unsigned n,float *a,float *ctl){
            for(int i=0;i<MODE;i++)connect_port(s,i,a+n*i);
            for(int i=MODE;i<PORTS;i++)connect_port(s,i,ctl+i-MODE);
            render(s,n);
        }
        const char *key(int i){return i+MODE<PORTS?names[i+MODE]:NULL;}
        """
        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                        '-I',str(SRC),'-x','c','-','-lm','-o',str(so)],input=wrapper,text=True,check=True)
        cls.lib=ct.CDLL(str(so))
        cls.lib.make.restype=ct.c_void_p
        cls.lib.key.restype=ct.c_char_p
        cls.lib.drop.argtypes=[ct.c_void_p]
        cls.lib.process.argtypes=[ct.c_void_p,ct.c_uint,ct.POINTER(ct.c_float),ct.POINTER(ct.c_float)]

    def start(self,rate=48000,**kwargs):
        self.handle=self.lib.make(rate)
        self.addCleanup(self.lib.drop,self.handle)
        self.s=dict(stage.defaults(0,0),**kwargs)
        for r in self.s['speakers']:r['cm']=100
        self.block([0.]*(rate//10))

    def block(self,left,right=None):
        n=len(left)
        a=(ct.c_float*(8*n))()
        a[:n]=left
        a[n:2*n]=left if right is None else right
        params=stage.controls(self.s)
        keys=[self.lib.key(i).decode() for i in range(len(params))]
        self.assertIsNone(self.lib.key(len(params)))
        ctl=(ct.c_float*len(keys))(*(params[k] for k in keys))
        self.lib.process(self.handle,n,a,ctl)
        return [a[i*n:(i+1)*n] for i in range(2,8)]

    def test_impulse_geometry(self):
        self.start()
        self.s['speakers'][1]['cm']=42
        self.s['speakers'][1]['device_ms']=202
        self.block([0.]*1024)
        self.block([0.]*14000)
        l,r,*_=self.block([.3]+[0.]*12000)
        self.assertEqual(l.index(max(l)),0)
        self.assertEqual(r.index(max(r)),round((.58/343+.202)*48000))

    def test_mono_and_antiphase(self):
        for sign in (1,-1):
            self.start(Spatial=True,Width=140)
            signal=[.4*math.sin(i*.13) for i in range(6000)]
            l,r,*room=self.block(signal,[sign*v for v in signal])
            self.assertEqual(l,[sign*x for x in r])
            self.assertFalse(any(any(x) for x in room))
            self.assertAlmostEqual(max(l),.4*10**(-6/20),places=5)

    def test_lr4_sum(self):
        for rate,fc in [(44100,50),(48000,90),(96000,180)]:
            self.start(rate,Bass=True,Cross=fc)
            l,_,_,_,bass,_=self.block([.5]+[0.]*(rate//4))
            for f in (10,35,fc,120,250,1000,8000,16000):
                w=math.tau*f/rate
                z=sum((a+b)*complex(math.cos(w*i),math.sin(w*i)) for i,(a,b) in enumerate(zip(l,bass)))
                self.assertAlmostEqual(abs(z),.5*10**(-6/20),places=5)
            self.assertTrue(any(bass))

    def test_ab_and_matching(self):
        self.start(Width=140,Rear=40)
        a=[.2]*4096
        self.s['Spatial']=True
        front=self.block(a,[0.]*len(a))[0]
        self.assertAlmostEqual(front[0],.2*10**(-6/20),places=6)
        self.assertLess(max(abs(x-y) for x,y in zip(front,front[1:])),.0001)
        self.assertGreater(front[2400],front[1000])
        left=[.3*math.sin(i*.13) for i in range(96000)]
        right=[.28*math.sin(i*.07) for i in range(len(left))]
        output=self.block(left,right)
        def energy(row):return sum(x*x for x in row[-12000:])
        self.assertTrue(all(energy(row)>0.1 for row in output))
        ratio=sum(map(energy,output))/(energy(left)+energy(right))
        self.assertLess(abs(10*math.log10(ratio)+6),.1)

    def test_hot_and_nonfinite(self):
        self.start(Spatial=True,Bass=True,Master=0,Rear=100)
        for r in self.s['speakers']:r['db']=9
        output=self.block([math.inf,math.nan,-math.inf,12,-12]*4000,[-10,0,5,9,16]*4000)
        self.assertTrue(all(math.isfinite(x) and abs(x)<=.89126 for row in output for x in row))
        self.assertGreater(max(map(max,output)),.89)

    def test_desk_adjustment_in_spatial(self):
        left=[.2*math.sin(i*.13) for i in range(20000)]
        right=[.2*math.sin(i*.07) for i in range(len(left))]
        powers=[]
        for gain in (0,1.5):
            self.start(Spatial=True,Early=85,Depth=60,Rear=88,Focus=50,Master=-3.3)
            self.s['speakers'][2]['db']=2
            self.s['pair_db'][1]=gain
            out=self.block(left,right)
            powers.append([sum(x*x for x in row[-4000:]) for row in out])
        for i,(before,after) in enumerate(zip(*powers)):
            self.assertAlmostEqual(10*math.log10(after/before),1.5 if i in (2,3) else 0,places=3)

    def test_game_route(self):
        self.start(Fast=True)
        l,r,dl,dr,*_=self.block([.25]+[0.]*99)
        self.assertFalse(any(l+r))
        self.assertGreater(dl[0],.1)
        self.assertEqual(dl,dr)
