"""Measure concrete pixels, classify salient objects, and aggregate video samples."""
from functools import lru_cache
import io
import warnings

import numpy as np
from PIL import Image, ImageOps

from contextual import ASSETS, make, model_session

Image.MAX_IMAGE_PIXELS = 4_000_000
MEAN = np.array([.485,.456,.406],dtype=np.float32)
STD = np.array([.229,.224,.225],dtype=np.float32)
SCENES = {
 "snow":("cold","ambient"),"ice":("cold","ambient"),"glacier":("cold","ambient"),
 "alp":("cold","ambient"),"mountain":("ambient","orchestral"),"valley":("ambient","calm"),
 "lakeside":("calm","ambient"),"seashore":("calm","warm"),"beach":("warm","bright"),
 "sandbar":("warm","bright"),"volcano":("dark","energetic"),"forest":("ambient","folk"),
 "coral":("bright","ambient"),"streetcar":("electronic","night"),"traffic light":("electronic",),
 "fire engine":("energetic",),"sports car":("energetic","electronic"),"ski":("cold","energetic"),
 "grand piano":("piano",),"acoustic guitar":("folk",),"electric guitar":("rock",),
 "violin":("orchestral",),"sax":("jazz",),"drum":("energetic",),
}


@lru_cache(maxsize=1)
def vision():
    if not (ASSETS/"mobilenetv2-12.onnx").is_file():
        raise FileNotFoundError("MobileNetV2 model is missing")
    return model_session("mobilenetv2-12.onnx"), (ASSETS/"imagenet_classes.txt").read_text().splitlines()


def load_image(data):
    with warnings.catch_warnings():
        warnings.simplefilter("error",Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(data)) as img:
                return ImageOps.exif_transpose(img).convert("RGB")
        except (OSError, Image.DecompressionBombWarning, Image.DecompressionBombError) as err:
            raise ValueError("Изображение не читается или превышает ограничение размера.") from err


def detect(images):
    session,labels = vision()
    batch = []
    for img in images:
        square = ImageOps.pad(img,(224,224),color=(115,115,115))
        rgb = np.asarray(square,dtype=np.float32)/255
        batch.append(((rgb-MEAN)/STD).transpose(2,0,1))
    records = []
    for img in batch:
        pred = session.run(None,{session.get_inputs()[0].name:img[None]})[0].reshape(len(labels))
        if abs(float(pred.sum())-1)>.02 or pred.min()<0:
            norm=np.exp(pred-pred.max())
            pred=norm/norm.sum()
        for index in np.argsort(pred)[-3:][::-1]:
            if pred[index]>=.12:
                records.append((labels[index],float(pred[index])))
    best={}
    for label,confidence in records:
        best[label]=max(best.get(label,0),confidence)
    return dict(sorted(best.items(),key=lambda x:-x[1])[:5])


def analyze_visual(frames, kind, audio=None, time_step=None):
    if not 1<=len(frames)<=7:
        raise ValueError("Нужно от одного до семи кадров.")
    images=[load_image(img) for img in frames]
    sequence=np.stack([np.asarray(img.resize((48,48)),dtype=np.float32)/255 for img in images])
    luma=sequence @ np.array([.2126,.7152,.0722])
    light=float(luma.mean())
    saturation=float(np.mean(sequence.max(axis=-1)-sequence.min(axis=-1)))
    warmth=float(np.mean(sequence[...,0]-sequence[...,2]))
    colors={}
    if light < .32:
        colors.update(dark=min(1,(.5-light)*2.8),night=.68,ambient=.73)
    if light > .58:
        colors.update(bright=min(1,(light-.43)*2.9),energetic=.45)
    if warmth < -.04:
        colors["cold"]=min(1,-warmth*4+.42)
    if warmth > .08:
        colors["warm"]=min(1,warmth*3+.4)
    if saturation < .19:
        colors.update(calm=.6,melancholy=.51)
    if saturation > .42:
        colors["energetic"]=max(.65,colors.get("energetic",0))
    colors.setdefault("ambient",.35)
    warnings_out=[]
    try:
        labels=detect(images)
    except Exception:
        # Object inference is optional; the measured color and motion remain usable.
        labels={}
        warnings_out.append("Распознавание объектов недоступно. Учитываются цвета, свет и изменения кадров.")
    for label,score in labels.items():
        for stem,tags in SCENES.items():
            if stem in label.lower():
                for tag in tags:
                    colors[tag]=max(colors.get(tag,0),min(.9,.35+score))
    motion=None
    scene_change=None
    if kind=="video" and len(images)>1:
        steps=np.mean(np.abs(sequence[1:]-sequence[:-1]),axis=(1,2,3))
        scene_change=float(np.median(steps))
        if time_step is not None and .04 <= time_step <= 1.5:
            motion=float(steps[-1])
        dynamics=max(scene_change*.7,motion or 0)
        if dynamics > .11:
            colors["energetic"]=max(colors.get("energetic",0),min(1,.46+2*dynamics))
        elif dynamics < .05:
            colors["calm"]=max(.63,colors.get("calm",0))
    details=f"Яркость {round(light*100)}%, насыщенность {round(saturation*100)}%"
    if kind=="video":
        details+=f" · {len(images)} кадров"
        if motion is not None:
            details+=f" · изменение соседних кадров {round(motion*100)}%"
    context=make(colors,details,objects=[{"label":k,"score":round(v,2)} for k,v in labels.items()],
                 warnings=warnings_out,frames=len(images),motion=motion,scene_change=scene_change)
    if kind=="video" and audio:
        context["audio"]=audio
    return context
