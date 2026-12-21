"""Kitty palette and StatusNotifier integration for Dual Audio."""
import re, shlex, sys
from pathlib import Path
import gi
gi.require_version('Gtk','4.0')
gi.require_version('Gdk','4.0')
from gi.repository import Gtk,Gdk,Gio,GLib,Pango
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
    opacity=max(.92,min(.98,d.get('background_opacity',.80)+.12))
    def tint(hexcolor,a):
        r,g,b=bytes.fromhex(hexcolor[1:])
        return f'rgba({r},{g},{b},{a})'
    def mode_color(style,hue):
        return f"""
        .dual button.{style}, .dual tab label.{style} {{
            color:{fg}; background:{tint(hue,.12)}; border-color:{tint(hue,.37)};
        }}
        .dual tab label.{style} {{ padding:2px 8px; box-shadow:inset 0 -2px {tint(hue,.58)}; }}
        .dual button.{style}:hover {{ background:{tint(hue,.20)}; }}
        .dual button.{style}.selected, .dual button.{style}:active {{
            background:{tint(hue,.26)}; color:{fg}; border-color:{tint(hue,.64)};
            box-shadow:inset 0 -2px {tint(hue,.82)};
        }}
        """
    return f"""
    window.dual, .dual * {{
        border-radius: 0; box-shadow: none; text-shadow: none;
        font-family: monospace; font-size: 13px;
    }}
    window.dual {{ background: {tint(bg,opacity)}; color: {fg}; border: 1px solid {tint(fg,.24)}; }}
    .dual headerbar, .dual .titlebar {{
        background: {tint(bg,.83)}; color: {accent}; font-weight: bold;
        border: none; border-bottom: 1px solid {tint(fg,.2)}; min-height: 32px;
    }}
    .dual notebook, .dual notebook > stack, .dual notebook > header, .dual notebook > header > tabs {{
        background: transparent; border: none; box-shadow: none;
    }}
    .dual notebook {{border: 1px solid {tint(fg,.26)};}}
    .dual notebook > header {{border-bottom: 1px solid {tint(fg,.26)};}}
    .dual tab {{color: {fg}; padding: 5px 14px; min-height: 22px; margin: 0; border-right: 1px solid {tint(fg,.19)};}}
    .dual tab:checked {{color:{accent}; background:{tint(accent,.09)}; box-shadow: inset 0 -2px {accent};}}
    .dual .panel, .dual .memory {{
        background: {tint(fg,.027)}; border: 1px solid {tint(fg,.24)};
        padding: 7px 9px;
    }}
    .dual .panel {{border-top: 2px solid {tint(accent,.72)};}}
    .dual .memory {{padding: 6px 9px;}}
    .dual .band {{padding: 5px 1px; background:{tint(fg,.035)};}}
    .dual .band > label, .dual .caption {{color:{soft};}}
    .dual label.heading {{color:{accent}; font-weight:bold;}}
    .dual popover contents, .dual popover arrow, .dual listview {{
        background: {bg}; color: {fg}; border-color:{tint(fg,.35)};
    }}
    .dual button, .dual spinbutton, .dual entry {{
        color:{fg}; background:{tint(fg,.055)}; border:1px solid {tint(fg,.28)};
        padding:4px 9px; min-height: 20px; min-width: 16px;
    }}
    .dual button:hover, .dual tab:hover, .dual listview row:hover {{background:{tint(accent,.15)}; color:{accent};}}
    .dual button:active, .dual button:checked, .dual button.selected, .dual check:checked,
    .dual listview row:selected {{background:{accent}; color:{inverse};}}
    .dual button:disabled, .dual spinbutton:disabled, .dual scale:disabled {{opacity:.5;}}
    .dual spinbutton {{padding: 0;}}
    .dual spinbutton text, .dual spinbutton button {{padding: 2px 4px; background:transparent; color:{fg}; border:none;}}
    .dual spinbutton button:hover {{background:{tint(accent,.16)};}}
    .dual .band spinbutton text {{font-size: 11px; min-width: 0; padding: 3px 0;}}
    .dual .band scale.vertical {{padding: 8px 3px;}}
    .dual .band scale.vertical slider {{min-width: 18px; margin: -4px -6px;}}
    .dual .band scale value {{font-size: 12px;}}
    .dual .band spinbutton button {{min-height: 14px; padding: 1px;}}
    .dual spinbutton:focus-within, .dual entry:focus-within {{border-color:{accent};}}
    .dual check {{border:1px solid {tint(fg,.55)}; background:transparent; min-width:14px; min-height:14px;}}
    .dual scale.horizontal {{padding: 8px 5px;}}
    .dual scale trough {{background:{tint(fg,.19)}; border:none;}}
    .dual scale highlight {{background:{accent}; border:none; margin:0; min-height:0; min-width:0;}}
    .dual scale slider {{background:{accent}; border:none;}}
    .dual .shortcuts button {{background:transparent; border:none; padding: 3px 0; color:{soft};}}
    .dual .shortcuts button:hover {{color:{accent}; background:{tint(accent,.1)};}}
    .dual .shortcuts {{border-top:1px solid {tint(fg,.18)}; padding-top:5px; margin-top:5px;}}
    .dual scale.horizontal trough {{min-height:4px;}}
    .dual scale.horizontal slider {{min-width:7px; min-height:16px; margin:-6px -3px;}}
    .dual scale.vertical trough {{min-width:6px;}}
    .dual scale.vertical slider {{min-width:26px; min-height:8px; margin:-4px -10px;}}
    .dual scale slider:hover {{background:{fg}; outline:1px solid {accent}; outline-offset:2px;}}
    .dual scale value {{color:{accent}; font-weight:bold;}}
    {mode_color('reference-tone','#73aef0')}
    {mode_color('spatial-tone','#bc91df')}
    {mode_color('dual-tone','#56c6ae')}
    .dual button.muted-output {{background:{tint('#e29966',.22)};border-color:{tint('#e29966',.6)};color:{fg};}}
    .dual scale mark indicator, .dual separator {{background:{tint(fg,.4)};}}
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
