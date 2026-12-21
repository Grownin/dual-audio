// Dual Audio stereo renderer. Minimal local LADSPA 1.1 ABI, no SDK at runtime.
#include <math.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int flags; float low, high; } Hint;
typedef struct Descriptor Descriptor;
struct Descriptor {
    unsigned long id;
    const char *label;
    int flags;
    const char *name, *maker, *copyright;
    unsigned long count;
    const int *ports;
    const char *const *names;
    const Hint *hints;
    void *data;
    void *(*create)(const Descriptor *, unsigned long);
    void (*connect)(void *,unsigned long,float *);
    void (*activate)(void *);
    void (*run)(void *,unsigned long);
    void (*add)(void *,unsigned long);
    void (*gain)(void *,float);
    void (*stop)(void *);
    void (*destroy)(void *);
};

enum {
    LEFT, RIGHT, MAIN_L, MAIN_R, DESK_L, DESK_R, REAR_L, REAR_R,
    MODE, WIDTH, DEPTH, AMBIENCE, FOCUS, EARLY, DIFFUSE,
    LATE_MS, FAST, SPLIT, CROSS, HP, LP, MASTER,
    TIME0, LEVEL0=TIME0+6, PORTS=LEVEL0+6
};

static const int types[PORTS]={
    9,9, 10,10,10,10,10,10,
    5,5,5,5,5,5,5,5,5,5,5,5,5,5,
    5,5,5,5,5,5, 5,5,5,5,5,5
};
static const char *const names[PORTS]={
    "Left","Right","MainL","MainR","DeskL","DeskR","RearL","RearR",
    "Spatial","Width","Depth","Rear","Focus","Early","Diffuse",
    "LateMs","Fast","Bass","Cross","Highpass","Lowpass","Master",
    "Time0","Time1","Time2","Time3","Time4","Time5",
    "Gain0","Gain1","Gain2","Gain3","Gain4","Gain5"
};
#define B(a,b) {3,a,b}
#define UNIT B(0,1)
#define TIME B(0,1050)
#define GAIN B(-4,4)
static const Hint hints[PORTS]={
    [MODE]=UNIT,B(0,1.5),UNIT,UNIT,UNIT,UNIT,UNIT,
    B(0,30),UNIT,UNIT,B(50,180),B(80,500),B(2000,18000),B(0,1),
    TIME,TIME,TIME,TIME,TIME,TIME,GAIN,GAIN,GAIN,GAIN,GAIN,GAIN
};

typedef struct { double b, a1, a2; } Coeff;
typedef struct { double x1,x2,y1,y2; } State;
static Coeff coeff(double hz, double rate, int high) {
    const double k=tan(3.141592653589793*fmin(hz/rate,.46));
    const double c=1.0/(1.0+1.4142135623730951*k+k*k);
    return (Coeff){(high?1:k*k)*c,2*(k*k-1)*c,(1-1.4142135623730951*k+k*k)*c};
}
static double biquad(State *s,Coeff c,double x,int high) {
    double y=c.b*(x+(high?-2:2)*s->x1+s->x2)-c.a1*s->y1-c.a2*s->y2;
    s->x2=s->x1; s->x1=x; s->y2=s->y1;
    s->y1=fabs(y)<1e-25?0:y;
    return s->y1;
}
static double lr4(State *s,Coeff c,double x,int high) {
    return biquad(s+1,c,biquad(s,c,x,high),high);
}

typedef struct {
    float *port[PORTS];
    unsigned rate, size, fxsize, pos, fxpos, valid;
    int started;
    float mix, gate, limit, norm;
    double mid_power, side_power, in_power, out_power;
    float v[PORTS];
    unsigned taps[6], ap_len[4][2], ap_pos[4][2];
    State lo[2][2], hi[2][2], cut[3];
    // Fixed allocation at instantiation, including delay and all-pass memories.
    float ap[4][2][2048];
    float mem[];
} Stage;

