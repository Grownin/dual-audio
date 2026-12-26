"""Full GTK interface smoke test. Run only with an isolated temporary HOME."""
import json
import os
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
    width=int(os.environ.get("DUAL_SMOKE_WIDTH","440"))
    height=int(os.environ.get("DUAL_SMOKE_HEIGHT","500"))
    small=width<790
    w.set_default_size(width,height)
    old_present(w)
    def check():
        try:
            controls=list(walk(w))
            assert w.get_width() <= width+20 and w.get_height() <= height+30,(w.get_width(),w.get_height())
            assert w.has_css_class('compact')==small,(w.get_width(),w.get_height())
            outer=w.get_child()
            assert isinstance(outer,Gtk.ScrolledWindow)
            book=next(x for x in controls if isinstance(x,Gtk.Notebook))
            assert all(isinstance(book.get_nth_page(i),Gtk.ScrolledWindow) for i in range(book.get_n_pages()))
            mix_page=book.get_nth_page(0).get_child().get_child()
            panel=mix_page.get_first_child()
            assert isinstance(panel,Gtk.FlowBox)
            cards=[panel.get_child_at_index(i) for i in range(3)]
            assert all(c is not None for c in cards)
            viewport=book.get_nth_page(0)
            viewport.allocate(max(220,book.get_width()-4),max(145,book.get_height()-36),-1,None)
            h=viewport.get_hadjustment()
            print('max columns:',panel.get_max_children_per_line(),'mixer horizontal viewport:',h.get_upper(),h.get_page_size(), 'card allocations:',[(c.get_allocation().x,c.get_allocation().y,c.get_width(),c.get_height()) for c in cards],flush=True)
            print('mix rows:',[(type(v).__name__,v.measure(Gtk.Orientation.HORIZONTAL,-1)[:2],v.get_width()) for v in walk(mix_page) if v.get_parent()==mix_page],flush=True)
            if width>=360:
                assert h.get_upper()-h.get_page_size()<=2,('mixer overflows horizontally',width,h.get_upper(),h.get_page_size())
            assert all(c.get_width()>0 for c in cards)
            # No card may extend past its own allocated flow box.
            assert all(c.get_allocation().x+c.get_width()<=panel.get_width()+2 for c in cards)
            if width<700:
                assert cards[2].get_allocation().y>cards[0].get_allocation().y
            if width>=1000:
                assert cards[2].get_allocation().y==cards[0].get_allocation().y
            assert book.page_num(mix_page)==0 and book.get_tab_label(mix_page) is not None
            assert sum(isinstance(x,Gtk.FlowBox) for x in controls)>=3
            # In the narrow viewport, sliders can be reached using the tab scrollbar.
            if small:
                adjust=book.get_nth_page(0).get_vadjustment()
                assert adjust.get_upper()>adjust.get_page_size(),(adjust.get_upper(),adjust.get_page_size())
                adjust.set_value(adjust.get_upper()-adjust.get_page_size())
                assert adjust.get_value()>0
                adjust.set_value(0)
            if os.environ.get('DUAL_SMOKE_STAGE'):
                assert book.get_n_pages()>=7,book.get_n_pages()
            print(f'GTK {width}×{height}: compact={small}, pages={book.get_n_pages()}, every tab scrollable',flush=True)
            numbered=[x for x in controls if isinstance(x,Gtk.Button) and (x.get_label() or '').startswith(('[01]','[02]','[03]','[04]','[05]'))]
            assert len(numbered)==5,[x.get_label() for x in numbered]
            assert any(x.get_label().startswith('[05]') for x in numbered)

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
            for i in (1,2,3):
                book.set_current_page(i)
                sc=book.get_nth_page(i)
                sc.allocate(max(220,book.get_width()-4),max(145,book.get_height()-36),-1,None)
                bands=next(x for x in walk(sc) if isinstance(x,Gtk.FlowBox) and x.get_child_at_index(15))
                assert bands.get_child_at_index(15) is not None
                assert sc.get_hadjustment().get_upper()-sc.get_hadjustment().get_page_size()<=2,('EQ overflows',i)
            print('GTK: source titles, duplicate rejection, explicit apply, verified swap, rollback, original DSP preserved',flush=True)
            result.append(True)
        except Exception as exc:
            import traceback;traceback.print_exc()
            result.append(False)
        finally:w.get_application().quit()
        return False
    GLib.timeout_add(650,check)
Gtk.ApplicationWindow.present=present
a['main']()
sys.exit(0 if result==[True] else 1)
