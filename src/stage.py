"""Independent stereo renderer. Legacy audio graphs and mixer presets remain independent."""
import array
from copy import deepcopy
import json
import math
from pathlib import Path
import random
import subprocess
import tempfile

APP = Path.home()/'.local/share/dual-audio'
LIBRARY = APP/'dualstage.so'
CONFIG = Path.home()/'.config/dual-audio/stage.json'
FRAGMENT = Path.home()/'.config/pipewire/pipewire.conf.d/87-dual-stage.conf'
SINK = 'dual_stage'
BUS = 'dual_stage_bus'
CHANNELS = ['FL','FR','SL','SR','RL','RR']
PULSE_MAP = 'front-left,front-right,side-left,side-right,rear-left,rear-right'
PAIRS = ['MAIN','DESK','REAR']
TUNING = {
    # label, lower, upper, initial, step
    'Width': ('Ширина, %',0,150,106,1),
    'Depth': ('Глубина, %',0,100,42,1),
    'Rear': ('Тыл, %',0,100,22,1),
    'Early': ('Стол, %',0,100,8,1),
    'Focus': ('Фокус центра, %',0,100,75,1),
    'Diffuse': ('Рассеивание, %',0,100,86,1),
    'LateMs': ('Тыл, мс',0,30,16,0.1),
    'Highpass': ('Тыл от, Гц',80,500,160,1),
    'Lowpass': ('Тыл до, Гц',2000,18000,7500,50),
    'Master': ('Общий, дБ',-36,0,-6,0.1),
    'Cross': ('Раздел, Гц',50,180,90,1),
}
LIMITS = {'cm':(10,800),'angle':(-180,180),'device_ms':(0,1000),'db':(-36,9)}

def defaults(offset, rear_delay):
    """Seed electronics once. The saved delays may also contain a manual acoustic trim."""
    hardware = [max(0,offset),max(0,-offset),rear_delay]
    state = {k:v[3] for k,v in TUNING.items()}
    state.update(version=1, Spatial=False, Fast=False, Bass=False, speakers=[])
    for i,(cm,angle) in enumerate([(150,30),(70,28),(60,125)]):
        for side in (-1,1):
            state['speakers'].append(dict(cm=cm,angle=side*angle,device_ms=hardware[i],db=0,invert=False))
    return with_pair_levels(state)

def with_pair_levels(state):
    # Version 1 files only had per-speaker calibration. New faders start flat.
    if isinstance(state,dict):
        state.setdefault('pair_db',[0.0]*3)
        state.setdefault('pair_mute',[False]*3)
    return state

def pair_max(state,index):
    # LADSPA Gain ports allow ±4. Keep both channels below that limit together.
    loudest=max(r['db'] for r in state['speakers'][2*index:2*index+2])
    return round(12.0-max(0,loudest),2)

def validate(state):
    def in_range(value,bounds):
        return type(value) in (int,float) and bounds[0]<=value<=bounds[1]
    if not isinstance(state,dict) or state.get('version')!=1:
        raise ValueError('Неизвестный формат stage.json')
    if not all(in_range(state.get(k),spec[1:3]) for k,spec in TUNING.items()):
        raise ValueError('Проверь параметры сцены.')
    if not all(type(state.get(k)) is bool for k in ('Spatial','Fast','Bass')):
        raise ValueError('Проверь режим сцены.')
    for key,valid in [('pair_db',lambda v:in_range(v,(-36,12))),
                      ('pair_mute',lambda v:type(v) is bool)]:
        values=state.get(key)
        if not isinstance(values,list) or len(values)!=3 or not all(map(valid,values)):
            raise ValueError('Проверь громкость трёх пар.')
    rows=state.get('speakers')
    if not isinstance(rows,list) or len(rows)!=6:
        raise ValueError('Нужна геометрия шести колонок.')
    for r in rows:
        if (not isinstance(r,dict) or type(r.get('invert')) is not bool
            or not in_range(r.get('aim',0),(-180,180))
            or not all(in_range(r.get(k),b) for k,b in LIMITS.items())):
            raise ValueError('Проверь геометрию и уровни каналов.')

def times(state):
    rows=state['speakers']
    start=2 if state['Fast'] else 0
    active=rows[start:]
    common=min(r['device_ms'] for r in active)
    far=max(r['cm'] for r in active)
    return [0.]*start+[round(r['device_ms']-common+(far-r['cm'])*10/343,5) for r in active]

def controls(state):
    validate(with_pair_levels(state))
    ctl={k:float(state[k]) for k in ('Spatial','Fast','Bass','Cross','LateMs','Highpass','Lowpass')}
    for k in ('Width','Depth','Rear','Focus','Early','Diffuse'):
        ctl[k]=state[k]/100
    ctl['Master']=10**(state['Master']/20)
    for i,(delay,row) in enumerate(zip(times(state),state['speakers'])):
        ctl[f'Time{i}']=delay
        pair=i//2
        trim=min(state['pair_db'][pair],pair_max(state,pair))
        gain=10**((row['db']+trim)/20)
        ctl[f'Gain{i}']=0.0 if state['pair_mute'][pair] else (-gain if row['invert'] else gain)
    return ctl

