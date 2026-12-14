"""Diagnostic LOS hypotheses; no profile is a validated server vision provider.

Only public observations are used. Static terrain is accumulated chronologically
within a round. Per-mouse labels come from enemy.seenBy, so an absent label is
used only for an enemy that is visible to somebody in the team. Unknown terrain
does not become floor. Scores are conditional diagnostics, not exact parity.
"""
import argparse
from collections import Counter
import json
from pathlib import Path

DIR = {'up':(0,-1), 'down':(0,1), 'left':(-1,0), 'right':(1,0)}


def bresenham(start, target):
    x,y = start
    tx,ty = target
    dx,dy = abs(tx-x),abs(ty-y)
    sx,sy = (1 if tx>x else -1),(1 if ty>y else -1)
    error = dx-dy
    result = [(x,y)]
    while (x,y) != (tx,ty):
        twice = 2*error
        if twice > -dy:
            error -= dy
            x += sx
        if twice < dx:
            error += dx
            y += sy
        result.append((x,y))
    return result


def supercover(start, target, corner_touches=False):
    """Cells intersected by the center ray; optional closed-square corner touch.

    Without corner_touches, cells merely grazed at one vertex are excluded.
    With it, both orthogonal cells at an exact corner crossing are included.
    """
    x,y = start
    tx,ty = target
    nx,ny = abs(tx-x),abs(ty-y)
    sx,sy = (1 if tx>x else -1),(1 if ty>y else -1)
    ix=iy=0
    result=[(x,y)]
    while ix<nx or iy<ny:
        horizontal=(1+2*ix)*ny
        vertical=(1+2*iy)*nx
        if horizontal==vertical:
            if corner_touches:
                result.extend(((x+sx,y),(x,y+sy)))
            x+=sx
            y+=sy
            ix+=1
            iy+=1
        elif horizontal<vertical:
            x+=sx
            ix+=1
        else:
            y+=sy
            iy+=1
        result.append((x,y))
    return result


def in_front(start, target, facing):
    dx,dy = DIR[facing]
    return (target[0]-start[0])*dx+(target[1]-start[1])*dy>=0


def ray_visibility(start, target, floor, walls, occupied, method):
    """True/False/None: unknown cells never silently transmit the ray."""
    if start not in floor or target not in floor and target not in walls and target not in occupied:
        return None
    if method=='bresenham':
        cells=bresenham(start,target)
    elif method=='center_ray':
        cells=supercover(start,target)
    elif method=='closed_supercover':
        cells=supercover(start,target,True)
    else:
        raise ValueError('Unknown ray method')
    intermediate=[p for p in cells if p not in (start,target)]
    if any(p in walls or p in occupied for p in intermediate):
        return False
    if any(p not in floor for p in intermediate):
        return None
    return True


def predict(start, target, facing, floor, walls, occupied=(),
            method='center_ray', lookahead='none'):
    """A named hypothesis, not a simulator observation implementation.

    lookahead: none; clear_forward (always add a clear step's view); wall_edge
    (a side wall at start ends beside the forward cell). The last two are
    candidate interpretations that must be distinguished experimentally.
    """
    if not in_front(start,target,facing):
        return False
    occupied=set(occupied)
    base=ray_visibility(start,target,floor,walls,occupied,method)
    if lookahead=='none' or base is True:
        return base
    if lookahead not in ('clear_forward','wall_edge'):
        raise ValueError('Unknown lookahead hypothesis')
    dx,dy=DIR[facing]
    ahead=(start[0]+dx,start[1]+dy)
    if ahead==target:
        return True
    if not in_front(ahead,target,facing):
        return base
    if ahead in occupied or ahead in walls:
        return base
    if ahead not in floor:
        return None
    allowed=lookahead=='clear_forward'
    unresolved=False
    if lookahead=='wall_edge':
        for side in ((-dy,dx),(dy,-dx)):
            beside=(start[0]+side[0],start[1]+side[1])
            beside_ahead=(ahead[0]+side[0],ahead[1]+side[1])
            if beside in walls and beside_ahead in floor:
                allowed=True
            elif beside in walls and beside_ahead not in walls and beside_ahead not in floor:
                unresolved=True
            elif beside not in floor and beside not in walls:
                unresolved=True
    if not allowed:
        if unresolved:
            return None
        return base
    extra=ray_visibility(ahead,target,floor,walls,occupied,method)
    if extra is True:
        return True
    return None if base is None or extra is None else False


