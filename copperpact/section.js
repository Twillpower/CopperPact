// Quasi-static finite-volume model of a coated outer microstrip, in a
// symmetric half domain. Dimensions are normalized to dielectric height.
"use strict";
const fs = require("node:fs");

function axis(knots, count) {
    const a = [...new Set(knots)].sort((l,r)=>l-r), out = [a[0]];
    for (let j=1; j<a.length; j++) {
        const h=a[j]-a[j-1];
        const n=Math.max(2,Math.ceil(count*Math.sqrt(h)));
        for (let i=1; i<n; i++) {
            // Fine near the boundaries, in particular at the metal corners.
            const q=i/n;
            out.push(a[j-1]+h*q*q*(3-2*q));
        }
        out.push(a[j]);
    }
    return out;
}

function section(s, width, gap, count, far) {
    const odd=gap>0, h=s.height, t=s.copper/h, a=gap/(2*h);
    const b=a+(odd ? width : width/2)/h;
    const [outside,cover,between,dk]=s.coating;
    const top=1+t, cap=top+cover/h, left=1+between/h, right=1+outside/h;
    const xs=axis([0,a,b,b+far],count);
    const ys=axis([0,1,top,cap,right,odd?left:right,cap+far],count);
    const nx=xs.length, ny=ys.length, n=nx*ny;
    const fixed=new Int8Array(n);
    for(let j=0;j<ny;j++) for(let i=0;i<nx;i++) {
        const x=xs[i], y=ys[j];
        if(!j || i===nx-1 || j===ny-1 || (odd && !i)) fixed[j*nx+i]=-1;
        if(x>=a && x<=b && y>=1 && y<=top) fixed[j*nx+i]=1;
    }
    function solve(vacuum) {
        const east=new Float64Array(n), north=new Float64Array(n);
        for(let j=0;j<ny-1;j++) for(let i=0;i<nx-1;i++) {
            const x=(xs[i]+xs[i+1])/2, y=(ys[j]+ys[j+1])/2;
            const ratio=(ys[j+1]-ys[j])/(xs[i+1]-xs[i]);
            const ceiling=x<a ? left : x>b ? right : cap;
            const er=vacuum ? 1 : y<1 ? s.er : y<ceiling ? dk : 1;
            const k=j*nx+i;
            east[k]+=er*ratio/2;
            east[k+nx]+=er*ratio/2;
            north[k]+=er/(2*ratio);
            north[k+1]+=er/(2*ratio);
        }
        const v=new Float64Array(n), factor=new Float64Array(n);
        for(let k=nx;k<n-nx;k++) {
            if(fixed[k]===1) v[k]=1;
            else if(!fixed[k]) factor[k]=1/(east[k]+east[k-1]+north[k]+north[k-nx]);
        }
        // At the even symmetry boundary the west edge has zero conductance.
        // With an odd excitation the axis is at zero potential.
        const omega=1.86;
        for(let iteration=0;iteration<15000;iteration++) {
            let largest=0;
            for(let k=nx;k<n-nx;k++) if(factor[k]) {
                const value=(east[k-1]*v[k-1]+east[k]*v[k+1]+
                             north[k-nx]*v[k-nx]+north[k]*v[k+nx])*factor[k];
                const d=value-v[k];
                largest=Math.max(largest,Math.abs(d));
                v[k]+=omega*d;
            }
            if(largest<2e-8) {
                let energy=0;
                for(let k=0;k<n;k++) {
                    if(east[k]) energy+=east[k]*(v[k]-v[k+1])**2;
                    if(north[k]) energy+=north[k]*(v[k]-v[k+nx])**2;
                }
                return energy*(odd?1:2);
            }
        }
        throw Error("mesh did not settle");
    }
    const c0=solve(true), c=solve(false);
    return {ohm:(odd?2:1)*376.7303134/Math.sqrt(c0*c), effective:c/c0};
}
const s=JSON.parse(fs.readFileSync(0,"utf8"));
const rows=s.candidates.map(([w,g])=>[section(s,w,g,10,12),section(s,w,g,18,16)]);
process.stdout.write(JSON.stringify({rows}));
