'use strict'
const test=require('node:test'), assert=require('node:assert/strict'), C=require('./canary.js')
const board=C.four(), solve=(s=board,n=2)=>C.run(s,'atlas.canary solve distinguish @four --drops '+n)
test('automatic and typed commands are identical and deterministic',()=>{
 const a=solve(),b=C.run(board,C.command('four',2))
 assert.deepEqual(a,b)
 assert.equal(a.disposition,'preview')
 assert.equal(a.proposal.coveredPairs.length,6)
 assert.equal(a.proposal.placements.length,2)
 assert.ok(C.verify(board,a))
 for(const id of ['00','01','10','11']){
   const rows=a.proposal.verdicts.filter(x=>x.candidateId===id)
   assert.equal(rows.length,2)
   for(const row of rows)assert.equal(row.truth,id[row.placementId==='A1a'?0:1]==='1')
 }
})
test('pair coverage, mirrors, existing marks, unknowns and exclusions',()=>{
 const a=solve(board,1)
 assert.equal(a.proposal.remainingPairs.length,2)
 assert.deepEqual(solve({...board,watch:['A1a']}).proposal.placements.map(x=>x.id),['B1a'])
 assert.equal(solve({...board,watch:['A1a','B1a']}).disposition,'exhausted')
 assert.equal(solve({...board,bridges:[]}).disposition,'blocked')
 assert.equal(solve({...board,layers:[{id:'mirror1',parents:['mirror1']}]}).disposition,'blocked')
 assert.equal(solve({...board,complete:false}).disposition,'unknown')
 assert.equal(solve({...board,protect:['missing']}).disposition,'blocked')
 assert.equal(solve({...board,exclude:['A1a','B1a','mirrorA']}).disposition,'exhausted')
})
test('budget, stale inputs, permissions and malformed commands',()=>{
 for(const cmd of ['solve distinguish @four --drops 9','prove','inspect @missing','mark @missing','mark @A1a; commit @proposal','help\ncommit @proposal','solve distinguish @four --drops -1'])
   assert.equal(C.run(board,'atlas.canary '+cmd).disposition,'blocked',cmd)
 const r=solve().request
 for(const patch of [{tools:['shell']},{snapshot:'old'},{persona:'admin'},{goal:'prove'},{extra:true},{protect:['missing']}]){
   assert.notEqual(C.planCanary(board,{...r,...patch}).disposition,'preview')
 }
 assert.equal(C.planCanary(board,{...r,budget:{...r.budget,evaluations:1}}).disposition,'partial')
 assert.equal(C.run({...board,tools:[]},C.command('four',2)).disposition,'blocked')
 assert.equal(solve({...board,targets:[...board.targets,board.targets[0]]}).disposition,'blocked')
 const a=solve();a.proposal.placements.pop();assert.equal(C.verify(board,a),false)
})
test('commit takes current proposal once and never writes to source',()=>{
 const s=C.four(), before=JSON.stringify(s),ctl=C.session(),p=ctl.dispatch(s,C.command('four',2))
 assert.throws(()=>ctl.applyCanary(p.proposal.id,{...s,id:'stale'}))
 const q=ctl.dispatch(s,C.command('four',2))
 const result=ctl.applyCanary(q.proposal.id,s)
 assert.deepEqual(result.watch,['A1a','B1a'])
 assert.equal(JSON.stringify(s),before)
 assert.throws(()=>ctl.applyCanary(q.proposal.id,s))
 const x=ctl.dispatch(s,'atlas.canary mark @A1a')
 ctl.cancel();assert.throws(()=>ctl.applyCanary(x.proposal.id,s))
})
test('proof, counterexample and no vacuous positives',()=>{
 const prove=s=>C.run(s,'atlas.canary prove sameInput @four --all').proof
 assert.equal(prove(board).outcome,'established')
 const s=C.four();s.candidates[1].input='elsewhere'
 assert.equal(prove(s).outcome,'refuted')
 assert.equal(prove({...board,complete:false}).outcome,'unknown')
 assert.equal(prove({...board,candidates:[]}).outcome,'empty')
})
test('real route bindings retain the target port and independent producer',()=>{
 const e={id:'R001',from:'alpha',to:'sink',source:'S01.O01',target:'S03.I01'}
 const pair=(changes={})=>C.fromRoutes('v',[e,{...e,id:'R002',from:'beta',source:'S02.O01',...changes}])
 const op='atlas.canary solve collide @board'
 assert.deepEqual(C.run(pair(),op).proposal.chosenCandidateId,['R001','R002'])
 for(const change of [{target:'S03.I02'},{from:'alpha'}])assert.equal(C.run(pair(change),op).disposition,'exhausted')
 const s=pair(),p=C.run(s,'atlas.canary protect @R001')
 assert.ok(C.verify(s,p))
 assert.equal(C.run({...s,protect:['R001']},op).disposition,'exhausted')
})
test('semantic layer removal invalidates while visual ordering is immaterial',()=>{
 const s=C.four();s.layers.push({id:'second',parents:['mirror1']})
 const a=C.session(),input=C.command('four')
 const p=a.dispatch(s,input)
 assert.equal(a.applyCanary(p.proposal.id,{...s,layers:[...s.layers].reverse()}).watch.length,2)
 const q=a.dispatch(s,input)
 assert.throws(()=>a.applyCanary(q.proposal.id,{...s,layers:[]}))
})
test('unknown membership cannot create a distinguishing pair or new evidence through a mirror',()=>{
 const s=C.four()
 for(const c of s.candidates)c.unknown=['A1a']
 const r=solve(s)
 assert.equal(r.proposal.remainingPairs.length,2)
 assert.deepEqual(r.proposal.placements.map(p=>p.id),['B1a'])
})
test('enumerate all binary four-path incidence columns against an independent pair oracle',()=>{
 for(let column=0;column<16;column++){
   const s=C.four()
   s.exclude=['B1a','mirrorA']
   for(const [i,c] of s.candidates.entries()){
     c.refs=c.refs.filter(x=>x!=='A1a')
     if(column&(1<<i))c.refs.push('A1a')
   }
   const r=solve(s,1),k=column.toString(2).split('1').length-1
   assert.equal(r.proposal?.coveredPairs.length||0,k*(4-k))
 }
})
test('directed alternatives retain loops, ordered hop addresses and terminal inputs',()=>{
 const links=[['X','A'],['A','B'],['B','A'],['A','Z']].map(([from,to],i)=>({id:'e'+i,from,to,source:from+'.out',target:to+'.in'}))
 const paths=C.fromPaths('v',links,['X'],['Z'],4)
 assert.deepEqual(paths.candidates.map(c=>c.id),['e0>e1>e2>e3','e0>e3'])
 assert.equal(C.run(paths,'atlas.canary solve distinguish @paths --drops 1').proposal.coveredPairs.length,1)
 assert.equal(C.run(paths,'atlas.canary mark @hop4:e3').proposal.placements[0].occurrenceRef,'4')
 assert.deepEqual(C.fromPaths('v',links,['Z'],['X']).candidates,[])
 assert.throws(()=>C.fromPaths('v',links,['X'],['Z'],7))
})
