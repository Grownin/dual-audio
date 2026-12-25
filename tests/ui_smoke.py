"""Full GTK interface smoke test. Run only with an isolated temporary HOME."""
import json
import runpy
import sys
from pathlib import Path
import gi
gi.require_version('Gtk','4.0')
from gi.repository import Gtk,GLib
home=Path.home()
assert home.name=='isolated-home',home
a=runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/dual-audio'))
g=a['main'].__globals__
blue='alsa_output.fixture.desk';green='bluez_output.fixture.rear';shan='alsa_output.fixture.hdmi'
g['devices'][:]=[blue,shan]
opts=dict(a['stereo_defaults'](),device=green,delay=30,level=25,eq=[1]*16)
a['path'].parent.mkdir(parents=True)
a['save_modules'](a['mods']([[1]*16,[2]*16],15,False,stereo=opts))
original=a['settings']()
def volume(ch=('front-left','front-right')):return {k:{'value':32768} for k in ch}
def sink(desc,ch=('front-left','front-right')):
    return {'description':desc,'volume':volume(ch),'state':'RUNNING','mute':False,'channel_map':','.join(ch)}
def sinks():
    targets=a['route_targets'](a['settings']())
    result={blue:sink('USB desk'),green:sink('Bluetooth rear'),shan:sink('HDMI main')}
    for name in a['pairs']+a['stereo_keys'][:2]+['dual_stereo','dual_stage','dual_stage_bus']+([a['stereo_keys'][2]] if targets[2] else []):
        result[name]=sink(name)
    return result
restarts=[0];fail_restart=[None]
def nodes():
    targets=a['route_targets'](a['settings']())
    def node(target=None,version='6',position=None):
        p={'dual.audio.version':version}
        if target:p['target.object']=target
        if position:p['combine.audio.position']=json.dumps(position)
        return {'id':1,'info':{'props':p}}
    out={p:node(version='5' if p in a['stereo_keys'][:2] else '6') for p in sinks()}
    for name,target in zip(a['pairs']+[a['stereo_keys'][2]],targets):
        if target:out[name+'_output']=node(target)
    out['dual_stage_output']=node('dual_stage_bus')
    for target,ch in zip([targets[1],targets[0],targets[2]],[['FL','FR'],['SL','SR'],['RL','RR']]):
        if target:out['output.dual_stage_bus_'+target]=node(target,position=ch)
    if restarts[0]==fail_restart[0]:out['desk_eq_output']=node('incorrect')
    return out
def run(*args):
    if args[:2]==('pactl','get-default-sink'):return 'dual_stereo'
    if args[:2]==('pw-cli','set-param'):return ''
    if args[:3]==('systemctl','--user','restart'):
        restarts[0]+=1
        return ''
    raise AssertionError(f'Unexpected real command: {args}')
g.update(sinks=sinks,live_nodes=nodes,run=run)
def walk(w):
    yield w
    child=w.get_first_child()
    while child:
        yield from walk(child);child=child.get_next_sibling()
result=[]
old_present=Gtk.ApplicationWindow.present
def present(w):
    old_present(w)
    def check():
        try:
            controls=list(walk(w))
            picks=[x for x in controls if isinstance(x,Gtk.DropDown) and (x.get_tooltip_text() or '').startswith('Выход: ')]
            assert len(picks)==3,len(picks)
            assert [p.get_selected_item().get_string() for p in picks]==['USB desk','HDMI main','Bluetooth rear']
            button=next(x for x in controls if isinstance(x,Gtk.Button) and x.get_label()=='Применить выходы · перезапуск')
            assert not button.get_sensitive()
            def choose(p,name):
                m=p.get_model()
                p.set_selected(next(i for i in range(m.get_n_items()) if m.get_string(i)==name))
            choose(picks[0],'HDMI main')
            assert not button.get_sensitive()
            choose(picks[1],'USB desk')
            assert button.get_sensitive()
            assert restarts[0]==0
            button.emit('clicked')
            assert restarts[0]==1,restarts
            assert a['route_targets'](a['settings']())==[shan,blue,green]
            assert not button.get_sensitive()
            assert json.loads(a['device_file'].read_text())==[shan,blue]
            # Simulate a failed actual route confirmation and verify rollback.
            choose(picks[0],'USB desk');choose(picks[1],'HDMI main')
            fail_restart[0]=2
            button.emit('clicked')
            assert restarts[0]==3,restarts
            assert a['route_targets'](a['settings']())==[shan,blue,green]
            for name in a['pairs']+[a['stereo_keys'][2]]:
                assert a['params'](a['filter_modules'](original)[name])==a['params'](a['filter_modules'](a['settings']())[name])
            print('GTK: source titles, duplicate rejection, explicit apply, verified swap, rollback, original DSP preserved',flush=True)
            result.append(True)
        except Exception as exc:
            import traceback;traceback.print_exc()
            result.append(False)
        finally:w.get_application().quit()
        return False
    GLib.idle_add(check)
Gtk.ApplicationWindow.present=present
a['main']()
sys.exit(0 if result==[True] else 1)
