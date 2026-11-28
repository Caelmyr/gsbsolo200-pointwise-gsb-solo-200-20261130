"""Procedural annular sector registers and independently captured proof receipts."""
from datetime import datetime, timedelta, timezone

import numpy as np
from PIL import Image, ImageDraw

from .frame import Frame, Scene


WIDTH, HEIGHT = 466, 288
TRAINING_SOURCE = "notchfolio-annular-j16-v1"
TRAINING_LABEL = "J-16 · Annular notches and indexed stamp receipts"


def ring_photo(index):
    y,x=np.indices((HEIGHT,WIDTH))
    chart=np.full((HEIGHT,WIDTH,3),[55,63,60],dtype=float)
    stock=(x>=42)&(x<=427)&(y>=39)&(y<=248)
    grain=2.1*np.sin(x/12)+3.3*np.cos((x+y)/17)+2*np.cos(y/15)
    chart[stock]=[209,203,192]
    chart[stock]+=grain[stock,None]
    neutral,green,red,blue=([133,127,121],[46,187,59],[202,64,53],[58,76,206])
    for row in (101,133,168):
        area=(x>=156)&(x<=178)&(abs(y-row)<=4)
        chart[area]=neutral
    ring=(0,1,4,6) if index==0 else (0,1,3,7) if index==1 else ()
    r,b=((0,),(1,)) if index==0 else ((3,7),(4,6)) if index==2 else ((),())
    stamp=(0,1,4) if index==0 else (3,4,7) if index==2 else ()
    for py, marks, code in ((101,ring,green),(133,r,red),(133,b,blue),(168,stamp,green)):
        for sector in marks:
            chart[(x==161+sector)&(y==py)]=code
    if index in (1,2):
        for at in (285,342):
            chart[(x==at)&(y==222)]=red if at==(285 if index==1 else 342) else neutral
    dark=(x-79)**2+(y-188)**2<70
    chart[dark]=[64,65,58]
    for col,color in ((76,[53,101,152]),(387,[163,91,61]),(409,[101,140,114])):
        chart[(abs(x-col)<8)&(y>=52)&(y<=61)]=color
    image=Image.fromarray(np.rint(chart.clip(0,255)).astype(np.uint8))
    pen=ImageDraw.Draw(image)
    pen.text((85,49),"J-16 / ANNULAR INSPECTION CARD",fill=(69,73,60))
    pen.text((105,232),"NATIVE NOTCHES   /   REGISTERED INDEX KEY",fill=(69,73,60))
    return np.asarray(image)


def survey_frames():
    when=datetime(2026,11,28,9,0,tzinfo=timezone.utc)
    labels=("J-16 · Original ring register","J-16 · Full spacing receipt","J-16 · Local stamp receipt",
            "J-16 · Ring stock reference")
    frames=[]
    for index,name in enumerate(labels):
        native=np.ones((HEIGHT,WIDTH),dtype=bool)
        if index==1:
            native[133,161:173]=False
            native[168,161:173]=False
        if index==2:
            native[101,161:173]=False
            native[133,161:163]=False
            native[168,161:163]=False
        scene=Scene.read({
            "name":name,"captured_at":(when+timedelta(minutes=index*5)).isoformat(),
            "orientation":"upright","light_mode":"reflected","instrument":"J-16 registered annular specimen",
            "specimen_kind":"ring-register" if index==0 else "stamp-receipt" if index<3 else "ring-stock",
            "specimen_part":"ring-field","mm_per_pixel":.1,
            "notes":"Procedural separate notch, locator and stamp readings with independent source support.",
        },synthetic=True)
        frames.append(Frame(ring_photo(index),native,scene))
    return frames
