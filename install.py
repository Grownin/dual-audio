"""Install Dual Audio for the current user only."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from samples import generate

ROOT = Path(__file__).resolve().parent
HOME = Path.home()
APP = HOME/'.local/share/dual-audio'
BIN = HOME/'.local/bin/dual-audio'
ENTRY = HOME/'.local/share/applications/dual-audio.desktop'

def choose(available, message):
    while True:
        number = input(message).strip()
        if number.isdecimal() and 1 <= int(number) <= len(available):
            return available[int(number)-1]
        print('Введи номер из списка.')

def main():
    if os.getuid() == 0:
        sys.exit('Запускай от обычного пользователя, без sudo.')
    for command in ('pw-cli','pw-dump','pactl','paplay','systemctl','cc'):
        if not shutil.which(command):
            sys.exit('Не найдено: '+command)
    runpy.run_path(str(ROOT/'src/appearance.py'))
    app = runpy.run_path(str(ROOT/'src/dual-audio'))
    conf, devices = app['path'], app['device_file']
    for file in (BIN, ENTRY, APP, conf, devices, conf.with_name('85-realtek-shanling.conf')):
        if file.exists() or file.is_symlink():
            sys.exit(f'Уже существует {file}. Установка остановлена без перезаписи.')
    available = []
    for key, item in app['sinks']().items():
        if key not in app['pairs']+list(app['modes']) and len(item['volume']) == 2:
            available.append(key)
            print(len(available), item['description'], key)
    if len(available)<2:
        sys.exit('Подключи две стереопары и проверь профили в PipeWire.')
    a = choose(available,'Первая пара (фронт), номер: ')
    b = choose(available,'Вторая пара (тыл), номер: ')
    if a == b:
        sys.exit('Выбери разные устройства.')
    for directory in (APP, BIN.parent, ENTRY.parent, conf.parent, devices.parent):
        directory.mkdir(parents=True, exist_ok=True)
    app['devices'][:] = [a,b]
    devices.write_text(json.dumps([a,b],indent=2))
    subprocess.run(['cc','-std=c11','-O3','-fPIC','-shared',str(ROOT/'src/stage.c'),
                    '-lm','-o',str(APP/'dualstage.so')],check=True)
    shutil.copyfile(ROOT/'src/stage.py', APP/'stage.py')
    generate(APP)
    shutil.copyfile(ROOT/'src/appearance.py', APP/'appearance.py')
    shutil.copyfile(ROOT/'src/dual-audio', BIN)
    BIN.chmod(0o755)
    desktop = (ROOT/'src/dual-audio.desktop').read_text()
    ENTRY.write_text(desktop.replace('Exec=dual-audio', 'Exec="'+str(BIN)+'"'))
    app['save']([[0]*len(app['bands']) for _ in range(2)])
    print('Открой Dual Audio и нажми «Перезапустить звук». Звук на несколько секунд прервётся.')

if __name__=='__main__':
    main()
