"""Kitty palette and StatusNotifier integration for Dual Audio."""
import re, shlex, sys
from pathlib import Path
import gi
gi.require_version('Gtk','4.0')
gi.require_version('Gdk','4.0')
from gi.repository import Gtk,Gdk,Gio,GLib
V=GLib.Variant

def palette(file):
    data={}
    seen=set()
    def visit(p):
        if p in seen or len(seen)>24:return
        seen.add(p)
        try:lines=p.read_text(errors='replace').splitlines()
        except OSError:return
        for line in lines:
            parts=line.split()
            if len(parts)<2 or parts[0].startswith('#'):continue
            key,val=parts[:2]
            if key=='include':
                try:sub=Path(shlex.split(line)[1]).expanduser()
                except (ValueError,IndexError):continue
                visit(p.parent/sub)
            elif key=='background_opacity':
                try:data[key]=max(.20,min(1.,float(val)))
                except ValueError:pass
            elif re.fullmatch(r'#[0-9a-fA-F]{6}',val):data[key]=val
    visit(file)
    return data

def css(d):
    bg=d.get('background','#241f17')
    fg=d.get('foreground','#ece1d4')
    accent=d.get('active_border_color',d.get('cursor','#f0be6d'))
    soft=d.get('inactive_tab_foreground',fg)
    inverse=d.get('cursor_text_color',bg)
    opacity=d.get('background_opacity',.80)
    def tint(hexcolor,a):
        r,g,b=bytes.fromhex(hexcolor[1:])
        return f'rgba({r},{g},{b},{a})'
    return f"""
    window.dual {{ background: {tint(bg,opacity)}; color: {fg}; }}
    .dual headerbar, .dual .titlebar {{ background: {tint(bg,.50)}; color: {fg}; box-shadow: none; border: none; }}
    .dual notebook, .dual notebook > stack, .dual notebook > header, .dual notebook > header > tabs {{
        background: transparent; border: none; box-shadow: none;
    }}
    .dual notebook > header {{ border-bottom: 1px solid {tint(fg,.15)}; }}
    .dual tab {{color: {soft}; padding: 5px 14px; border: none; box-shadow: none;}}
    .dual tab:checked {{color:{accent}; box-shadow: inset 0 -2px {accent};}}
    .dual label.heading {{color:{accent}; font-weight: bold;}}
    .dual button, .dual spinbutton {{
        color:{fg}; background:{tint(fg,.075)}; border:1px solid {tint(fg,.13)};
        border-radius: 8px; box-shadow: none; text-shadow:none; padding:5px 9px;
    }}
    .dual button:hover, .dual tab:hover {{background:{tint(accent,.18)}; color:{accent};}}
    .dual button:active, .dual button.selected, .dual check:checked {{background:{accent}; color:{inverse};}}
    .dual button:disabled {{opacity:0.5;}}
    .dual spinbutton text, .dual spinbutton button {{background:transparent; color:{fg}; border:none;}}
    .dual scale trough {{background:{tint(fg,.19)}; border:none; box-shadow:none;}}
    .dual scale highlight, .dual scale slider {{background:{accent}; border:none; box-shadow:none;}}
    .dual scale slider:hover {{background:{fg};}}
    .dual scale value {{color:{accent}; font-weight:bold;}}
    .dual separator {{background:{tint(fg,.18)};}}
    .dual .caption {{color:{soft};}}
    """

def style(win):
    win.add_css_class('dual')
    provider=Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(win.get_display(),provider,Gtk.STYLE_PROVIDER_PRIORITY_USER+1)
    last=[None]
    def reload():
        data=palette(Path.home()/'.config/kitty/kitty.conf')
        if data!=last[0] and (data or last[0] is None):
            provider.load_from_string(css(data))
            last[0]=data
        return True
    reload()
    GLib.timeout_add_seconds(2,reload)

def interface(name,methods,props,signals):
    def args(types,direction):
        return ''.join(f'<arg type="{t}" direction="{direction}"/>' for t in types)
    body=''.join(f'<method name="{key}">{args(i,"in")}{args(o,"out")}</method>' for key,(i,o) in methods.items())
    body+=''.join(f'<property name="{key}" type="{val.get_type_string()}" access="read"/>' for key,val in props.items())
    body+=''.join(f'<signal name="{key}">{args(types,"out")}</signal>' for key,types in signals.items())
    return Gio.DBusNodeInfo.new_for_xml(f'<node><interface name="{name}">{body}</interface></node>').interfaces[0]