def explain_pair(start, target, facing, floor, walls, occupied=()):
    """Public-geometry trace for a counterexample; never resolves hidden state."""
    occupied=set(occupied)
    dx,dy=DIR[facing]
    ahead=(start[0]+dx,start[1]+dy)
    traces=[]
    for origin in (start,ahead):
        cells=supercover(origin,target)
        middle=[p for p in cells if p not in (origin,target)]
        traces.append(dict(origin=origin,cells=cells,
            walls=[p for p in middle if p in walls],
            mice=[p for p in middle if p in occupied],
            unknown=[p for p in middle if p not in floor and p not in walls],
            center_ray=ray_visibility(origin,target,floor,walls,occupied,'center_ray')))
    sides=[]
    for sx,sy in ((-dy,dx),(dy,-dx)):
        side=(start[0]+sx,start[1]+sy)
        forward_side=(ahead[0]+sx,ahead[1]+sy)
        def kind(p):
            return 'wall' if p in walls else 'mouse' if p in occupied else 'floor' if p in floor else 'unknown'
        sides.append(dict(side=side,kind=kind(side),forward_side=forward_side,
                          forward_kind=kind(forward_side)))
    return dict(start=start,target=target,facing=facing,in_front=in_front(start,target,facing),
                forward_origin=ahead,forward_occupied=ahead in occupied,
                sides=sides,traces=traces)


def capture_states(paths):
    records=[]
    for path in paths:
        for n,line in enumerate(Path(path).read_text(encoding='utf-8-sig').splitlines(),1):
            try:
                record=json.loads(line)
            except json.JSONDecodeError:
                continue  # A live capture can have an incomplete final line.
            state=record.get('response',{})
            if (record.get('path')=='/api/arena' and record.get('status')==200
                    and isinstance(state,dict) and 'roundId' in state):
                records.append((record['time'],str(path),n,state))
    seen=set()
    for _,path,line,state in sorted(records,key=lambda item:item[0]):
        key=(state['roundId'],state['turnNo'])
        if key not in seen:
            seen.add(key)
            yield path,line,state


def evaluate(paths, sample_limit=12):
    profiles=[(method,lookahead) for method in ('bresenham','center_ray','closed_supercover')
              for lookahead in ('none','clear_forward','wall_edge')]
    totals={method+'+'+look:Counter() for method,look in profiles}
    disagreements={key:[] for key in totals}
    terrain={}
    behind=[]
    states=0
    labels=0
    for path,line,state in capture_states(paths):
        states+=1
        floor,walls=terrain.setdefault(state['roundId'],(set(),set()))
        floor.update(map(tuple,state.get('cells',[])))
        walls.update(map(tuple,state.get('walls',[])))
        actors=state.get('mice',[])+state.get('enemy',[])
        occupied={tuple(m['position']) for m in actors}
        floor.update(occupied)
        for mouse in state.get('mice',[]):
            start=tuple(mouse['position'])
            for enemy in state.get('enemy',[]):
                if 'seenBy' not in enemy:
                    continue
                target=tuple(enemy['position'])
                actual=mouse['id'] in enemy['seenBy']
                front=in_front(start,target,mouse['facing'])
                labels+=1
                identity=dict(file=path,line=line,roundId=state['roundId'],turnNo=state['turnNo'],
                              mouseId=mouse['id'],start=start,facing=mouse['facing'],
                              target=target,enemyId=enemy['id'],actual=actual)
                if actual and not front and len(behind)<sample_limit:
                    behind.append(identity)
                for method,look in profiles:
                    key=method+'+'+look
                    predicted=predict(start,target,mouse['facing'],floor,walls,occupied,method,look)
                    count=totals[key]
                    count['labels']+=1
                    count['positive' if actual else 'negative']+=1
                    if predicted is None:
                        count['unknown']+=1
                        if front: count['front_unknown']+=1
                    else:
                        correct=actual==predicted
                        outcome=('tp' if actual else 'tn') if correct else ('fn' if actual else 'fp')
                        count[outcome]+=1
                        if front:
                            count['front_'+outcome]+=1
                        if not correct and len(disagreements[key])<sample_limit:
                            disagreements[key].append(dict(identity,predicted=predicted))
    return dict(status='diagnostic_hypotheses_only',states=states,labels=labels,
                rounds=sorted(terrain),positive_labels_behind_halfplane=behind,
                profiles={key:dict(value) for key,value in totals.items()},
                mismatch_samples=disagreements,
                limitations=['Only shared-visible enemies provide labels; not all cells.',
                    'Static terrain is accumulated only up to the observation; unknown rays abstain.',
                    'Only currently observed actors are blockers; hidden dynamic state is unavailable.',
                    'Scores contain correlated repeated targets and are not an independent holdout.',
                    'No profile establishes the server pixel/cell LOS geometry or exact lookahead.'])


