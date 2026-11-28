"""Original annular notch spacing and independently acquired indexed-stamp readings."""
import numpy as np

from .colour import luminance_from_frame
from .cover import share
from .spatial import image_points, rectangle
from .values import InputError, integer, mapping, sequence, text_value


SECTORS=12
MODES=("spacing","indexed")
TRACKS=("ring","locator","stamp")


def box_for(frame,options):
    height,width=frame.shape
    bounds=options.get("points") or [[width*.17,height*.18],[width*.83,height*.82]]
    yy,xx=rectangle(bounds,frame.shape)
    return [int(xx.start),int(yy.start),int(xx.stop)-1,int(yy.stop)-1]


def box_members(shape,bounds):
    left,top,right,bottom=bounds
    mask=np.zeros(shape,dtype=bool)
    mask[top:bottom+1,left:right+1]=True
    return mask,[[left,top],[right,top],[right,bottom],[left,bottom]]


def checked_box(frame,raw):
    left,top,right,bottom=sequence(raw,"Saved detector bounds",4,4)
    height,width=frame.shape
    left=integer(left,"Original left",0,width-1)
    top=integer(top,"Original top",0,height-1)
    right=integer(right,"Original right",left,width-1)
    bottom=integer(bottom,"Original bottom",top,height-1)
    return [left,top,right,bottom]


def same_grid(current,reference):
    if current.shape!=reference.shape or current.metadata.orientation!=reference.metadata.orientation:
        raise InputError("Use the same annular detector orientation and raster.")
    if abs(current.metadata.mm_per_pixel/reference.metadata.mm_per_pixel-1)>.005:
        raise InputError("Use the saved detector spacing.")


def scope_planes(frame,bounds):
    scope,outline=box_members(frame.shape,bounds)
    light,valid=luminance_from_frame(frame)
    return scope,outline,light,scope&valid


def coverage(scope,observed):
    return {"window_pixels":int(scope.sum()),"observed_pixels":int(observed.sum()),
            "original_coverage":share(observed.sum(),scope.sum())}


def native_pixel(frame,light,x,y):
    seen=bool(frame.valid[y,x])
    return {"x":x,"y":y,"original":seen,"rgb":frame.rgb[y,x].astype(int).tolist() if seen else None,
            "linear_light":float(light[y,x]) if seen else None}


def indicated(pixel,color,gap):
    values=pixel["rgb"]
    if values is None:
        return None
    return values[color]-max(v for i,v in enumerate(values) if i!=color)>=gap


def annular_geometry(frame,bounds,options):
    left,top,right,bottom=bounds
    default={key:round(top+(bottom-top)*k) for key,k in zip(TRACKS,(.28,.47,.67))}
    named=mapping(options.get("track_rows",default),"Annular original reading rows")
    if set(named)!=set(TRACKS):
        raise InputError("Provide the ring, locator, and stamp original tracks.")
    rows={name:integer(named[name],"Original read row",top,bottom) for name in TRACKS}
    if len(set(rows.values()))!=len(TRACKS):
        raise InputError("Use separate original read tracks.")
    x=integer(options.get("first_column",round(left+(right-left)*.27)),"First calibrated sector",left,right)
    pitch=integer(options.get("sector_pitch",1),"Original pixel steps per sector",1,100)
    if x+(SECTORS-1)*pitch>right:
        raise InputError("Keep all twelve registered sector positions within the original sample.")
    defaults=[[round(left+(right-left)*k),bottom-2] for k in (.64,.81)]
    sites=np.rint(image_points(options.get("mode_sites") or defaults,frame.shape,"Actual optical insert marks",2,2)).astype(int)
    if len({tuple(p) for p in sites})!=2 or any(not(left<=cx<=right and top<=cy<=bottom) for cx,cy in sites):
        raise InputError("Use two different original insert marks inside the scope.")
    gap=integer(options.get("marker_gap",60),"Marker colour separation",1,240)
    return rows,x,pitch,sites.tolist(),gap


def read_tracks(frame,light,geometry):
    rows,first,pitch,_,gap=geometry
    tracks={}
    for name,y in rows.items():
        data=[]
        for sector in range(SECTORS):
            site=native_pixel(frame,light,first+sector*pitch,y)
            codes={"locator_red":indicated(site,0,gap),"locator_blue":indicated(site,2,gap)} if name=="locator" else {"positive":indicated(site,1,gap)}
            data.append({**site,"sector":sector,**codes})
        tracks[name]=data
    return tracks


def circular_signature(notch):
    if not all(a["original"] for a in notch):
        return None
    activity=[a["positive"] for a in notch]
    return [sum(bool(v and activity[(i+lag)%SECTORS]) for i,v in enumerate(activity))
            for lag in range(SECTORS)]


