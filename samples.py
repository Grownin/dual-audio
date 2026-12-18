"""Generate short, low-level stereo test tones locally."""
import array
import math
import wave

RATE = 48000

def write(path, samples):
    with wave.open(str(path), 'wb') as f:
        f.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
        f.writeframes(samples.tobytes())

def generate(folder):
    for name, events in [('sync', [(0.25 + 2.35*i, 1, 1) for i in range(5)]),
                         ('stereo', [(0.2,1,0), (0.65,1,0), (2.5,0,1), (2.95,0,1)])]:
        buf = array.array('h', [0]) * int((events[-1][0]+1.4)*RATE)*2
        for start, left, right in events:
            j = round(start*RATE)*2
            for t in range(5100):
                v = int(2700*min(1,t/35)*math.exp(-t/850)*math.sin(t*math.pi/32))
                buf[j+2*t] = v*left
                buf[j+2*t+1] = v*right
        write(folder/(name+'.wav'), buf)
    buf = array.array('h')
    for freq in (165,330,660,330,196,392,784,392):
        for i in range(21600):
            t = i/RATE
            env = min(t*60,1,max(0,(0.42-t)*18))*math.exp(-t*2.5)
            v = int(3100*env*sum(a*math.sin(math.tau*freq*h*t)
                                 for h,a in [(1,1),(2,.33),(3,.15),(5,.08)]))
            buf.extend((v,v))
    write(folder/'compare.wav', buf)
