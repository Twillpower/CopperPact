// Octilinear outer-layer maze search. Geometry and authorization are supplied
// by pcb_reroute. No file names, commands or executable code from the input.
"use strict";
const fs = require("node:fs");

function solve(s) {
    const {board: [W,H], pitch: p, width, edge, gap, via: [dia,hole,,clear,spacing]} = s;
    const cols = Math.floor(W/p)+1, rows = Math.floor(H/p)+1, size = cols*rows;
    const ids = new Map(), pads = new Map();
    for (const q of s.pads) {
        const name = q[1];
        if (name === null) continue;
        if (!ids.has(name)) {
            ids.set(name, ids.size+1);
            pads.set(name, []);
        }
        pads.get(name).push(q);
    }
    const cells = new Int16Array(size*2), drills = new Uint8Array(size);
    // Movable copper has a counted occupancy map. Removal subtracts the
    // same stencil, so overlapping obstacles survive independently.
    const occupancy=new Uint16Array(2*size), crowd=new Uint16Array(size);
    const historyCost=new Uint16Array(2*size), drillCost=new Uint16Array(size);
    let delta=0, price=0;
    // Intersect a capsule with each grid row using its axis and 45° slabs.
    // Obstacles are conservatively rounded out. Inflate for the diagonal
    // midpoint between two adjacent free grid samples as well.
    function paint(net,side,x,y,u,v,r,rect,via) {
        const l=Math.min(x,u), b=Math.min(y,v), rt=Math.max(x,u), t=Math.max(y,v);
        const ds=rect?l+b:Math.min(x+y,u+v), de=rect?rt+t:Math.max(x+y,u+v);
        const us=rect?l-t:Math.min(x-y,u-v), ue=rect?rt-b:Math.max(x-y,u-v);
        const diag=r*Math.SQRT2;
        for (let j=Math.max(0,Math.ceil((b-r)/p));j<rows && j*p<=t+r;j++) {
            const i=Math.max(0,Math.ceil(Math.max(l-r,ds-diag-j*p,us-diag+j*p)/p));
            const end=Math.min(cols,Math.floor(Math.min(rt+r,de+diag-j*p,ue+diag+j*p)/p)+1);
            if(i>=end) continue;
            if(via && delta) {
                for(let k=j*cols+i;k<j*cols+end;k++) crowd[k]+=delta;
                continue;
            }
            if(via) {drills.fill(1,j*cols+i,j*cols+end); continue;}
            for(let face=side||1;face<=(side||2);face++) {
                const k=(face-1)*size+j*cols;
                if(delta) {
                    for(let m=k+i;m<k+end;m++) occupancy[m]+=delta;
                    continue;
                }
                for(let m=k+i;m<k+end;m++)
                    cells[m]=net && (!cells[m] || cells[m]===net)?net:-1;
            }
        }
    }
    function obstacle(name,side,x,y,u,v,r,rect,via=false) {
        const dist=r+width/2+(via?clear:gap);
        paint(ids.get(name),side,x,y,u,v,Math.hypot(dist,p/Math.SQRT2),rect,false);
        paint(0,0,x,y,u,v,Math.max(via?spacing:0,Math.hypot(r+dia/2+clear,rect||via?0:p/Math.SQRT2)),rect,true);
    }
    function line([n,l,w,x,y,u,v]) {obstacle(n,l,x,y,u,v,w/2,false);}
    function drill([n,x,y,d]) {obstacle(n,0,x,y,x,y,d/2,false,true);}
    for(const [x,y,u,v] of [[0,0,0,H],[W,0,W,H],[0,0,W,0],[0,H,W,H]]) {
        paint(0,0,x,y,u,v,edge+width/2,true,false);
        paint(0,0,x,y,u,v,edge+dia/2,true,true);
    }
    for(const [,n,l,,,x,y,u,v] of s.pads) obstacle(n,l,x,y,u,v,0,true);
    for(const box of s.keepouts) obstacle(null,0,...box,0,true);
    for(const row of s.lines) line(row);
    for(const row of s.vias) drill(row);
    // Adjacent reference loss is a cost, never an alternative to a
    // mandatory keepout. Include fixed drill antipads on both faces.
    const exposure=s.reference ? new Uint8Array(2*size) : null;
    if(exposure) {
        const {voids,radius,penalty}=s.reference;
        for(const [side,[l,b,r,t]] of voids) {
            const start=Math.max(0,Math.ceil((l-width/2)/p));
            const end=Math.min(cols,Math.floor((r+width/2)/p)+1);
            if(start>=end) continue;
            for(let j=Math.max(0,Math.ceil((b-width/2)/p));j<rows && j*p<=t+width/2;j++) {
                const offset=(side-1)*size+j*cols;
                exposure.fill(penalty,offset+start,offset+end);
            }
        }
        for(const [,x,y,d] of s.vias) {
            const range=d/2+width/2+radius;
            for(let j=Math.max(0,Math.ceil((y-range)/p));j<rows && j*p<=y+range;j++) {
                const dx=Math.sqrt(Math.max(0,range**2-(y-j*p)**2));
                for(let i=Math.max(0,Math.ceil((x-dx)/p));i<cols && i*p<=x+dx;i++)
                    exposure[j*cols+i]=exposure[size+j*cols+i]=penalty;
            }
        }
    }
    const fixed=cells;
    // Reserve outward access for tightly pitched rows. Pick the side with
    // the longest unobstructed run. Reservations are routing hints only.
    const reservations=[];
    function reserve(q) {
        const [key,n,layer,x,y,l,b,r,t]=q;
        if (!layer || !s.reserve) return;
        const dx=r-l,dy=t-b;
        if(Math.max(dx,dy)<2*Math.min(dx,dy)) return;
        const hor=dx>dy;
        if(!s.pads.some(a=>a[0]!==key && a[2]===layer &&
            Math.abs(hor?a[3]-x:a[4]-y)<Math.min(dx,dy) &&
            Math.abs(hor?a[4]-y:a[3]-x)<Math.min(dx,dy)+2*(width+gap))) return;
        let reach=0, best;
        const net=ids.get(n);
        for(const sign of [-1,1]) {
            const base=hor?(sign<0?l:r):(sign<0?b:t);
            for(let k=0;k<=s.reserve;k+=p) {
                const u=hor?base+sign*k:x, v=hor?y:base+sign*k;
                if(u<=0 || v<=0 || u>=W || v>=H) break;
                const pos=Math.round(u/p)+cols*Math.round(v/p)+(layer-1)*size;
                if(fixed[pos] && fixed[pos]!==net) break;
                if(k>reach) {reach=k;best=[n,layer,width,x,y,u,v];}
            }
        }
        if(best && reach>0) reservations.push(best);
    }
    for(const [name] of s.jobs) for(const q of pads.get(name)) reserve(q);
    // Keep a short independent egress lane for each dense pad. Only
    // reserve segments whose centreline was traversable in the fixed mask.
    for(const row of reservations) line(row);
    const cost=new Int32Array(2*size), parent=new Int32Array(2*size);
    const epoch=new Int32Array(2*size), goals=new Int32Array(2*size);
    const used=new Uint8Array(2*size), turns=new Int8Array(2*size);
    const dir=[1,-1,cols,-cols,cols+1,cols-1,1-cols,-cols-1];
    const hx=[],hf=[],hg=[];
    let stamp=0,length=0;
    function push(pos,f,g) {
        let k=length++;
        while(k) {
            const a=(k-1)>>1;
            if(hf[a]<=f) break;
            hx[k]=hx[a];hf[k]=hf[a];hg[k]=hg[a];k=a;
        }
        hx[k]=pos;hf[k]=f;hg[k]=g;
    }
    function pop() {
        let a=0;
        length--;
        while(2*a+1<length) {
            let b=2*a+1;
            if(b+1<length && hf[b+1]<hf[b]) b++;
            if(hf[b]>=hf[length]) break;
            hx[a]=hx[b];hg[a]=hg[b];hf[a]=hf[b];a=b;
        }
        hx[a]=hx[length];hg[a]=hg[length];hf[a]=hf[length];
    }
    function ports(q) {
        const [,n,layer,x,y,l,b,r,t]=q, a=[], net=ids.get(n);
        // Start within a central area of the pad, including thin leads.
        for(let j=Math.ceil((b+y)/(2*p));j*p<=(t+y)/2;j++)
            for(let i=Math.ceil((l+x)/(2*p));i*p<=(r+x)/2;i++)
                for(let f=layer||1;f<=(layer||2);f++) {
                    const k=(f-1)*size+j*cols+i;
                    if(cells[k]===net && Math.hypot(i*p-x,j*p-y)<width/2-3) a.push(k);
                }
        return a;
    }
    const point=k=>[(k%size%cols)*p,Math.floor(k%size/cols)*p,k>=size?2:1];
    const dist=(a,b)=>10*Math.max(a,b)+4*Math.min(a,b);
    const viaCost=Math.ceil(s.via_cost*10/p);
    function search(q, target, tree, count, vias, unsuitable) {
        const starts=ports(q),net=ids.get(q[1]);
        const tx=Math.round(target[3]/p),ty=Math.round(target[4]/p);
        const h=(x,y)=>dist(Math.abs(x-tx),Math.abs(y-ty))*s.weight/100;
        stamp++;
        length=0;
        for(const k of tree) goals[k]=stamp;
        for(const k of starts) {
            if(price<0 && occupancy[k]) continue;
            const [x,y]=point(k);
            const g=Math.floor(dist(Math.abs(x-q[3]),Math.abs(y-q[4]))/p)+(occupancy[k]?price:0);
            cost[k]=g;parent[k]=-1;used[k]=0;turns[k]=-1;epoch[k]=stamp;
            push(k,g+h(x/p,y/p),g);
        }
        let left=s.budget;
        while(length && left>0) {
            const k=hx[0],g=hg[0];
            pop();
            if(g!==cost[k]) continue;
            left--;
            if(goals[k]===stamp) {
                const path=[];
                for(let a=k;a!==-1;a=parent[a]) path.push(a);
                return path;
            }
            const i=k%size, x=i%cols, y=(i-x)/cols;
            for(let d=0;d<9;d++) {
                const jump=d===8;
                if(jump && (used[k]>=count || drills[i] || unsuitable.has(i))) continue;
                if(jump && vias.some(([,a,b])=>(a-x*p)**2+(b-y*p)**2<spacing**2)) continue;
                const m=jump?(k>=size?i:i+size):k+dir[d];
                if(!jump && (!x || x===cols-1 || !y || y===rows-1)) continue;
                if(cells[m] && cells[m]!==net) continue;
                let v=g+(jump?viaCost:(d<4?10:14)+(turns[k]>=0 && d!==turns[k]?s.bend:0)
                                        +(k>=size?s.back_cost:0));
                if(exposure && !jump) v+=exposure[m];
                if(price<0 && (occupancy[m] || jump && crowd[i])) continue;
                if(occupancy[m]) v+=price*Math.min(occupancy[m],2);
                if(jump && price>=0) v+=drillCost[i]+(crowd[i]?price*8:0);
                if(price>=0) v+=historyCost[m];
                if(epoch[m]===stamp && v>=cost[m]) continue;
                cost[m]=v;parent[m]=k;turns[m]=jump?-1:d;epoch[m]=stamp;used[m]=used[k]+jump;
                const a=m%size, u=a%cols;
                push(m,v+h(u,(a-u)/cols),v);
            }
        }
        return null;
    }
    function route(job,offset) {
        const [name,count]=job, pending=pads.get(name).slice();
        // Grow a minimum-distance tree and accept an earlier copper junction
        // whenever it is reached. An SMT pad only joins on its own face.
        pending.push(...pending.splice(0,offset%pending.length));
        const root=pending.shift(), done=[root], tree=ports(root);
        const lines=[],vias=[],occupied=[];
        if(!tree.length) return root[0];
        while(pending.length) {
            let best=Infinity,idx,to;
            for(let i=0;i<pending.length;i++) for(const prev of done) {
                const d=dist(Math.abs(prev[3]-pending[i][3]),Math.abs(prev[4]-pending[i][4]));
                if(d<best) {best=d;idx=i;to=prev;}
            }
            const q=pending.splice(idx,1)[0];
            const unsuitable=new Set();
            let path;
            for(let trial=0;trial<3;trial++) {
                path=search(q,to,tree,count,vias,unsuitable);
                if(!path) break;
                const proposed=[];
                for(let j=1;j<path.length;j++) if(Math.abs(path[j]-path[j-1])===size) {
                    const [x,y]=point(path[j]);
                    if(proposed.some(([u,v])=>(x-u)**2+(y-v)**2<spacing**2))
                        unsuitable.add(path[j]%size);
                    proposed.push([x,y]);
                }
                if(!unsuitable.size || proposed.every(([x,y])=>!unsuitable.has(y/p*cols+x/p))) break;
            }
            if(!path) return q[0];
            const nodes=[];
            for(let i=0;i<path.length;i++) {
                const k=path[i];
                tree.push(k);occupied.push(k);
                if(i>1 && k-path[i-1]===path[i-1]-path[i-2]) nodes.pop();
                nodes.push(k);
            }

            for(let i=1;i<nodes.length;i++) {
                const [x,y,l]=point(nodes[i-1]), [u,v,r]=point(nodes[i]);
                if(l===r) {
                    const row=[name,l,width,x,y,u,v];
                    lines.push(row);
                } else {
                    if(vias.some(([,a,b])=>Math.hypot(x-a,y-b)<spacing)) return q[0];
                    const row=[name,x,y,dia,hole];
                    vias.push(row);

                }
            }

            done.push(q);
            for(const k of ports(q)) tree.push(k);
        }
        return {name,lines,vias,tree:occupied};
    }
    function mark(q,change) {
        delta=change;
        q.lines.forEach(line); q.vias.forEach(drill);
        delta=0;
    }
    function collision(q,learn) {
        let bad=false;
        for(const k of q.tree) if(occupancy[k]) {
            bad=true;
            if(learn) for(let dy=-2;dy<=2;dy++) for(let dx=-2;dx<=2;dx++) {
                const m=k+cols*dy+dx;
                historyCost[m]=Math.min(2000,historyCost[m]+14);
            }
        }
        for(const [,x,y] of q.vias) {
            const i=x/p+y/p*cols;
            if(crowd[i]) {
                bad=true;
                if(learn) for(let dy=-4;dy<=4;dy++) for(let dx=-4;dx<=4;dx++) {
                    const m=i+cols*dy+dx;
                    drillCost[m]=Math.min(8000,drillCost[m]+500);
                }
            }
        }
        return bad;
    }
    const routes=new Map(), history=[];
    let failed=[],jobs=s.jobs.slice();
    for(let round=0;round<s.rounds;round++) {
        const missing=new Map();
        price=Math.min(1500,65+round*35);
        const force=round>=3 && failed.length<=6 && history.at(-2).length===failed.length;
        for(const job of jobs) {
            const name=job[0], old=routes.get(name);
            if(old) {
                mark(old,-1);
                if(!collision(old,false)) {mark(old,1);continue;}
            }

            const current=price;
            if(!old) price=round?0:Math.min(price,75);
            else if(force && round%3!==2) price=-1;
            const q=route(job,round);
            price=current;
            if(typeof q==="string") {
                if(!old) missing.set(name,q);
                else mark(old,1);
            } else {
                routes.set(name,q);
                mark(q,1);
            }
        }
        failed=[];
        for(const [name] of jobs) {
            const q=routes.get(name);
            if(!q) failed.push([name,missing.get(name)]);
            else {
                mark(q,-1);
                if(collision(q,true)) {
                    const k=q.tree.find(v=>occupancy[v]);
                    failed.push([name,k===undefined?q.vias.find(([,x,y])=>crowd[x/p+y/p*cols]):point(k)]);
                }
                mark(q,1);
            }
        }
        history.push(failed);
        if(!failed.length) break;
        if(round%2) jobs.reverse();
    }
    return {history,reserved:reservations.length,failed,
            routes:Array.from(routes.values(),({name,lines,vias})=>({name,lines,vias}))};
}
process.stdout.write(JSON.stringify(solve(JSON.parse(fs.readFileSync(0,"utf8")))));