def graph(state):
    return {'nodes':[dict(type='ladspa',plugin=str(LIBRARY),label='dualstage',name='stage',
                          control=controls(state))],
            'inputs':['stage:Left','stage:Right'],
            'outputs':['stage:'+pair.title()+side for pair in PAIRS for side in 'LR']}

def modules(state, targets):
    if len(targets)!=3 or len(set(filter(None,targets)))!=sum(bool(k) for k in targets):
        raise ValueError('Для каждой пары нужен отдельный выход.')
    rules=[]
    for i,name in enumerate(targets):
        if not name:continue
        if name in (SINK,BUS) or not isinstance(name,str) or name.startswith('~'):
            raise ValueError('Недопустимое назначение выхода.')
        props={'audio.position':['FL','FR'],'combine.audio.position':CHANNELS[i*2:i*2+2]}
        rules.append({'matches':[{'media.class':'Audio/Sink','node.name':name}],
                      'actions':{'create-stream':props}})
    # WirePlumber keys virtual sink volume by media.name. The default "Combine
    # stream" would apply a saved master level a second time inside the stage.
    internal={'state.restore-props':False,'state.restore-target':False}
    common={**internal,'stream.dont-remix':True,'node.dont-move':True,'node.dont-fallback':True}
    bus={'combine.mode':'sink','node.name':BUS,'node.description':'Dual Audio · BUS 6ch (служебный)',
         'media.name':'Dual Audio · Stage Bus','combine.latency-compensate':False,
         'combine.props':{**internal,'media.name':'Dual Audio · Stage Bus',
                          'audio.position':CHANNELS,'priority.session':1,'node.virtual':True},
         'stream.props':common,'stream.rules':rules}
    stage={'node.description':'Dual Audio · Reference / Spatial','media.name':'Dual Audio · Stage',
           'filter.graph':graph(state),
           'capture.props':{'media.class':'Audio/Sink','node.name':SINK,
                            'node.description':'Dual Audio · Reference / Spatial',
                            'audio.channels':2,'audio.position':['FL','FR'],
                            'priority.session':2,'node.virtual':True,'dual.stage.version':'1'},
           'playback.props':dict(common,**{'node.name':SINK+'_output','target.object':BUS,
                                          'audio.channels':6,'audio.position':CHANNELS,
                                          'node.passive':True,'node.linger':True})}
    return [dict(name='libpipewire-module-'+name,args=args,flags=['nofail'])
            for name,args in [('combine-stream',bus),('filter-chain',stage)]]

def write(path,text):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists() and path.read_text()==text:return
    with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,delete=False,encoding='utf-8') as f:
        tmp=Path(f.name)
        try:
            f.write(text)
            f.close()
            tmp.replace(path)
        finally:tmp.unlink(missing_ok=True)

HEADER='# Dual Audio Stage v1\ncontext.modules = '
def persist(state,targets):
    if FRAGMENT.exists() and not FRAGMENT.read_text().startswith(HEADER):
        raise ValueError('Файл 87-dual-stage.conf занят другой конфигурацией.')
    data=modules(state,targets)
    write(CONFIG,json.dumps(state,ensure_ascii=False,indent=2)+'\n')
    write(FRAGMENT,HEADER+json.dumps(data,ensure_ascii=False,indent=2)+'\n')

def prepare(targets,offset,rear):
    if not LIBRARY.is_file():raise RuntimeError('Не найден dualstage.so')
    state=json.loads(CONFIG.read_text()) if CONFIG.exists() else defaults(offset,rear)
    with_pair_levels(state)
    persist(state,targets)
    return state

def send(run,live,ctl):
    node=live.get(SINK)
    if node is None or BUS not in live:raise RuntimeError('Нажми «Перезапустить звук» один раз для загрузки сцены.')
    args=[x for key,value in ctl.items() for x in ('stage:'+key,float(value))]
    msg=run('pw-cli','set-param',str(node['id']),'Props',json.dumps({'params':args}))
    if 'error' in msg.lower():raise RuntimeError(msg[:180])

def test_audio(state,kind,which):
    """Produce a quiet six-channel calibration signal on the control thread."""
    rate=48000
    ctl=controls(state)
    rng=random.Random(37)
    delay=[round(v*rate/1000) for v in times(state)]
    signs=[ctl[f'Gain{i}']*ctl['Master'] for i in range(6)]
    if kind=='pink':
        events=[(.1,[which],1)]
        length=1.5
    elif kind=='phase':
        events=[(.1,[2*which,2*which+1],1),(1.35,[2*which,2*which+1],-1)]
        length=2.6
    elif kind=='sync':
        events=[(.1+.7*i,list(range(2 if state['Fast'] else 0,6)),1) for i in range(5)]
        length=3.2
    else:raise ValueError(kind)
    data=array.array('h',[0])*((int(length*rate)+max(delay))*6)
    for when,channels,phase in events:
        a=b=c=0.
        duration=int(rate*({'sync':.04,'phase':.9,'pink':1.25}[kind]))
        for sample in range(duration):
            if kind=='sync':
                value=1450*math.sin(math.tau*900*sample/rate)*math.exp(-sample/250)
            else:
                white=rng.uniform(-1,1)
                a=.99765*a+.099046*white
                b=.963*b+.2965164*white
                c=.57*c+1.0526913*white
                value=440*(a+b+c+.1848*white)*min(1,sample/900,(duration-sample)/900)
            for ch in channels:
                amp=value*signs[ch]*(phase if ch%2 else 1)
                data[(int(when*rate)+sample+delay[ch])*6+ch]=int(max(-3000,min(3000,amp)))
    return data