static void *create(const Descriptor *desc,unsigned long rate) {
    (void)desc;
    if(rate<8000 || rate>384000) return NULL;
    unsigned size=rate*11/10+8, fxsize=rate/20+8;
    Stage *s=calloc(1,sizeof(Stage)+(size*6+fxsize*4)*sizeof(float));
    if(!s)return NULL;
    s->size=size;s->fxsize=fxsize;s->rate=rate;
    // Touch the delay pages before the first audio callback.
    volatile float *p=s->mem;
    for(unsigned i=0;i<size*6+fxsize*4;i+=512) p[i]=0;
    return s;
}
static void connect_port(void *data,unsigned long port,float *ptr) {
    if(port<PORTS)((Stage *)data)->port[port]=ptr;
}
static void activate(void *data) {
    Stage *s=data;
    memset(&s->pos,0,sizeof(*s)-offsetof(Stage,pos));
    memset(s->mem,0,(s->size*6+s->fxsize*4)*sizeof(float));
    s->limit=s->norm=1;
    const unsigned delays[4][2]={{31,67},{43,83},{89,157},{113,191}};
    for(int j=0;j<4;j++)for(int k=0;k<2;k++)s->ap_len[j][k]=1+delays[j][k]*s->rate/48000;
}
static float diffuse(Stage *s,int j,float x) {
    for(int k=0;k<2;k++){
        unsigned p=s->ap_pos[j][k];
        float gain=k?-.53f:.61f;
        float y=s->ap[j][k][p]-gain*x;
        float t=x+gain*y;
        s->ap[j][k][p]=fabsf(t)<1e-18f?0:t;
        s->ap_pos[j][k]=p+1==s->ap_len[j][k]?0:p+1;
        x=y;
    }
    return x;
}
static float clean(float x) {return isfinite(x)?fminf(16,fmaxf(-16,x)):0;}
static float ramp(float x,float target,float step) {
    return x<target?fminf(target,x+step):fmaxf(target,x-step);
}
static float delayed(float *buf,unsigned size,unsigned pos,unsigned samples,float x) {
    buf[pos]=x;
    return buf[pos>=samples?pos-samples:pos+size-samples];
}
static void render(void *data,unsigned long count) {
    Stage *s=data;
    const float rate=s->rate;
    float t[PORTS]={0};
    for(int p=MODE;p<PORTS;p++){
        float value=s->port[p]?*s->port[p]:0;
        t[p]=fminf(hints[p].high,fmaxf(hints[p].low,isfinite(value)?value:0));
    }
    // Time taps, cutoff and routing are swapped under a short fade to silence.
    unsigned taps[6];
    int change=0;
    for(int j=0;j<6;j++){
        taps[j]=(unsigned)(t[TIME0+j]*rate*.001f+.5f);
        change|=taps[j]!=s->taps[j];
    }
    for(int j=LATE_MS;j<=LP;j++)change|=s->v[j]!=t[j];
    if(!s->started){
        memcpy(s->v,t,sizeof t);s->mix=t[MODE];s->started=1;
    }
    if(change && s->gate==0){
        // Retire old delay lines without clearing megabytes in a callback.
        s->valid=0;
        memset(s->hi,0,sizeof s->hi);
        memset(s->lo,0,sizeof s->lo);
        memset(s->cut,0,sizeof s->cut);
        memcpy(s->taps,taps,sizeof taps);
        for(int j=LATE_MS;j<=LP;j++)s->v[j]=t[j];
        change=0;
    }
    float *v=s->v;
    const int fast=v[FAST]>.5f,split=v[SPLIT]>.5f;
    const Coeff low=coeff(v[CROSS],rate,0),high=coeff(v[CROSS],rate,1);
    const Coeff hp=coeff(v[HP],rate,1),lp=coeff(v[LP],rate,0),desk=coeff(280,rate,1);
    const float slow=1/(rate*.24f), quick=1/(rate*.018f), rel=1/(rate*.09f);
    const unsigned late=(unsigned)(rate*v[LATE_MS]*.001f+.5f);
    const unsigned early=(unsigned)(rate*.006f+.5f);
    for(unsigned long i=0;i<count;i++){
        s->gate=ramp(s->gate,change?0:1,1/(rate*.012f));
        s->mix=ramp(s->mix,t[MODE],1/(rate*.065f));
        const float blend=s->mix*s->mix*(3-2*s->mix);
        for(int p=WIDTH;p<=DIFFUSE;p++)v[p]+=quick*(t[p]-v[p]);
        for(int p=MASTER;p<PORTS;p++)if(p==MASTER||p>=LEVEL0)v[p]+=quick*(t[p]-v[p]);
        float l=clean(s->port[LEFT][i]),r=clean(s->port[RIGHT][i]);
        if(change){l*=s->gate;r*=s->gate;}
        const float mid=.5f*(l+r),side=.5f*(l-r);
        s->mid_power+=quick*(mid*mid-s->mid_power);
        s->side_power+=quick*(side*side-s->side_power);
        // Suppress center leakage and strongly anti-correlated passages in the sends.
        float fraction=s->side_power/(s->mid_power+s->side_power+1.e-14);
        float steering=fminf(1,8*(1-fraction))*(1-v[FOCUS]*fmaxf(0,1-3*fraction));
        float dryside=side*(1+(v[WIDTH]-1)*steering);
        float wet=biquad(&s->cut[0],hp,side,1);
        wet=biquad(&s->cut[1],lp,wet,0);
        float early_band=biquad(&s->cut[2],desk,wet,1);
        float reflection[4];
        for(int j=0;j<4;j++){
            float x=(j<2?early_band:wet)*(j%2?-1:1);
            float y=diffuse(s,j,x);
            float send=(j<2?v[EARLY]:v[AMBIENCE])*(.45f+v[DEPTH])*steering;
            float z=delayed(s->mem+6*s->size+j*s->fxsize,s->fxsize,s->fxpos,
                            j<2?early:late,x+v[DIFFUSE]*(y-x));
            reflection[j]=s->valid<(j<2?early:late)?0:z*send;
        }
        // Match the slow electrical power of A and B, without changing the M/S ratio at mono.
        float ref=l*l+r*r, spatial=2*(mid*mid+dryside*dryside);
        for(int j=fast?2:0;j<4;j++)spatial+=reflection[j]*reflection[j];
        s->in_power+=slow*(ref-s->in_power);s->out_power+=slow*(spatial-s->out_power);
        float target=s->out_power>1.e-10?sqrtf(s->in_power/s->out_power):1;
        target=fmaxf(.7f,fminf(1.25f,target));
        s->norm+=slow*(target-s->norm);
        float out[6]={0};
        for(int k=0;k<2;k++){
            float direct=k?r:l;
            float b=(mid+(k?-dryside:dryside))*s->norm;
            float front=direct+(b-direct)*blend;
            float bass=0;
            if(split){
                bass=lr4(s->lo[k],low,front,0);
                front=lr4(s->hi[k],high,front,1);
            }
            out[(fast?2:0)+k]=front;
            if(!fast)out[2+k]=reflection[k]*blend*s->norm;
            out[4+k]=bass+reflection[k+2]*blend*s->norm;
        }
        float peak=0;
        for(int j=0;j<6;j++){
            float x=clean(out[j]*v[LEVEL0+j]*v[MASTER]);
            out[j]=delayed(s->mem+j*s->size,s->size,s->pos,s->taps[j],x);
            if(s->valid<s->taps[j])out[j]=0;
            else if(s->valid-s->taps[j]<rate*.012f)
                out[j]*=(s->valid-s->taps[j])/(rate*.012f);
            peak=fmaxf(peak,fabsf(out[j]));
        }
        // Linked sample-peak limiter, zero look-ahead, -1 dBFS ceiling.
        float ceiling=peak>.89125f?.89125f/peak:1;
        s->limit=fminf(ceiling,s->limit+rel*(1-s->limit));
        for(int j=0;j<6;j++)s->port[MAIN_L+j][i]=out[j]*s->limit*s->gate;
        if(s->valid<s->size)s->valid++;
        if(++s->pos==s->size)s->pos=0;
        if(++s->fxpos==s->fxsize)s->fxpos=0;
    }
}
static const Descriptor plugin={
    57019,"dualstage",6,"Dual Audio Stage","Dual Audio","None",PORTS,
    types,names,hints,NULL,create,connect_port,activate,render,NULL,NULL,NULL,free
};
const Descriptor *ladspa_descriptor(unsigned long index){return index?NULL:&plugin;}
