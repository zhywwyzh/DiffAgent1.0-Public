"""Reviewed ROS XY layout limits, including continuous path clearance."""
import copy
import math


def point_distance(p,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1];length=dx*dx+dy*dy
    t=max(0.,min(1.,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/length)) if length else 0.
    return math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)


def crosses(a,b,c,d):
    def cross(p,q,r):return(q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])
    x,y,u,v=cross(a,b,c),cross(a,b,d),cross(c,d,a),cross(c,d,b)
    if x*y<0 and u*v<0:return True
    return any(abs(k)<1e-9 and point_distance(p,q,r)<1e-9 for k,p,q,r in
               ((x,c,a,b),(y,d,a,b),(u,a,c,d),(v,b,c,d)))


def allowed(p,domain):
    polygon=domain['polygon_xy'];inside=False;x,y=p[:2]
    for a,b in zip(polygon,polygon[1:]+polygon[:1]):
        if (a[1]>y)!=(b[1]>y) and x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:inside=not inside
    return inside and domain['height_range_m'][0]<=p[2]<=domain['height_range_m'][1] and all(
        point_distance(p,a,b)+1e-6>=domain['boundary_margin_m'] for a,b in zip(polygon,polygon[1:]+polygon[:1]))


def path_allowed(points,domain):
    if not points or not all(allowed(p,domain) for p in points):return False
    polygon=domain['polygon_xy'];edges=list(zip(polygon,polygon[1:]+polygon[:1]))
    for a,b in zip(points,points[1:]):
        for c,d in edges:
            if crosses(a,b,c,d):return False
            if min(point_distance(a,c,d),point_distance(b,c,d),point_distance(c,a,b),point_distance(d,a,b))+1e-6<domain['boundary_margin_m']:return False
    return True


def restrict_probe(probe,domain):
    data=copy.deepcopy(probe);nodes=data['nodes'];width=data['width']
    def position(i):return [nodes[i]['position'][k] for k in 'xyz']
    for i,node in enumerate(nodes):node['free']=node['free'] and allowed(position(i),domain)
    offsets=(1,width+1,width,width-1,-1,-width-1,-width,-width+1)
    for i,node in enumerate(nodes):
        mask=0
        if node['free']:
            for k,delta in enumerate(offsets):
                j=i+delta
                if node['edges']&(1<<k) and 0<=j<len(nodes) and nodes[j]['free'] and path_allowed([position(i),position(j)],domain):mask|=1<<k
        node['edges']=mask
    for target in data['targets']:
        for key in ('starts','goals'):target[key]=[i for i in target[key] if nodes[i]['free']]
    return data