def play_test(state,kind,which):
    samples=test_audio(state,kind,which)
    with tempfile.TemporaryFile() as audio:
        audio.write(samples.tobytes())
        audio.seek(0)
        return subprocess.Popen(['paplay','--raw','--no-remix','--channels=6','--rate=48000',
                                 '--format=s16ne','--device='+BUS,'--channel-map='+PULSE_MAP],stdin=audio)


def map_layout(rows,w,h):
    """Top-down positions, with separate label columns so L/R never obscure each other."""
    wide=w>=660 and h>=260
    card_w,card_h=(min(218,w*.23),min(74,h*.21)) if wide else (min(88,w*.26),38)
    inset=16 if wide else 6
    xy=[(r['cm']*math.sin(math.radians(r['angle'])),
         -r['cm']*math.cos(math.radians(r['angle']))) for r in rows]
    xlim=max(abs(x) for x,y in xy)
    top=min(0,min(y for x,y in xy))
    bottom=max(0,max(y for x,y in xy))
    pad=40 if wide else 23
    scale=max(.01,min((w/2-card_w-inset-pad)/max(1,xlim),(h-2*pad)/max(1,bottom-top)))
    cx,cy=w/2,h/2-(top+bottom)*scale/2
    points=[(cx+x*scale,cy+y*scale) for x,y in xy]
    cards=[None]*6
    for side in (0,1):
        order=sorted(range(side,6,2),key=lambda i:points[i][1])
        for j,i in enumerate(order):
            x=inset if side==0 else w-inset-card_w
            y=inset+j*(h-2*inset-card_h)/2
            cards[i]=(x,y,card_w,card_h)
    return wide,cx,cy,scale,points,cards