def score_rotation_group(views, floor, walls):
    """Score explicit real four-way snapshots on supplied known static terrain.

    Each view is a state with exactly one mouse and no visible enemies. This is
    a finite set of observed target cells, not a complete world visibility mask.
    """
    if set(views)!=set(DIR):
        raise ValueError('Four actual facing snapshots are required')
    positions={tuple(s['mice'][0]['position']) for s in views.values()
               if len(s.get('mice',[]))==1 and not s.get('enemy')}
    if len(positions)!=1 or any(len(s.get('mice',[]))!=1 or s.get('enemy') for s in views.values()):
        raise ValueError('Rotation observations must have one stationary mouse and no visible enemies')
    ids={s['mice'][0]['id'] for s in views.values()}
    if len(ids)!=1 or any(s['mice'][0]['facing']!=facing for facing,s in views.items()):
        raise ValueError('Actual mouse ID and facing must match every rotation snapshot')
    if len({s['roundId'] for s in views.values()})!=1:
        raise ValueError('Rotation observations must belong to one round')
    start=positions.pop()
    universe={tuple(p) for s in views.values() for k in ('cells','walls') for p in s.get(k,[])}
    profiles={}
    for method in ('bresenham','center_ray','closed_supercover'):
        for look in ('none','clear_forward','wall_edge'):
            counts=Counter()
            mismatches=[]
            for facing,state in views.items():
                actual={tuple(p) for k in ('cells','walls') for p in state.get(k,[])}
                for target in universe:
                    predicted=predict(start,target,facing,floor,walls,set(),method,look)
                    if predicted is None:
                        counts['unknown']+=1
                    else:
                        observed=target in actual
                        counts[('tp' if observed else 'tn') if predicted==observed else ('fn' if observed else 'fp')]+=1
                        if predicted!=observed:
                            mismatches.append(dict(facing=facing,target=target,actual=observed,predicted=predicted,
                                turnNo=state['turnNo'],target_kind='wall' if target in walls else 'floor'))
            profiles[method+'+'+look]=dict(counts=dict(counts),mismatches=mismatches)
    return profiles


def evaluate_rotations(paths):
    """Retrospective static-terrain diagnostic for isolated four-way rotations.

    Terrain learned later is allowed only as reconstruction of an unchanged
    round. Targets are the union actually observed from this fixed location;
    no complete world or extra unseen cells are claimed. Each direction is
    represented by its first no-enemy, single-mouse snapshot at that position.
    """
    groups={}
    terrain={}
    for path,line,state in capture_states(paths):
        floor,walls=terrain.setdefault(state['roundId'],(set(),set()))
        floor.update(map(tuple,state.get('cells',[])))
        walls.update(map(tuple,state.get('walls',[])))
        if len(state.get('mice',[]))!=1 or state.get('enemy'):
            continue
        mouse=state['mice'][0]
        key=(state['roundId'],mouse['id'],tuple(mouse['position']))
        groups.setdefault(key,{}).setdefault(mouse['facing'],(path,line,state))
    result=[]
    for (round_id,mid,start),views in groups.items():
        if set(views)!=set(DIR):
            continue
        floor,walls=terrain[round_id]
        universe={tuple(p) for _,_,s in views.values() for k in ('cells','walls') for p in s.get(k,[])}
        profiles=score_rotation_group({facing:state for facing,(_,_,state) in views.items()},floor,walls)
        sources={facing:dict(file=path,line=line,turnNo=state['turnNo'])
                 for facing,(path,line,state) in views.items()}
        result.append(dict(roundId=round_id,mouseId=mid,position=start,observed_target_cells=len(universe),
            known_floor=len(floor),known_walls=len(walls),profiles=profiles,sources=sources,
            note='Retrospective same-round geometry; only targets observed at this position are tested.'))
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('paths',nargs='+')
    parser.add_argument('--output')
    parser.add_argument('--rotations',action='store_true')
    args=parser.parse_args()
    report=evaluate(args.paths)
    if args.rotations:
        report['isolated_rotations']=evaluate_rotations(args.paths)
    if args.output:
        Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({key:value for key,value in report.items() if key!='mismatch_samples'},ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