def mode_flags(frame,light,geometry):
    _,_,_,sites,gap=geometry
    result={}
    for key,(x,y) in zip(MODES,sites):
        point=native_pixel(frame,light,x,y)
        result[key]={**point,"present":indicated(point,0,gap)}
    return result


def track_stats(tracks,signature):
    return {"spacing_profile":signature,"ring_seen":sum(a["original"] for a in tracks["ring"]),
            "locator_red_seen":sum(a["locator_red"] is True for a in tracks["locator"]),
            "locator_blue_seen":sum(a["locator_blue"] is True for a in tracks["locator"]),
            "stamp_positive_seen":sum(a["positive"] is True for a in tracks["stamp"]),
            "stamp_sites_seen":sum(a["original"] for a in tracks["stamp"])}


def make_planes(frame,scope,light,measured,tracks):
    selected=np.zeros(frame.shape,dtype=bool)
    for samples in tracks.values():
        for cell in samples:
            selected[cell["y"],cell["x"]]=cell["original"]
    return {"main":np.where(measured,light,np.nan),"support":measured,"selection":selected,"uncertain":scope&~measured}


def signature_ledger(frame,options):
    bounds=box_for(frame,options)
    scope,outline,light,measured=scope_planes(frame,bounds)
    geometry=annular_geometry(frame,bounds,options)
    tracks=read_tracks(frame,light,geometry)
    signature=circular_signature(tracks["ring"])
    rows,first,pitch,sites,gap=geometry
    origin=integer(options.get("indexed_origin",0),"Original locator sector index",0,SECTORS-1)
    extent=integer(options.get("indexed_extent",5),"Size of the indexed local template",2,SECTORS-1)
    selected=options.get("recorded_mode","spacing")
    if selected not in MODES:
        raise InputError("Use the spacing or indexed insert.")
    label=text_value(options.get("worksheet_label","Marked ring"),"Annular worksheet",60)
    local=[(origin+x)%SECTORS for x in range(extent)]
    return {
        "title":"Ring spacing ledger","annotation":outline,"native_tracks":tracks,
        "statistics":{**coverage(scope,measured),**track_stats(tracks,signature)},
        "guidance":{"worksheet_label":label,"recorded_mode":selected,"bounds_xyxy":bounds,"grid":list(frame.shape),
                    "orientation":frame.metadata.orientation,"source_scale_mm":frame.metadata.mm_per_pixel,
                    "track_rows":rows,"first_column":first,"sector_pitch":pitch,"mode_sites":sites,"marker_gap":gap,
                    "reference_signature":signature,"indexed_origin":origin,"indexed_extent":extent,
                    "reference_indexed_stamp":[tracks["stamp"][i]["positive"] for i in local]},
        "legend":"Records actual annular notch spacing and the native labelled local stamp.",
    },make_planes(frame,scope,light,measured,tracks)


def stamp_receipt(frame,options):
    guide=options.get("ring_finding")
    if guide:
        if guide.get("grid")!=list(frame.shape) or guide.get("orientation")!=frame.metadata.orientation:
            raise InputError("Choose the saved annular raster of this receipt.")
        if abs(float(guide.get("source_scale_mm",0))/frame.metadata.mm_per_pixel-1)>.005:
            raise InputError("Keep the detector spacing of the saved ring.")
    bounds=checked_box(frame,guide["bounds_xyxy"]) if guide else box_for(frame,options)
    scope,outline,light,measured=scope_planes(frame,bounds)
    geometry=annular_geometry(frame,bounds,guide or options)
    tracks=read_tracks(frame,light,geometry)
    flags=mode_flags(frame,light,geometry)
    selected=[key for key,state in flags.items() if state["present"] is True]
    return {
        "title":"Ring stamp receipt","annotation":outline,"native_tracks":tracks,"actual_insert_marks":flags,
        "statistics":{**coverage(scope,measured),**track_stats(tracks,circular_signature(tracks["ring"])),
                      "observed_insert":selected[0] if len(selected)==1 else None},
        "legend":"Reads the actual insert marks, native spacing observations and separate locator and stamp tracks.",
    },make_planes(frame,scope,light,measured,tracks)


def native_ring_row(frame,options):
    bounds=box_for(frame,options)
    left,top,right,bottom=bounds
    y=integer(options.get("row",(top+bottom)//2),"Original proof row",top,bottom)
    scope,outline,light,measured=scope_planes(frame,[left,y,right,y])
    return {
        "title":"Native ring row","annotation":outline,"statistics":coverage(scope,measured),
        "profile":[native_pixel(frame,light,x,y) for x in range(left,right+1)],
        "legend":"Shows original detector values and their actual observation support.",
    }, {"main":np.where(measured,light,np.nan),"support":measured,"selection":measured,"uncertain":scope&~measured}