def paint_map(ctx,w,h,rows,names,fg,selected=None):
    wide,cx,cy,scale,points,cards=map_layout(rows,w,h)
    dark=sum(fg)>1.5
    colors=('a6c8ff','7be1cc','ffc37e') if dark else ('194b96','006550','924715')
    palette=[tuple(c/255 for c in bytes.fromhex(hx)) for hx in colors]
    def ink(color,alpha=1):ctx.set_source_rgba(*color,alpha)
    def line(x,y,x2,y2,width=1):
        ctx.set_line_width(width);ctx.move_to(x,y);ctx.line_to(x2,y2);ctx.stroke()
    def text(x,y,t,size,weight=0,center=False):
        ctx.select_font_face('monospace',0,weight);ctx.set_font_size(size)
        if center:x-=ctx.text_extents(t).x_advance/2
        ctx.move_to(x,y);ctx.show_text(t);ctx.new_path()
    def dot(x,y,r,fill=True):
        ctx.arc(x,y,r,0,math.tau)
        if fill:ctx.fill()
        else:ctx.stroke()
    ctx.save()
    ink(fg,.024);ctx.paint()
    edge=cards[0][0]+cards[0][2]+6
    ctx.save()
    ctx.rectangle(edge,0,w-2*edge,h);ctx.clip()
    ink(fg,.13)
    step=next((cm for cm in (10,20,25,50,100,200,400,800) if cm*scale>=40),800)
    r=step*scale
    while r<math.hypot(w,h) and r<=800*scale:
        ctx.set_line_width(1);dot(cx,cy,r,False);r+=step*scale
    ctx.set_dash([3,5]);line(cx,0,cx,h);line(edge,cy,w-edge,cy);ctx.set_dash([])
    if wide:
        ink(fg,.7);text(cx,21,'ВПЕРЁД',12,1,True)
        ink(fg,.55);text(cx,h-12,'ТЫЛ',11,1,True)
    ctx.restore()
    for i,(x,y) in enumerate(points):
        left,up,cw,ch=cards[i]
        ax=left+cw if i%2==0 else left
        ay=up+ch/2
        color=palette[i//2]
        ink(color,.67 if i==selected else .37)
        ctx.move_to(ax,ay);ctx.line_to(ax+(12 if i%2==0 else -12),ay);ctx.line_to(x,y)
        ctx.set_line_width(1.3);ctx.stroke()
        ink(color,.15 if i==selected else .05)
        ctx.rectangle(left,up,cw,ch);ctx.fill()
        ink(color,1 if i==selected else .38)
        ctx.set_line_width(1.6 if i==selected else 1)
        ctx.rectangle(left+.5,up+.5,cw-1,ch-1);ctx.stroke()
        ink(color)
        ctx.rectangle(left,up,3,ch);ctx.fill()
        letter='LR'[i%2]
        name=names[i//2]
        r=rows[i]
        if wide:
            text(left+cw*.13,ay+10,letter,30,1,True)
            ink(color,.45);line(left+cw*.255,up+8,left+cw*.255,up+ch-8)
            start=left+cw*.31
            ink(color);text(start,ay-12,PAIRS[i//2]+' / '+('ЛЕВАЯ' if not i%2 else 'ПРАВАЯ'),11,1)
            ink(fg);text(start,ay+5,name,15,1)
            ink(fg,.79);text(start,ay+21,f"{r['cm']:g} см  {r['angle']:+g}°",12)
        else:
            text(left+13,ay+6,letter,17,1,True)
            ink(fg);text(left+26,ay-1,name,10,1)
            ink(fg,.75);text(left+26,ay+12,PAIRS[i//2],10)
    # Each cabinet faces down its local +Y axis. Zero rotation aims at the listener.
    for i in sorted(range(6),key=lambda j:j==selected):
        x,y=points[i];r=rows[i];color=palette[i//2]
        ctx.save()
        ctx.translate(x,y)
        angle=math.radians(r['angle']+r.get('aim',0))
        ctx.rotate(angle)
        u=1 if wide else .62
        ctx.scale(u,u)
        length=min(51,max(25,math.hypot(cx-x,cy-y)/u-19))
        if abs(math.cos(angle))>.01:
            room=h-y if math.cos(angle)>0 else y
            length=min(length,(room-4)/(u*abs(math.cos(angle))))
        if i==selected:
            ink(color,.28);ctx.set_line_width(1.5);dot(0,0,21,False)
        ink(color,.12)
        ctx.move_to(-10,9);ctx.line_to(-21,length);ctx.line_to(21,length)
        ctx.line_to(10,9);ctx.close_path();ctx.fill()
        ink(color)
        ctx.rectangle(-14,-10,28,18);ctx.fill()
        ink((.06,.10,.14) if dark else (1,1,1))
        ctx.save()
        if math.cos(angle)<0:ctx.rotate(math.pi)
        text(0,3,'LR'[i%2],12,1,True)
        ctx.restore()
        ink(color);line(-14,11,14,11,2)
        line(0,14,0,length-5,2.4)
        ctx.move_to(-5,length-8);ctx.line_to(0,length);ctx.line_to(5,length-8);ctx.close_path();ctx.fill()
        ctx.restore()
    ctx.save();ctx.translate(cx,cy)
    if not wide:ctx.scale(.66,.66)
    ink(fg);dot(0,0,8)
    ctx.set_line_width(2);ctx.arc(0,0,12,math.pi,math.tau);ctx.stroke()
    for x in (-14,10):ctx.rectangle(x,-2,4,9);ctx.fill()
    ctx.move_to(-4,-16);ctx.line_to(0,-22);ctx.line_to(4,-16);ctx.close_path();ctx.fill()
    if wide:text(0,25,'ВЫ',11,1,True)
    ctx.restore()
    ctx.restore()
    return points,cards


SLOT_KEYS=('A1','A2','B1','B2')
MODE_CLASSES=('reference-tone','spatial-tone')

class SceneBank:
    """Keep a permanent baseline separate from four user-editable snapshots."""
    def __init__(self,folder,initial):
        self.folder=folder
        self.path=folder/'slots.json'
        pin=folder/'default.json'
        if not pin.exists():
            validate(initial)
            write(pin,json.dumps(initial,ensure_ascii=False,indent=2)+'\n')
        self.base=json.loads(pin.read_text())
        validate(self.base)
        if not self.path.exists():
            slots={}
            for key in SLOT_KEYS:
                state=self.default(key.startswith('B'))
                title='Базовый'
                if key=='A2':
                    title='У стола'
                    state.update(Fast=True,Bass=False,Master=min(state['Master'],-6))
                elif key=='B2':
                    title='Кино'
                    state.update(Fast=False,Early=max(state['Early'],95))
                    state['pair_db'][1]=min(pair_max(state,1),state['pair_db'][1]+1)
                    state['pair_db'][2]=max(-36,state['pair_db'][2]-1)
                slots[key]=dict(name=title,state=state)
            self.write_slots(slots)
        self.slots=json.loads(self.path.read_text())
        for key in SLOT_KEYS:
            item=self.slots[key]
            validate(item['state'])
            if item['state']['Spatial']!=key.startswith('B') or not isinstance(item['name'],str):
                raise ValueError('Повреждён слот '+key)

    def write_slots(self,slots):
        write(self.path,json.dumps(slots,ensure_ascii=False,indent=2)+'\n')

    def default(self,spatial):
        return dict(deepcopy(self.base),Spatial=spatial)

    def load(self,key):
        return deepcopy(self.slots[key]['state'])

    def store(self,key,name,state):
        validate(state)
        if key not in SLOT_KEYS or key.startswith('B')!=state['Spatial']:
            raise ValueError('Выбери слот текущего режима.')
        name=name.strip()
        if not 1<=len(name)<=16 or not name.isprintable():
            raise ValueError('Введи имя длиной от 1 до 16 символов.')
        updated={**self.slots,key:dict(name=name,state=deepcopy(state))}
        self.write_slots(updated)
        self.slots=updated

    def remember(self,state):
        validate(state)
        key='B' if state['Spatial'] else 'A'
        write(self.folder/(key+'-last.json'),json.dumps(state,ensure_ascii=False,indent=2)+'\n')

    def previous(self,spatial):
        p=self.folder/('B-last.json' if spatial else 'A-last.json')
        if not p.exists():return self.default(spatial)
        result=json.loads(p.read_text())
        validate(result)
        if result['Spatial']!=spatial:raise ValueError('Неверный режим сцены.')
        return result


class Panel:
    """GTK control plane. The continuously running signal path lives in stage.c."""
    def __init__(self, state, targets, run, live, sinks, status, guard):
        self.state=with_pair_levels(state)
        self.targets=targets
        self.run=run
        self.live=live
        self.sinks=sinks
        self.status=status
        self.guard=guard
        self.pending=0
        self.player=None
        self.last=None
        self.last_id=None
        self.loading=False
        self.bank=None
        self.sync_widgets=None

    def save(self):
        persist(self.state,self.targets())

    def update(self,force=False):
        self.save()
        data=controls(self.state)
        nodes=self.live()
        identity=nodes.get(SINK,{}).get('info',{}).get('props',{}).get('object.serial')
        if identity!=self.last_id or self.last is None or force:
            delta=data
        else:
            delta={k:v for k,v in data.items() if self.last.get(k)!=v}
        if delta:
            send(self.run,nodes,delta)
            self.last=data
            self.last_id=identity

    def check(self, state):
        available=self.sinks()
        if SINK not in available or BUS not in available:
            raise RuntimeError('Для загрузки сцены один раз нажми «Перезапустить звук».')
        main,desk,rear=self.targets()
        if (desk if state['Fast'] else main) not in available:
            raise RuntimeError('Фронт отключён. Проверь выход или выбери другой фронт на вкладке «Сцена».')
        if state['Bass'] and rear not in available:
            raise RuntimeError('REAR недоступен. Отключи перенос баса, чтобы сохранить НЧ на фронте.')
        return available

    def choose(self,spatial,snapshot=None):
        previous=deepcopy(self.state)
        switch=previous['Spatial']!=spatial
        if snapshot is not None:
            candidate=deepcopy(snapshot)
        elif switch and self.bank:
            candidate=self.bank.previous(spatial)
        else:candidate=dict(previous,Spatial=spatial)
        validate(candidate)
        if candidate['Spatial']!=spatial:raise ValueError('Несовместимый режим сцены.')
        available=self.check(candidate)
        if self.bank and switch:self.bank.remember(previous)
        if self.pending:
            from gi.repository import GLib
            GLib.source_remove(self.pending)
            self.pending=0
        # Widget callbacks hold the original dictionary. Only replace its contents.
        self.state.clear()
        self.state.update(candidate)
        try:self.update(True)
        except Exception:
            self.state.clear()
            self.state.update(previous)
            self.save()
            raise
        if self.sync_widgets:self.sync_widgets()
        self.describe()
        return available

    def build_presets(self,Gtk,box,label,button,row,select,book):
        from gi.repository import Pango
        bank=SceneBank(CONFIG.parent/'scene-presets',self.state)
        self.mode_tabs=[book.get_tab_label(tab) for tab in (self.tab,self.geometry)]
        label(row,'СЦЕНА',True)
        group=Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,homogeneous=True,
                          min_children_per_line=1,max_children_per_line=len(SLOT_KEYS),
                          row_spacing=5,column_spacing=5)
        group.set_hexpand(True);group.set_activate_on_single_click(False);row.append(group)
        self.slot_buttons={}
        def activate(key):
            state=bank.load(key)
            select(state['Spatial'],state)
            self.status.set_text(key+'  /  '+bank.slots[key]['name'])
        for key in SLOT_KEYS:
            b=button(group,'',lambda k=key:activate(k))
            b.add_css_class(MODE_CLASSES[int(key.startswith('B'))])
            b.get_child().set_ellipsize(Pango.EllipsizeMode.END)
            self.slot_buttons[key]=b
        save=Gtk.MenuButton(label='Сохранить…');row.append(save)
        pop=Gtk.Popover();save.set_popover(pop)
        form=box(False,6);pop.set_child(form)
        for edge in ('start','end','top','bottom'):getattr(form,'set_margin_'+edge)(10)
        title=label(form,'',True)
        pick=Gtk.DropDown.new_from_strings(['','']);form.append(pick)
        name=Gtk.Entry(max_length=16,placeholder_text='Имя пресета');form.append(name)
        def slot():
            idx=pick.get_selected()
            if idx>1:return None
            return ('B' if self.state['Spatial'] else 'A')+str(idx+1)
        def commit():
            key=slot()
            if not key:return
            bank.store(key,name.get_text(),self.state)
            pop.popdown()
            self.mark_presets()
            self.status.set_text('Сохранено  /  '+key+'  /  '+bank.slots[key]['name'])
        confirm=button(form,'Записать',commit)
        def edit(*_):
            key=slot()
            if not key:return
            name.set_text(bank.slots[key]['name'])
            confirm.set_label('Перезаписать '+key)
        def prepare(*_):
            if not pop.get_visible():return
            spatial=self.state['Spatial']
            title.set_text('B  /  Spatial Stereo' if spatial else 'A  /  Reference Stereo')
            keys=SLOT_KEYS[2:] if spatial else SLOT_KEYS[:2]
            pick.set_model(Gtk.StringList.new([key+'   '+bank.slots[key]['name'] for key in keys]))
            pick.set_selected(0);edit()
        pick.connect('notify::selected',edit)
        pop.connect('notify::visible',prepare)
        def restore():
            mode=self.state['Spatial']
            select(mode,bank.default(mode))
            self.status.set_text('Исходные настройки восстановлены. Сохранённые слоты не изменились.')
        reset=button(row,'Сброс к исходным',restore)
        reset.set_tooltip_text('Вернуть исходные уровни, эффекты и геометрию текущего режима')
        self.bank=bank
        self.mark_presets()

    def mark_presets(self):
        if not self.bank:return
        for key,b in self.slot_buttons.items():
            item=self.bank.slots[key]
            caption=key+'  '+item['name']
            if b.get_label()!=caption:
                b.set_label(caption)
                b.set_tooltip_text(('Spatial' if key.startswith('B') else 'Reference')+'  /  '+caption)
            if item['state']==self.state:b.add_css_class('selected')
            else:b.remove_css_class('selected')
        idx=int(self.state['Spatial'])
        for tab in self.mode_tabs:
            tab.remove_css_class(MODE_CLASSES[1-idx])
            tab.add_css_class(MODE_CLASSES[idx])

    def describe(self):
        self.mark_presets()
        s=self.state
        self.mode.set_text('B  /  SPATIAL' if s['Spatial'] else 'A  /  REFERENCE')
        if s['Fast']:
            caption='DESK — фронт   /   MAIN выключены   /   без общей задержки'
        else:
            caption='MAIN — фронт   /   DESK — ранние отражения в B'
        self.fast_info.set_text(caption)
        self.bass_info.set_text('LR4  /  низ на REAR, верх на фронте' if s['Bass'] else 'Весь бас на фронте')
        self.knobs['Cross'].set_sensitive(s['Bass'])
        self.knobs['Early'].set_sensitive(not s['Fast'])
        delays=times(s)
        for i,lab in enumerate(self.times):
            lab.set_text('—' if s['Fast'] and i<2 else f'{delays[i]:.2f}')
        angles=[r['angle'] for r in s['speakers']]
        def aperture(j):return abs((angles[j+1]-angles[j]+180)%360-180)
        self.guide.set_text('   /   '.join(f'{p}  {aperture(j):g}°'
            for p,j in zip(PAIRS,(0,2,4)))+'   ·   углы раскрытия')
        self.diagram.queue_draw()
        self.large_map.queue_draw()

    def flush(self):
        from gi.repository import GLib
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending=0
            self.update()

    def queue(self):
        from gi.repository import GLib
        def tick():
            self.pending=0
            self.guard(self.update)
            return False
        self.describe()
        if not self.pending:self.pending=GLib.timeout_add(85,tick)

    def stop(self):
        if self.player and self.player.poll() is None:self.player.terminate()
        self.player=None

    def test(self,kind):
        self.flush()
        if self.run('pactl','get-default-sink').strip()!=SINK:
            raise RuntimeError('Сначала выбери Reference или Spatial. Перед тестом убавь громкость.')
        self.stop()
        available=self.check(self.state)
        channel=self.channel.get_selected()
        if kind!='sync' and self.targets()[channel//2] not in available:
            raise RuntimeError('Выбранная пара отключена.')
        if kind!='sync' and self.state['pair_mute'][channel//2]:
            raise RuntimeError('Сними MUTE у выбранной пары на вкладке «Сцена».')
        self.player=play_test(self.state,kind,channel if kind=='pink' else channel//2)
        self.status.set_text({'pink':'Розовый шум только на выбранном канале.',
            'phase':'Сначала вместе, затем с инверсией справа. Первая часть должна звучать по центру.',
            'sync':'Пять щелчков на активных парах. Подстрой поправки до совпадения.'}[kind])

    def build(self,Gtk,box,label,button,page,swap,pair_names=None):
        s=self.state
        self.knobs={}
        switches={};mutes=[];phase=[];fields=[{} for _ in range(6)]
        self.tab=tab=page('СЦЕНА')
        top=box(True,10);tab.append(top)
        self.mode=label(top,'',True)
        button(top,'A ↔ B',swap)
        label(top,'A  Reference Stereo   /   B  Spatial Stereo   ·   65 мс').set_hexpand(True)
        self.names=pair_names or PAIRS
        stack=Gtk.Stack(vexpand=True)
        tab.append(stack)
        controls_page=box(False,6)
        map_page=box(False,6)
        stack.add_child(controls_page)
        stack.add_child(map_page)
        def show_map(large):
            stack.set_visible_child(map_page if large else controls_page)
            map_button.set_label('К регуляторам' if large else 'Схема колонок')
            if large:
                book=tab.get_ancestor(Gtk.Notebook)
                if book:book.set_current_page(book.page_num(tab))
        map_button=button(top,'Схема колонок',lambda:show_map(stack.get_visible_child()!=map_page))
        body=box(True,8);body.set_homogeneous(True);controls_page.append(body)
        def panel(title):
            col=box(False,4);col.add_css_class('panel');body.append(col)
            label(col,title,True)
            return col
        left=panel('ПРОСТРАНСТВО   /   B')
        right=panel('ГРОМКОСТЬ ПАР   /   дБ   /   A + B')
        def change(w,key):
            if self.loading:return
            s[key]=round(w.get_value(),2)
            self.queue()
        def knob(col,key):
            title,lo,hi,_,step=TUNING[key]
            row=box(True,6);col.append(row)
            lab=label(row,title);lab.set_width_chars(16)
            scale=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,lo,hi,step)
            scale.set_hexpand(True);scale.set_value(s[key]);scale.set_draw_value(True)
            digits=0 if step==1 else 1
            scale.set_digits(digits);scale.set_round_digits(digits)
            scale.set_value_pos(Gtk.PositionType.RIGHT)
            scale.connect('value-changed',change,key);row.append(scale)
            self.knobs[key]=scale
        def toggle(key,title):
            cb=Gtk.CheckButton(label=title);cb.set_active(s[key]);right.append(cb)
            def switched(widget):
                if self.loading:return
                if widget.get_active()==s[key]:return
                try:
                    if widget.get_active() or key=='Fast':
                        available=self.sinks()
                        required=2 if key=='Bass' else int(widget.get_active())
                        if self.targets()[required] not in available:
                            raise RuntimeError('Для этого режима нужен подключённый '+PAIRS[required])
                    s[key]=widget.get_active()
                    self.queue()
                except Exception as exc:
                    cb.set_active(s[key])
                    self.status.set_text(str(exc))
            switches[key]=cb
            cb.connect('toggled',switched)
        for key in ('Width','Depth','Focus','Rear','Early','Diffuse','LateMs','Highpass','Lowpass'):
            knob(left,key)
        self.faders=[]
        def set_level(scale,index):
            if self.loading:return
            s['pair_db'][index]=round(scale.get_value(),1)
            self.queue()
        def set_mute(toggle,index):
            if self.loading:return
            s['pair_mute'][index]=toggle.get_active()
            if toggle.get_active():
                self.stop()
                toggle.add_css_class('selected')
            else:toggle.remove_css_class('selected')
            self.queue()
        for i,pair in enumerate(PAIRS):
            row=box(True,5);right.append(row)
            name=pair_names[i] if pair_names else pair
            lab=label(row,name,True);lab.set_width_chars(8)
            lab.set_tooltip_text(pair+' · поправки L/R на вкладке «Геометрия»')
            fader=Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL,-36,pair_max(s,i),.1)
            fader.set_hexpand(True);fader.set_draw_value(True)
            fader.set_digits(1);fader.set_round_digits(1)
            fader.set_value_pos(Gtk.PositionType.RIGHT)
            fader.set_value(s['pair_db'][i])
            fader.set_tooltip_text('Громкость пары. Верхняя граница учитывает поправки L/R.')
            fader.connect('value-changed',set_level,i)
            row.append(fader);self.faders.append(fader)
            reset=button(row,'0',lambda f=fader:f.set_value(0))
            reset.set_tooltip_text('Вернуть 0 дБ для пары без изменения баланса')
            mute=Gtk.ToggleButton(label='MUTE')
            mute.set_active(s['pair_mute'][i])
            if mute.get_active():mute.add_css_class('selected')
            mute.set_tooltip_text('Отключить звук пары, сохранив громкость')
            mutes.append(mute)
            mute.connect('toggled',set_mute,i);row.append(mute)
        knob(right,'Master')
        label(right,'МАРШРУТ   /   A + B',True)
        toggle('Fast','Игровой режим  /  фронт на DESK')
        self.fast_info=label(right,'');self.fast_info.add_css_class('caption')
        toggle('Bass','Перенести бас на REAR')
        self.bass_info=label(right,'');self.bass_info.add_css_class('caption')
        knob(right,'Cross')
        label(right,'Лимитер −1 дБFS  /  A и B выровнены по мощности').add_css_class('caption')
        label(controls_page,'Уровни пар сохраняются отдельно от Dual Stereo. Баланс L/R и тесты — в «Геометрии».')
        label(controls_page,'В B на стол и тыл поступает разница каналов. На моно эффекты затихают.').add_css_class('caption')
        self.geometry=geo=page('ГЕОМЕТРИЯ')
        header=box(True,10);geo.append(header)
        label(header,'РАССТОЯНИЕ ДО УШЕЙ  /  343 м/с',True)
        self.guide=label(header,'')
        self.guide.set_hexpand(True)
        button(header,'Развернуть схему',lambda:show_map(True))
        main=box(True,10);main.set_vexpand(True);geo.append(main)
        grid=Gtk.Grid(column_spacing=5,row_spacing=4,valign=Gtk.Align.CENTER);main.append(grid)
        for i,title in enumerate(['Канал','см','Угол, °','Тракт, мс','дБ','Ø','Σ мс']):
            grid.attach(Gtk.Label(label=title),i,0,1,1)
        self.times=[]
        channels=[pair+' '+side for pair in PAIRS for side in 'LR']
        def edit(w,i,key):
            if self.loading:return
            s['speakers'][i][key]=round(w.get_value(),2)
            if key=='db':
                pair=i//2
                ceiling=pair_max(s,pair)
                s['pair_db'][pair]=min(s['pair_db'][pair],ceiling)
                self.faders[pair].set_range(-36,ceiling)
            self.queue()
        def invert(w,i):
            if self.loading:return
            s['speakers'][i]['invert']=w.get_active()
            self.queue()
        for i,r in enumerate(s['speakers']):
            grid.attach(Gtk.Label(label=channels[i],xalign=0),0,i+1,1,1)
            for j,(key,(lo,hi)) in enumerate(LIMITS.items()):
                step=[1,1,.01,.1][j]
                spin=Gtk.SpinButton.new_with_range(lo,hi,step)
                spin.set_value(r[key]);spin.set_numeric(True);spin.set_width_chars([3,4,7,5][j])
                fields[i][key]=spin
                spin.connect('value-changed',edit,i,key)
                grid.attach(spin,j+1,i+1,1,1)
            check=Gtk.CheckButton();check.set_active(r['invert'])
            check.set_tooltip_text('Инверсия полярности');check.connect('toggled',invert,i)
            phase.append(check)
            grid.attach(check,5,i+1,1,1)
            value=Gtk.Label(xalign=1);value.set_width_chars(7);self.times.append(value)
            grid.attach(value,6,i+1,1,1)
        self.diagram=Gtk.DrawingArea(content_width=320,content_height=240,hexpand=True,vexpand=True)
        self.large_map=Gtk.DrawingArea(content_width=680,content_height=285,hexpand=True,vexpand=True)
        main.append(self.diagram)
        map_page.append(self.large_map)
        bar=box(True,8);map_page.append(bar)
        label(bar,'КАНАЛ',True)
        aim_channels=[self.names[i//2]+'  /  '+c for i,c in enumerate(channels)]
        self.aim_channel=Gtk.DropDown.new_from_strings(aim_channels)
        bar.append(self.aim_channel)
        label(bar,'Поворот, °')
        aim=Gtk.SpinButton.new_with_range(-180,180,1)
        aim.set_numeric(True);aim.set_width_chars(4);bar.append(aim)
        button(bar,'На меня',lambda:aim.set_value(0))
        label(bar,'+ по часовой стрелке   /   − против').add_css_class('caption')
        label(map_page,'Стрелки показывают направление колонок. Нажми на колонку или подпись, чтобы изменить поворот.')
        label(map_page,'0° — к слушателю. Поворот влияет только на рисунок. Расстояния и углы расположения — в «Геометрии».').add_css_class('caption')
        def redraw():
            self.diagram.queue_draw()
            self.large_map.queue_draw()
        def turn(widget):
            if self.loading:return
            row=s['speakers'][self.aim_channel.get_selected()]
            value=widget.get_value_as_int()
            if value==row.get('aim',0):return
            row['aim']=value
            self.mark_presets()
            redraw()
            self.guard(self.save)
        def choose_aim(*_):
            idx=self.aim_channel.get_selected()
            if idx>=6:return
            aim.set_value(s['speakers'][idx].get('aim',0))
            redraw()
        choose_aim()
        aim.connect('value-changed',turn)
        self.aim_channel.connect('notify::selected',choose_aim)
        def pick(gesture,count,x,y,area):
            _,_,_,_,points,cards=map_layout(s['speakers'],area.get_width(),area.get_height())
            nearest=min(range(6),key=lambda i:math.dist(points[i],(x,y)))
            if math.dist(points[nearest],(x,y))<=22:self.aim_channel.set_selected(nearest)
            else:
                for i,(cx,cy,cw,ch) in enumerate(cards):
                    if cx<=x<=cx+cw and cy<=y<=cy+ch:self.aim_channel.set_selected(i)
            if area==self.diagram:show_map(True)
        for area in (self.diagram,self.large_map):
            area.set_draw_func(self.draw)
            area.set_cursor_from_name('pointer')
            gesture=Gtk.GestureClick.new()
            gesture.connect('pressed',pick,area)
            area.add_controller(gesture)
        label(geo,'Угол от направления взгляда, слева −, справа +. Ø меняет полярность. Σ включает тракт и расстояние.')
        label(geo,'Углы задают схему для расстановки. Задержки рассчитываются по расстояниям.').add_css_class('caption')
        row=box(True,6);geo.append(row)
        self.channel=Gtk.DropDown.new_from_strings(channels);row.append(self.channel)
        for title,kind in [('Розовый шум','pink'),('Полярность пары','phase'),('Щелчки всех пар','sync')]:
            button(row,title,lambda k=kind:self.test(k))
        button(row,'Стоп',self.stop)
        label(geo,'Убавь «Общий, дБ» и поставь музыку на паузу. Тесты обходят системную громкость A/B.')
        label(geo,'Начальные см и углы DESK и REAR оценочные. Измерь от места прослушивания.').add_css_class('caption')
        def sync_widgets():
            self.loading=True
            try:
                for k,scale in self.knobs.items():scale.set_value(s[k])
                for k,check in switches.items():check.set_active(s[k])
                for i,r in enumerate(s['speakers']):
                    for k,spin in fields[i].items():spin.set_value(r[k])
                    phase[i].set_active(r['invert'])
                for i,fader in enumerate(self.faders):
                    fader.set_range(-36,pair_max(s,i))
                    fader.set_value(s['pair_db'][i])
                    mutes[i].set_active(s['pair_mute'][i])
                    if s['pair_mute'][i]:mutes[i].add_css_class('selected')
                    else:mutes[i].remove_css_class('selected')
                choose_aim()
            finally:self.loading=False
        self.sync_widgets=sync_widgets
        self.describe()

    def draw(self,area,ctx,w,h):
        color=area.get_color()
        selected=self.aim_channel.get_selected() if area==self.large_map else None
        paint_map(ctx,w,h,self.state['speakers'],self.names,(color.red,color.green,color.blue),selected)
