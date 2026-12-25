"""Install or update Dual Audio for the current Linux user, without starting services."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
from samples import generate

ROOT=Path(__file__).resolve().parent
HOME=Path.home()
APP=HOME/'.local/share/dual-audio'
BIN=HOME/'.local/bin/dual-audio'
ENTRY=HOME/'.local/share/applications/dual-audio.desktop'

def choose(available,message,optional=False):
    while True:
        number=input(message).strip()
        if optional and (not number or number=='0'):return ''
        if number.isdecimal() and 1<=int(number)<=len(available):
            return available[int(number)-1]
        print('Введи номер из списка.')

def dependencies():
    missing=[cmd for cmd in ('pw-cli','pw-dump','pactl','paplay','systemctl','cc') if not shutil.which(cmd)]
    if missing:raise RuntimeError('Не найдено: '+', '.join(missing))
    runpy.run_path(str(ROOT/'src/appearance.py'))

def build_assets(folder):
    subprocess.run(['cc','-std=c11','-O3','-fPIC','-shared',str(ROOT/'src/stage.c'),
                    '-lm','-o',str(folder/'dualstage.so')],check=True)
    for name in ('stage.py','appearance.py','dual-audio'):
        shutil.copyfile(ROOT/'src'/name,folder/name)
    generate(folder)
    desktop=(ROOT/'src/dual-audio.desktop').read_text()
    # Desktop Exec strings use double quotes and escape special characters.
    escaped=str(BIN).replace('\\','\\\\').replace('"','\\"').replace('$','\\$').replace('`','\\`').replace('%','%%')
    (folder/'dual-audio.desktop').write_text(desktop.replace('Exec=dual-audio','Exec="'+escaped+'"'))

def atomic_file(dest,data,mode):
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as tmp:
        path=Path(tmp.name)
        try:
            tmp.write(data);tmp.flush();os.fchmod(tmp.fileno(),mode);tmp.close()
            os.replace(path,dest)
        finally:path.unlink(missing_ok=True)

def publish(files,replace=False):
    """Stage all bytes before writing and roll back written paths on error."""
    previous={}
    for dest in files:
        if dest.is_symlink() or (dest.exists() and not dest.is_file()):
            raise RuntimeError('Недопустимый путь: '+str(dest))
        if dest.exists():
            if not replace:raise RuntimeError('Файл уже существует: '+str(dest))
            previous[dest]=(dest.read_bytes(),dest.stat().st_mode&0o777)
    written=[]
    try:
        for dest,(data,mode) in files.items():
            atomic_file(dest,data,mode);written.append(dest)
    except Exception:
        for dest in reversed(written):
            if dest in previous:atomic_file(dest,*previous[dest])
            else:dest.unlink(missing_ok=True)
        raise

def active_mixer():
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if proc.stat().st_uid!=os.getuid():continue
            args=(proc/'cmdline').read_bytes().split(b'\0')
            if any(Path(os.fsdecode(arg)).name=='dual-audio' for arg in args if arg):
                return True
        except OSError:continue
    return False

def ensure_profile(app,upgrade):
    conf,registry=app['path'],app['device_file']
    # Never mix an old independently configured profile with the portable config.
    fragments=conf.parent
    if any(p.name.startswith(('85-realtek-','86-dual-realtek-')) for p in fragments.glob('*.conf')):
        raise RuntimeError('Найдена специальная локальная конфигурация. Она не будет перезаписана.')
    stage=fragments/'87-dual-stage.conf'
    if upgrade:
        if not conf.is_file() or not BIN.is_file() or not APP.is_dir():
            raise RuntimeError('Не найдена прежняя стандартная установка.')
        if stage.exists() and not stage.read_text().startswith('# Dual Audio Stage v1\n'):
            raise RuntimeError('Файл сцены занят другой конфигурацией.')
        return app['route_targets'](app['settings']())
    for p in (BIN,ENTRY,APP,conf,registry,stage):
        if p.exists() or p.is_symlink():
            raise RuntimeError(f'Уже существует {p}. Для стандартной установки используй --upgrade.')
    return None

def plan_assets(folder,app,targets,upgrade):
    files={dest:(src.read_bytes(),mode) for dest,src,mode in [
        (BIN,folder/'dual-audio',0o755),(ENTRY,folder/'dual-audio.desktop',0o644),
        *[(APP/name,folder/name,0o644) for name in ('dualstage.so','stage.py','appearance.py','sync.wav','stereo.wav','compare.wav')]]}
    if not upgrade:
        app['devices'][:]=targets[:2]
        opts=dict(app['stereo_defaults'](),device=targets[2])
        config=app['mods']([[0]*len(app['bands']) for _ in range(2)],stereo=opts)
        files[app['path']]=(('context.modules = '+json.dumps(config,ensure_ascii=False,indent=2)+'\n').encode(),0o600)
        files[app['device_file']]=((json.dumps(targets[:2],ensure_ascii=False,indent=2)+'\n').encode(),0o600)
    return files

def main():
    parser=argparse.ArgumentParser(description='Dual Audio 0.2.0')
    action=parser.add_mutually_exclusive_group()
    action.add_argument('--check',action='store_true',help='Только проверка зависимостей и доступных устройств')
    action.add_argument('--upgrade',action='store_true',help='Обновить существующую стандартную установку без смены конфигурации')
    parser.add_argument('--desk',help='Точный идентификатор стереовыхода стола')
    parser.add_argument('--main',help='Точный идентификатор основного стереовыхода')
    parser.add_argument('--rear',default='',help='Необязательный третий стереовыход')
    args=parser.parse_args()
    if os.getuid()==0:raise RuntimeError('Запускай от обычного пользователя, без sudo.')
    dependencies()
    app=runpy.run_path(str(ROOT/'src/dual-audio'))
    supplied=bool(args.desk or args.main or args.rear)
    if (args.check or args.upgrade) and supplied:parser.error('Назначения допустимы только при новой установке.')
    if args.check:
        options=app['show_outputs'](app['sinks']())
        print('Зависимости доступны. Проверка не изменяет настройки.')
        return 0 if len(options)>=2 else 1
    if active_mixer():raise RuntimeError('Закрой Dual Audio через Ctrl+Q перед установкой.')
    targets=ensure_profile(app,args.upgrade)
    if not args.upgrade:
        available=app['sinks']();options=app['eligible_sources'](available)
        if len(options)<2:raise RuntimeError('Нужны два отдельных доступных стереовыхода.')
        for i,(key,label) in enumerate(options.items(),1):print(f'{i}. {label} [{key}]')
        if supplied:targets=[args.desk or '',args.main or '',args.rear]
        else:
            keys=list(options);desk=choose(keys,'Стол, номер: ')
            main=choose(keys,'MAIN, номер: ')
            rear=choose(keys,'Тыл / сабвуфер (0 — нет): ',True)
            targets=[desk,main,rear]
        app['validate_targets'](targets,available)
    with tempfile.TemporaryDirectory(prefix='dual-audio-build-') as temp:
        folder=Path(temp)
        build_assets(folder)
        files=plan_assets(folder,app,targets,args.upgrade)
        publish(files,replace=args.upgrade)
    print('Dual Audio 0.2.0 '+('обновлён. Настройки не изменены.' if args.upgrade else 'установлен.'))
    print('Открой Dual Audio. При первом запуске явно нажми «Перезапустить звук».')
    return 0

if __name__=='__main__':
    try:sys.exit(main())
    except (OSError,RuntimeError,ValueError,KeyError,subprocess.SubprocessError,EOFError) as exc:
        sys.exit('Установка остановлена: '+str(exc))
