#!/usr/bin/env python3
"""Render manuscript-width SVG and vector PDF with 600-dpi PNG previews."""
import ctypes as C
from html import escape
import json
from math import cos, sin, tau
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
COLOURS=("#0072B2","#D55E00","#008060")
DASH=("",' stroke-dasharray="4 2"',' stroke-dasharray="1 2"')
INK="#19232D"


def text(x,y,value,size=8,anchor="middle",weight="normal",fill=INK):
    return f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-weight="{weight}" fill="{fill}">{escape(str(value))}</text>'


def line(a,b,colour,width=1,extra=""):
    return f'<line x1="{a[0]:.3f}" y1="{a[1]:.3f}" x2="{b[0]:.3f}" y2="{b[1]:.3f}" stroke="{colour}" stroke-width="{width}"{extra}/>'


def svg(title,description,h,parts):
    return "\n".join([f'<svg xmlns="http://www.w3.org/2000/svg" width="252pt" height="{h}pt" viewBox="0 0 252 {h}" role="img">',
            f'<title>{escape(title)}</title><desc>{escape(description)}</desc>',
            f'<rect width="252" height="{h}" fill="white"/>',
            '<g font-family="DejaVu Sans, sans-serif">',*parts,'</g></svg>'])+"\n"


def radar(title, group):
    center=(126,110)
    radius=77
    def unit(axis):
        a=tau*axis/9
        return sin(a),-cos(a)
    def point(i,f,offset=0):
        x,y=unit(i)
        return center[0]+radius*f*x-offset*y,center[1]+radius*f*y+offset*x
    body=[text(126,14,title,11,weight="bold")]
    for value in (0.25,0.5,0.75,1):
        p=" ".join(f"{x:.3f},{y:.3f}" for x,y in (point(i,value) for i in range(9)))
        body.append(f'<polygon points="{p}" fill="none" stroke="#C9D0D6" stroke-width="0.5"/>')
        x,y=point(0,value)
        body.append(text(round(x+7,1),round(y+5,1),f"{value:g}",5.3,"start",fill="#5B6470"))
    for i in range(9):
        body.append(line(center,point(i,1),"#CFD5DB",0.5))
        x,y=point(i,1.14)
        body.append(text(round(x,1),round(y+2.6,1),f"D{i+1:02}",7.4,weight="bold"))
    for j,item in enumerate(group):
        colour=COLOURS[j]
        rows=item["metrics"]
        assert [x["metric"] for x in rows]==[f"D{i:02}" for i in range(1,10)]
        for i,row in enumerate(rows):
            next_row=rows[(i+1)%9]
            if any(r["normalized"] is None or r["status"] in {"conditional","bounds_only"} for r in (row,next_row)):
                continue
            body.append(line(point(i,row["normalized"]),point((i+1)%9,next_row["normalized"]),colour,1.3,DASH[j]))
        for i,row in enumerate(rows):
            value=row["normalized"]
            conditional=row["status"] in {"conditional","bounds_only"}
            offset=(j-(len(group)-1)/2)*3.1 if conditional else 0
            if conditional:
                lo,hi=row["macro"]["bounds"]
                a,b=point(i,lo,offset),point(i,hi,offset)
                body.append(line(a,b,colour,1.25))
                for f in (lo,hi):
                    body.append(line(point(i,f,offset-2),point(i,f,offset+2),colour,.9))
            if value is not None:
                x,y=point(i,value,offset)
                fill="white" if conditional else colour
                body.append(f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{2.2 if conditional else 1.15}" fill="{fill}" stroke="{colour}" stroke-width=".8"/>')
        y=207+13*j
        body.extend([line((43,y),(62,y),colour,1.35,DASH[j]),text(68,y+2.7,item["label"],8.3,"start")])
    body.append(text(126,253,"D08: open marker = conditional; whisker = identification bounds",6.5))
    return svg(title,"Nine axes share the frozen zero-to-one scale. D08 interval marks are offset tangentially to separate series.",263,body)


def quota_figure(quotas):
    fields=("direct","chain","star","tree","cycle_or_triangle","unary","multi","total")
    names=("Direct","Chain","Star","Tree","Cycle / triangle","Unary","Multi-column","Total")
    order=("Chain-oriented unary","Relational","Balanced")
    body=[text(126,14,"Requested and realized quotas",11,weight="bold"),
          text(126,29,"Counts of distinct references  ·  requested / realized",7.5)]
    for j,name in enumerate(order):
        x=91+55*j
        top="Chain-oriented" if j==0 else name
        body.append(text(x,47,top,7.3,weight="bold",fill=COLOURS[j]))
        if j==0: body.append(text(x,57,"unary",7.3,weight="bold",fill=COLOURS[j]))
    for i,(field,label) in enumerate(zip(fields,names)):
        y=70+i*18
        if i in (0,5,7):
            body.append(line((9,y-9),(244,y-9),"#B8C2CB",.6))
        body.append(text(10,y+3,label,7.5,"start",weight="bold" if i==7 else "normal"))
        for j,name in enumerate(order):
            x=91+55*j
            target=quotas[name]["requested"][field]
            actual=quotas[name]["realized"].get(field,0)
            body.append(text(x,y+3,f"{target} / {actual}",8.2,weight="bold" if i==7 else "normal"))
            body.append(line((x-19,y+6),(x+19,y+6),"#E7EBEF",1.3))
            if actual:
                body.append(line((x-19,y+6),(x-19+.38*actual,y+6),COLOURS[j],1.3))
    return svg("Requested and realized quotas","The first and second integers in each cell are requested and realized counts. Coloured bars show realized counts on a common zero to 100 scale.",212,body)


def vector_pdf(svg_file,pdf_file,height):
    rsvg=C.CDLL("librsvg-2.so.2")
    cairo=C.CDLL("libcairo.so.2")
    gobject=C.CDLL("libgobject-2.0.so.0")
    ptr=C.c_void_p
    def bind(lib,name,result,*args):
        f=getattr(lib,name)
        f.restype,f.argtypes=result,args
        return f
    class Rect(C.Structure):
        _fields_=[(name,C.c_double) for name in ("x","y","width","height")]
    handle=bind(rsvg,"rsvg_handle_new_from_file",ptr,C.c_char_p,ptr)(str(svg_file).encode(),None)
    assert handle
    surface=bind(cairo,"cairo_pdf_surface_create",ptr,C.c_char_p,C.c_double,C.c_double)(str(pdf_file).encode(),252,height)
    context=bind(cairo,"cairo_create",ptr,ptr)(surface)
    try:
        assert bind(rsvg,"rsvg_handle_render_document",C.c_int,ptr,ptr,C.POINTER(Rect),ptr)(
            handle,context,C.byref(Rect(0,0,252,height)),None)
        bind(cairo,"cairo_show_page",None,ptr)(context)
        bind(cairo,"cairo_surface_finish",None,ptr)(surface)
        assert not bind(cairo,"cairo_surface_status",C.c_int,ptr)(surface)
    finally:
        bind(cairo,"cairo_destroy",None,ptr)(context)
        bind(cairo,"cairo_surface_destroy",None,ptr)(surface)
        bind(gobject,"g_object_unref",None,ptr)(handle)


def main():
    data=json.loads((ROOT/"figure-data.json").read_bytes())
    for name,height,document in (
            ("cross-domain-radar",263,radar("Cross-domain dataset profiles",data["radars"]["cross_domain"])),
            ("controllability-radar",263,radar("Controlled dataset profiles",data["radars"]["controllability"])),
            ("quota-attainment",212,quota_figure(data["quotas"]))):
        stem=ROOT/"figures"/name
        source,pdf=stem.with_suffix(".svg"),stem.with_suffix(".pdf")
        source.write_text(document)
        vector_pdf(source,pdf,height)
        subprocess.run(["pdftoppm","-r","600","-png","-singlefile",str(pdf),str(stem)],check=True)

if __name__=="__main__":
    main()
