"""Deterministic procedural backgrounds, no external assets or models."""
import math, random
from PIL import ImageDraw
from shared.templates import CATALOG

def paint(im,k,t,energy=0):
    w,h=im.size; d=ImageDraw.Draw(im,'RGBA'); rng=random.Random(82)
    c=CATALOG[k]['highlight']; s=math.sin
    def dots(n,speed,rmax):
        for i in range(n):
            x=rng.randrange(w); y=(rng.randrange(h)+t*speed*(1+i%3*.2))%h; r=1+i%rmax
            d.ellipse((x-r,y-r,x+r,y+r),fill=(*c,70+i%100))
    if k=='rainy_window':
        for i in range(100):
            x=rng.randrange(w); y=(rng.randrange(h)+t*(70+i%30))%h
            d.line((x,y,x-5,y+25+i%25),fill=(170,210,230,100),width=2)
        d.line((w*.15,0,w*.15,h),fill=(12,20,30,220),width=12)
    elif k=='cosmic_universe':
        dots(160,5,3)
        d.ellipse((w*.53,h*.63,w*.93,h*.86),fill=(95,65,155,230)); d.ellipse((w*.45,h*.69,w*.99,h*.79),outline=(*c,160),width=5)
    elif k=='graffiti_streets':
        for y in range(0,h,55):
            for x in range(-70,w,100):
                xx=x+(y//55%2)*50; d.rectangle((xx,y,xx+96,y+51),outline=(20,20,25,160),width=3)
        for i in range(14):
            x=rng.randrange(w); y=rng.randrange(h); d.line([(x,y),(x+80,y-40),(x+20,y+65)],fill=(*c,100),width=8+i%9)
    elif k=='inferno':
        for i in range(20):
            x=i*w/19; a=100+80*(1+s(t*3+i))+energy*100
            d.polygon([(x-45,h),(x+15,h-a),(x+45,h)],fill=(255,70+i%3*45,15,150))
        dots(100,-90,4)
    elif k=='dreamland':
        for i in range(25):
            x=(rng.randrange(w)+t*12)%w; y=rng.randrange(h); d.ellipse((x-100,y-40,x+100,y+40),fill=(255,205,235,38))
    elif k=='retro_vhs':
        d.rounded_rectangle((25,65,w-25,h-65),radius=35,outline=(*c,150),width=5)
        for y in range(0,h,7):d.line((0,y,w,y),fill=(0,0,0,60))
        y=int(t*90)%h; d.rectangle((0,y,w,y+12),fill=(*c,65))
    elif k in ('tropical_jungle','enchanted_forest'):
        for i in range(13):
            x=i*w/12; lean=15*s(t+i); d.line((x,h,x+lean,0),fill=(15,35,25,150),width=12+i%4*5)
            for j in range(4):
                y=(i*97+j*210)%h; d.ellipse((x-65+lean,y,x+65+lean,y+35),fill=(40,125 if k=='tropical_jungle' else 85,55,150))
        dots(45,-12,3)
    elif k=='black_white':
        for i in range(18):
            x=rng.randrange(w); y=rng.randrange(h); d.ellipse((x-100,y-70,x+100,y+70),fill=(190,190,190,20))
        dots(150,19,2)
    elif k=='gold_diamonds':
        for i in range(12):
            x=rng.randrange(w); y=rng.randrange(h); r=15+i%4*9; d.polygon([(x,y-r),(x+r,y),(x,y+r),(x-r,y)],outline=(*c,180),width=3)
        dots(100,-20,3)
    elif k=='desert_mirage':
        for i in range(5):
            y=h*.48+i*h*.13; pts=[(x,y+45*s(x/w*5+i+t*.12)) for x in range(0,w+10,10)]; d.polygon(pts+[(w,h),(0,h)],fill=(185-i*20,105-i*12,60-i*5,255))
        dots(70,12,2)
    elif k=='underwater':
        for i in range(7):
            x=w*.5+i*40-120; d.polygon([(x,0),(x+30,0),(x+100*s(t*.3+i),h)],fill=(110,240,255,22))
        for i in range(50):
            x=rng.randrange(w); y=(rng.randrange(h)-t*35)%h; r=3+i%12; d.ellipse((x-r,y-r,x+r,y+r),outline=(*c,100),width=2)
    elif k=='digital_glitch':
        for i in range(30):
            x=rng.randrange(w); y=(rng.randrange(h)+int(t*30)*(i%3))%h; d.rectangle((x,y,x+30+i%8*15,y+3+i%7),fill=(*((80,240,220) if i%2 else (230,55,150)),80+int(energy*80)))
    elif k=='memory_lane':
        for i in range(5):
            x=rng.randrange(w-120); y=rng.randrange(h-160); d.rectangle((x,y,x+120,y+155),fill=(235,218,185,190)); d.rectangle((x+9,y+9,x+111,y+116),fill=(105,85,75,255)); d.line((x+20,y+135,x+90,y+135),fill=(90,65,50,150),width=2)
        dots(50,8,2)
    elif k=='frozen_world':
        for i in range(5):
            x=i*w/4; d.polygon([(x-150,h),(x,h*.48+i%2*90),(x+180,h)],fill=(100+i*15,145+i*12,185+i*10,220))
        dots(140,40,4)
    elif k=='psychedelic_waves':
        for i in range(18):
            y=i*h/17; pts=[(x,y+65*s(x*.014+t+i*.7)) for x in range(0,w+8,8)]; d.line(pts,fill=(int(130+120*s(i)),int(130+120*s(i+2)),int(130+120*s(i+4)),170),width=12+int(energy*10))
    return im
