"""Versioned, local, synthetic low-altitude graph shared by all aircraft of a run.

Only terminals are appended after creation. A new merchant never moves a junction,
renumbers an old airway or creates a shortcut through another merchant's pad.
"""
from heapq import heappop, heappush
from math import dist

from backend.fulfillment.routing import LANES

LAYERS = (120, 160, 200)
VERSION = 2


def cruise_altitude(index):
    return LAYERS[index % len(LAYERS)]


def initial_state():
    return dict(version=VERSION, revision=0, closed=[], reroutes=0, commands={},
                optimization=dict(waves=0, evaluated=0, limited=False, assigned=0,
                                  greedy_assigned=0, distance_m=0., greedy_distance_m=0.))


class AirwayGraph:
    def __init__(self, run):
        self.points, self.kinds, self.terminals = {}, {}, {}
        self.edges, self.links, self.cache = {}, {}, {}
        self.frame, self.blocks = run.frame, run.scene['blocks']
        self.version = run.rolling['airways']['version']
        if self.version not in (1, VERSION):
            raise ValueError('不支持的城市航网版本')
        self.access_lanes = (('direct','express','eco','direct') if self.version == 1
                             else ('direct','eco','express','direct'))
        anchors = [(p,'base') for p in run.scene['homes']]
        anchors += [(run.continuous['origins'][d['id']],'origin') for d in run.scene['drones']]
        for order in run.scene['orders']:
            anchors.extend(((order['pickup'],'pickup'),(order['dropoff'],'dropoff')))
        # The initial observation fixes the extent. Later insertions connect
        # to that backbone even when the new terminal lies outside its bounds.
        def radius(index):
            return min(9990, max(600, max(abs(p[index]) for p,_ in anchors)+240))
        width, height = radius(0), radius(1)
        grid = {}
        for i in range(7):
            for j in range(5):
                p = (width*(i-3)/3, height*(j-2)/2)
                if any(b.contains(p) for b in self.blocks):
                    continue
                node = grid[i,j] = self._node(p, 'junction')
                # V1 tied the two cardinal directions to individual lane types.
                # Alternate parallel routes instead, keeping both directions
                # available under a lane closure. V1 checkpoints retain their
                # old assignments, flight costs and edge identifiers.
                vertical = 'direct' if self.version >= 2 and i%2 else 'eco'
                horizontal = 'eco' if self.version >= 2 and j%2 else 'direct'
                for dx,dy,lane in ((0,-1,vertical),(-1,0,horizontal),(-1,-1,'express'),(-1,1,'express')):
                    other = grid.get((i+dx,j+dy))
                    if other:
                        # A subset of diagonal express links is reserved for
                        # upper layers. Physical blocks exclude every layer.
                        floor = 160 if lane=='express' and (i+j)%3==0 else 120
                        self._link(node,other,lane,floor)
        self.junctions = tuple(grid.values())
        self.lookup = {self.key(xy):node for node,xy in self.points.items()}
        for point,kind in anchors:
            self.connect(point, kind)
        for item in run.rolling['inputs']:
            self.connect(item['pickup'],'pickup')
            self.connect(item['dropoff'],'dropoff')

    @staticmethod
    def key(p):
        return tuple(round(x,6) for x in p)

    def _node(self, xy, kind):
        name = f'N{len(self.points)+1:03}'
        self.points[name], self.kinds[name], self.links[name] = tuple(xy), kind, []
        return name

    def _link(self, u, v, lane, floor=120):
        p,q = self.points[u], self.points[v]
        if any(block.crosses(p,q) for block in self.blocks):
            return False
        key = f'E{len(self.edges)+1:03}'
        self.edges[key] = dict(id=key,a=u,b=v,distance_m=dist(p,q),lane=lane,min_alt=floor)
        self.links[u].append((v,key))
        self.links[v].append((u,key))
        return True

    def connect(self, xy, kind):
        key = self.key(xy)
        if key in self.lookup:
            node = self.lookup[key]
            if self.kinds[node]=='junction':
                self.kinds[node] = kind
            return node
        if any(block.contains(xy) for block in self.blocks):
            raise ValueError('取送点位于城市障碍或禁飞区内')
        nearby = sorted(self.junctions,key=lambda j:dist(xy,self.points[j]))
        node = self._node(xy,kind)
        for other in nearby:
            count = len(self.links[node])
            if count==4:
                break
            self._link(node, other, self.access_lanes[count])
        if not self.links[node]:
            self.points.pop(node)
            self.kinds.pop(node)
            self.links.pop(node)
            raise ValueError('取送点无法接入城市航网')
        self.lookup[key] = node
        self.terminals[node] = kind
        return node

    def node(self, xy):
        return self.lookup[self.key(xy)]

    def path(self, source, target, alt, closures, goal='distance', banned=''):
        """Shortest admissible sequence of (node, inbound edge) on this flight layer."""
        key = source,target,alt,tuple(closures),goal,banned
        if key in self.cache:
            return self.cache[key]
        queue, best, parent = [(0.,source)], {source:0.}, {}
        while queue:
            cost, node = heappop(queue)
            if cost > best[node]:
                continue
            if node==target:
                path = []
                while node != source:
                    prev,link = parent[node]
                    path.append((node,link))
                    node = prev
                if len(self.cache)>=4096:
                    self.cache.clear()
                self.cache[key] = tuple(reversed(path))
                return self.cache[key]
            for nxt,link in self.links[node]:
                edge = self.edges[link]
                if (edge['min_alt']>alt or link in closures or edge['lane']==banned
                        or nxt in self.terminals and nxt!=target):
                    continue
                _, pace, drain = LANES[edge['lane']]
                weight = pace if goal=='time' else drain if goal=='energy' else 1.
                trial = cost + edge['distance_m']*weight
                if trial < best.get(nxt,float('inf')):
                    best[nxt], parent[nxt] = trial,(node,link)
                    heappush(queue,(trial,nxt))
        raise ValueError('当前高度层与通道限制下航网不连通')

    def describe(self, state):
        return dict(revision=state['revision'],layers=list(LAYERS),closed=list(state['closed']),
                    nodes=[dict(id=k,kind=self.kinds[k],**self.frame.to_geo(p,0)) for k,p in self.points.items()],
                    edges=[dict(e,closed=k in state['closed']) for k,e in self.edges.items()],
                    reroutes=state['reroutes'],last_change=state.get('last_change'))


def initialize(run):
    if not run.coordinated:
        raise ValueError('城市航网需要协同调度')
    state = run.rolling.setdefault('airways',initial_state())
    run.airways = AirwayGraph(run)
    if (state['revision']<0 or len(state['commands'])>400
            or not set(state['closed'])<=run.airways.edges.keys()
            or len(set(state['closed']))!=len(state['closed'])):
        raise ValueError('城市航网检查点或封闭航段无效')
    for i,drone in enumerate(run.scene['drones']):
        drone['alt'] = cruise_altitude(i)
    for job in run.jobs:
        path = job['timeline']
        if not job.get('city_legs') or not path:
            raise ValueError('缺少城市航程记录')
        for p in path:
            edge = p.get('edge_id')
            if (edge and (edge not in run.airways.edges or
                    (edge in state['closed'] and p['time']>run.elapsed and 'cancelled_at' not in job))
                    or p.get('node') and p['node'] not in run.airways.points
                    or p['alt'] not in LAYERS or not 0<=p['battery']<=100):
                raise ValueError('已保存航线与城市航网不一致')