WATCHER='org.kde.StatusNotifierWatcher'
ITEM='org.kde.StatusNotifierItem'
MENU='com.canonical.dbusmenu'
PATH='/StatusNotifierItem'
layout='(ia{sv}av)'
def build_interfaces():
    icon='audio-speakers-symbolic'
    props={'Category':V('s','Hardware'),'Id':V('s','dual-audio'),'Title':V('s','Dual Audio'),
        'Status':V('s','Active'),'WindowId':V('u',0),'IconName':V('s',icon),
        'IconThemePath':V('s',''),'IconPixmap':V('a(iiay)',[]),
        'AttentionIconName':V('s',''),'AttentionIconPixmap':V('a(iiay)',[]),
        'OverlayIconName':V('s',''),'OverlayIconPixmap':V('a(iiay)',[]),
        'AttentionMovieName':V('s',''),'ItemIsMenu':V('b',False),'Menu':V('o','/Menu'),
        'ToolTip':V('(sa(iiay)ss)',(icon,[],'Dual Audio','Микшер и эквалайзеры'))}
    item=interface(ITEM,{'Activate':('ii',''),'SecondaryActivate':('ii',''),'ContextMenu':('ii',''),'Scroll':('is','')},props,
        {'NewTitle':'','NewIcon':'','NewOverlayIcon':'','NewAttentionIcon':'','NewToolTip':'','NewStatus':'s'})
    mp={'Version':V('u',3),'TextDirection':V('s','ltr'),'Status':V('s','normal'),'IconThemePath':V('as',[])}
    menu=interface(MENU,{'GetLayout':(['i','i','as'],['u',layout]),'GetGroupProperties':(['ai','as'],['a(ia{sv})']),
        'GetProperty':('is','v'),'AboutToShow':('i','b'),'AboutToShowGroup':(['ai'],['ai','ai']),
        'Event':('isvu',''),'EventGroup':(['a(isvu)'],['ai'])},mp,
        {'LayoutUpdated':'ui','ItemsPropertiesUpdated':['a(ia{sv})','a(ias)'],'ItemActivationRequested':'iu'})
    return [(PATH,item,props),('/Menu',menu,mp)]

entries={0:{'children-display':V('s','submenu')}}
for idx,text in enumerate(['Открыть микшер','Скрыть окно','Выйти из Dual Audio'],1):
    entries[idx]={'label':V('s',text),'enabled':V('b',True),'visible':V('b',True)}

def menu_reply(method,params,action):
    def properties(idx,keys):
        return {k:v for k,v in entries.get(idx,{}).items() if not keys or k in keys}
    if method=='GetLayout':
        root,depth,keys=params
        children=[V(layout,(k,properties(k,keys),[])) for k in (1,2,3)] if root==0 and depth!=0 else []
        return V('(u'+layout+')',(1,(root,properties(root,keys),children)))
    if method=='GetGroupProperties':
        ids,keys=params
        return V('(a(ia{sv}))',([(i,properties(i,keys)) for i in (ids or entries) if i in entries],))
    if method=='GetProperty':return V('(v)',(entries.get(params[0],{}).get(params[1],V('s','')),))
    if method=='AboutToShow':return V('(b)',(False,))
    if method=='AboutToShowGroup':return V('(aiai)',([],[]))
    for idx,event,_,_ in ([params] if method=='Event' else params[0]):
        if event=='clicked':action(idx)
    return V('(ai)',([],)) if method=='EventGroup' else V('()',())

class Tray:
    def __init__(self,app,win,show,hide,quit_app):
        self.conn=app.get_dbus_connection()
        self.registered=False
        self.win=win
        self.actions={1:show,2:hide,3:quit_app}
        self.exports=[]
        if self.conn is None:return
        self.interfaces=build_interfaces()
        for path,info,props in self.interfaces:
            rid=self.conn.register_object(path,info,self.call,lambda conn,sender,path,iface,key,p=props:p.get(key),None)
            self.exports.append(rid)
        if not self.conn.get_flags() & Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION:return
        self.watch=Gio.bus_watch_name_on_connection(self.conn,WATCHER,Gio.BusNameWatcherFlags.NONE,self.appear,self.vanish)
    def appear(self,conn,name,owner):
        self.owner=owner
        conn.call(owner,'/StatusNotifierWatcher',WATCHER,'RegisterStatusNotifierItem',V('(s)',(PATH,)),None,
            Gio.DBusCallFlags.NONE,5000,None,self.done,owner)
    def done(self,conn,res,owner):
        try:
            conn.call_finish(res)
            self.registered=owner==self.owner
        except GLib.Error as e:print(e,file=sys.stderr)
    def vanish(self,*_):
        self.owner=None
        self.registered=False
    def invoke(self,idx):
        if idx in self.actions:
            def later():
                self.actions[idx]()
                return False
            GLib.idle_add(later)
    def call(self,conn,sender,path,iface,method,params,reply):
        try:
            if iface==MENU:result=menu_reply(method,params.unpack(),self.invoke)
            else:
                if method=='Activate':self.invoke(2 if self.win.get_visible() else 1)
                elif method in ('SecondaryActivate','ContextMenu'):self.invoke(1)
                result=V('()',())
            reply.return_value(result)
        except Exception as err:
            reply.return_dbus_error('org.freedesktop.DBus.Error.Failed',str(err))
