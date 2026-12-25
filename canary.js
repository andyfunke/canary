'use strict';
// Shared by the CLI and Atlas. No DOM, network, inference, file or clock access.
(function(root,factory){
 const api=Object.freeze(factory())
 if(typeof module!=='undefined'&&module.exports)module.exports=api
 else root.AtlasCanary=api
})(globalThis,function(){
 const version='1.0.0', persona='canary.player.v1',schema='atlas.canary/v1'
 const operators=['node','chord','interval','circuit','bridge','collision','proof','layer']
 const id=x=>typeof x==='string'&&x.length>0&&x.length<=256
 const unique=a=>Array.isArray(a)&&a.every(id)&&new Set(a).size===a.length
 const json=JSON.stringify, same=(a,b)=>json(a)===json(b)
 const need=(ok,msg)=>{if(!ok)throw Error(msg)}
 function fromRoutes(snapshot,routes){
   need(id(snapshot)&&Array.isArray(routes)&&unique(routes.map(r=>r.id)),'Invalid route registry')
   const targets=new Map(),candidates=[]
   const add=(key,op,extra={})=>targets.set(key,{id:key,op,surface:'rail',...extra})
   for(const r of routes){
     need([r.from,r.to,r.source,r.target].every(id),'Missing endpoint contract')
     const refs=[r.id,r.from,r.to,r.source,r.target,'mid:'+r.id]
     const input=r.target
     if(r.id===r.from||r.id===r.to)throw Error('Ambiguous route')
     add(r.id,'chord',{endpoints:[r.from,r.source,r.to,r.target],guard:r.guard})
     add('mid:'+r.id,'interval',{offset01:0.5})
     for(const k of refs.slice(1,5))add(k,'node')
     candidates.push({id:r.id,input,producer:r.from,hops:1,refs})
   }
   return {id:snapshot,alias:'board',artifacts:['rail'],bridges:[],layers:[],complete:true,candidates,targets:[...targets.values()],
     watch:[],protect:[],tools:['chord','node','interval','proof']}
 }
 // Enumerate bounded directed walks. Keep repeated visits and route identity.
 function fromPaths(snapshot,routes,starts,ends,hops=6){
   need(unique(starts)&&starts.length&&unique(ends)&&ends.length&&Number.isInteger(hops)&&hops>0&&hops<=6,'Select both endpoints and one to six hops')
   const table=fromRoutes(snapshot,routes),edge=new Map(table.candidates.map(c=>[c.id,c]))
   const incoming=new Set(ends),outgoing=new Map()
   for(const r of routes){
     if(!outgoing.has(r.from))outgoing.set(r.from,[])
     outgoing.get(r.from).push(r)
   }
   const paths=[],used=new Set()
   let checks=0
   function follow(node,path){
     if(path.length===hops)return
     for(const r of outgoing.get(node)||[]){
       need(++checks<=10000,'Incomplete traversal. Narrow the endpoint scope.')
       const next=[...path,r.id]
       if(incoming.has(r.to)){
         need(paths.length<64,'More than 64 alternatives. Narrow the endpoint scope.')
         const id=next.join('>'),refs=next.flatMap(k=>edge.get(k).refs)
         for(const k of refs)used.add(k)
         paths.push({id,input:r.target,producer:r.from,hops:next.length,refs,steps:next})
       }else follow(r.to,next)
     }
   }
   for(const node of starts)follow(node,[])
   const targets=table.targets.filter(t=>used.has(t.id))
   // Addresses include the visit ordinal so cycles remain distinguishable.
   const positions=new Map()
   for(const c of paths)c.steps.forEach((k,i)=>{
     const id='hop'+(i+1)+':'+k
     positions.set(id,{id,op:'interval',surface:'rail',offset01:0.5,occurrence:i+1})
     c.refs.push(id)
   })
   return {...table,alias:'paths',candidates:paths,targets:[...targets,...positions.values()]}
 }
 function four(){
   const candidates=['00','01','10','11'].map(x=>({id:x,input:'receiver',producer:'B'+x[1],hops:5,
     refs:['A'+(x[0]==='1'?'1a':'0'),'join1','B'+(x[1]==='1'?'1a':'0'),'receiver']}))
   return {id:'four.v1',alias:'four',artifacts:['A1','B1'],bridges:['join1'],layers:[{id:'mirror1',parents:['A1']}],
     complete:true,candidates,targets:[{id:'A1a',op:'chord',surface:'A1'},{id:'B1a',op:'chord',surface:'B1'},
       {id:'mirrorA',op:'interval',surface:'mirror1',origin:'A1a'}],watch:[],protect:['receiver'],tools:['chord','interval','proof']}
 }
 const command=(alias,n=2)=>'atlas.canary solve distinguish @'+alias+' --drops '+n
 const scope=s=>({artifacts:s.artifacts,bridges:s.bridges,layers:s.layers.map(x=>x.id).sort(),candidates:s.candidates.map(x=>x.id)})
 const result=(s,q,disposition,explanation,extra={})=>({requestId:q?.requestId,snapshot:s?.id,engine:version,policy:persona,
   request:q,disposition,explanation,bounds:q?.budget,considered:0,exclusions:s?.exclude||[],...extra})
 function validate(s,q){
   need(s&&id(s.id)&&id(q.requestId)&&q.schema===schema&&q.persona===persona,'Invalid request identity')
   need(Object.keys(q).every(k=>'schema requestId snapshot persona scope goal tools protect exclude budget claim settings'.split(' ').includes(k)),'Unknown request field')
   need(['distinguish','trace','preserve','collide','prove'].includes(q.goal),'Invalid goal')
   need(unique(s.artifacts)&&[1,2].includes(s.artifacts.length)&&unique(s.bridges),'Invalid artifacts')
   need(s.artifacts.length===1||s.bridges.length,'No explicit bridge')
   const surfaces=[...s.artifacts,...s.bridges,...s.layers.map(l=>l.id)]
   need(unique(surfaces)&&unique(s.candidates.map(c=>c.id))&&unique(s.targets.map(t=>t.id)),'Ambiguous references')
   need(s.layers.length<=64&&s.candidates.length<=64&&s.targets.length<=384,'Scope exceeds the local search window. Narrow the selection.')
   const done=new Set([...s.artifacts,...s.bridges])
   for(let n=0;n<s.layers.length;n++)for(const layer of s.layers)
     if(unique(layer.parents)&&layer.parents.length&&layer.parents.every(k=>done.has(k)))done.add(layer.id)
   need(surfaces.every(k=>done.has(k)),'Missing or cyclic layer ancestry')
   need(!q.settings||id(q.settings)&&['trace','preserve'].includes(q.goal),'Invalid settings')
   const expected=scope(s)
   need(q.scope&&Object.keys(q.scope).length===4&&Object.keys(expected).every(k=>same(q.scope[k],expected[k])),'Stale scope')
   need(unique(q.tools)&&q.tools.length&&q.tools.every(k=>operators.includes(k)&&s.tools.includes(k)),'Tool denied')
   need(q.goal!=='prove'||(q.tools.includes('proof')&&q.claim==='sameInput'),'Expected sameInput proof')
   need(!q.claim||q.goal==='prove','Unbound claim')
   const b=q.budget
   need(b&&Object.keys(b).length===3&&[['hops',1,6],['drops',0,8],['evaluations',1,10000]].every(([k,a,z])=>Number.isInteger(b[k])&&b[k]>=a&&b[k]<=z),'Invalid budget')
   for(const c of s.candidates){
     need(Array.isArray(c.refs)&&c.refs.length<=128&&c.refs.every(id)&&Number.isInteger(c.hops)&&c.hops>=0&&c.hops<=b.hops,'Invalid path or hop limit')
     if(s.artifacts.length===2)need(s.bridges.some(x=>c.refs.includes(x)),'Crossing has no bridge')
   }
   for(const t of s.targets)need(done.has(t.surface)&&operators.includes(t.op)&&(!t.origin||s.targets.some(u=>u.id===t.origin&&!u.origin)),'Unresolved target')
   const bindings=new Set(s.candidates.flatMap(c=>c.refs))
   need(unique(q.protect)&&(!s.candidates.length||q.protect.every(k=>bindings.has(k)))&&(s.protect||[]).every(k=>q.protect.includes(k)),'Missing protection')
   need(unique(q.exclude||[])&&(s.exclude||[]).every(k=>q.exclude?.includes(k))&&(q.exclude||[]).every(k=>s.targets.some(t=>t.id===k)),'Invalid exclusions')
   need(unique(s.watch||[])&&(s.watch||[]).every(k=>s.targets.some(t=>t.id===k)),'Stale watch')
 }
 function planCanary(s,q){
   try{
     if(s.id!==q.snapshot)return result(s,q,'stale','Snapshot changed')
     validate(s,q)
     const targets=new Map(s.targets.map(t=>[t.id,t])),watch=s.watch||[]
     const cases=s.candidates.filter(c=>q.protect.every(k=>c.refs.includes(k)&&!c.unknown?.includes(k)))
     const rejected=s.candidates.filter(c=>!cases.includes(c)).map(c=>c.id)
     const finish=(state,msg,extras)=>result(s,q,state,msg,{excludedCandidates:rejected,...extras})
     if(q.goal==='prove'){
       const first=cases.find(x=>id(x.input)),other=cases.find(x=>id(x.input)&&x.input!==first.input)
       const outcome=other?'refuted':!s.complete?'unknown':!cases.length?'empty':cases.every(x=>id(x.input))?'established':'unknown'
       const proof={claimRef:q.claim,rule:'equal typed recipient input',quantifier:'all',domainRefs:cases.map(x=>x.id),
         premiseRefs:cases.map(x=>x.input),witnessRefs:other?[first.id,other.id]:cases.map(x=>x.id),counterexampleRef:other?.id,
         outcome,complete:outcome!=='unknown'}
       return finish(outcome==='unknown'?'unknown':'exhausted','sameInput · '+outcome,{proof})
     }
     if(!s.complete)return finish('unknown','Incomplete scope. Narrow the selection.')
     if(!cases.length)return finish('blocked','No candidate satisfies the protected bindings.')
     let legal=s.targets.filter(t=>q.tools.includes(t.op)&&!q.exclude?.includes(t.id)).sort((a,b)=>a.id<b.id?-1:a.id>b.id?1:0)
     const pairs=[]
     for(let i=0;i<cases.length;i++)for(let j=i+1;j<cases.length;j++)pairs.push([i,j])
     const truth=(k,c)=>c.unknown?.includes(targets.get(k).origin||k)?null:c.refs.includes(targets.get(k).origin||k)
     const masks=new Map()
     for(const t of s.targets){
       let m=0n
       pairs.forEach(([i,j],n)=>{const a=truth(t.id,cases[i]),b=truth(t.id,cases[j]);if(a!==null&&b!==null&&a!==b)m|=1n<<BigInt(n)})
       masks.set(t.id,m)
     }
     const mask=ids=>ids.reduce((v,k)=>v|masks.get(k),0n)
     const count=v=>v.toString(2).split('1').length-1
     const base=mask(watch),max=q.budget.drops
     let considered=0,partial=false,choice=[],score=count(base),loser=null,chosenCandidateId
     let canonical=command(s.alias,max),mode='watch'
     if(q.settings){
       const [verb,...parts]=q.settings.split(':'),key=parts.join(':')
       need(['mark','unmark','protect'].includes(verb)&&legal.some(t=>t.id===key),'Unavailable placement')
       need(verb==='unmark'?watch.includes(key):verb==='protect'?!(s.protect||[]).includes(key):!watch.includes(key),'No change')
       need(verb!=='unmark'||!q.protect.includes(key),'Protected watch')
       need((verb==='protect')===(q.goal==='preserve'),'Wrong operation')
       need(verb==='unmark'||max>=1,'Drop budget exceeded')
       need(verb!=='protect'||cases.some(c=>c.refs.includes(key)),'No protected witness')
       mode=verb==='mark'?'watch':verb;choice=[key];considered=1;canonical='atlas.canary '+verb+' @'+key
     }else if(q.goal==='collide'){
       const eligible=pairs.filter(([i,j])=>id(cases[i].input)&&cases[i].input===cases[j].input&&id(cases[i].producer)&&id(cases[j].producer)&&cases[i].producer!==cases[j].producer)
       eligible.sort(([i,j],[a,b])=>cases[i].hops+cases[j].hops-cases[a].hops-cases[b].hops)
       if(pairs.length>q.budget.evaluations)return finish('partial','Pair budget exceeded')
       if(!eligible.length)return finish('exhausted','No distinct producers reach the same input.')
       const [i,j]=eligible[0];chosenCandidateId=[cases[i].id,cases[j].id];considered=pairs.length
       choice=legal.filter(t=>!watch.includes(t.id)&&truth(t.id,cases[i])!==truth(t.id,cases[j])).slice(0,max).map(t=>t.id)
       canonical='atlas.canary solve collide @'+s.alias+' --drops '+max
     }else{
       need(q.goal==='distinguish','Use mark, protect or inspect for this goal')
       const seen=new Set()
       const keys=legal.sort((a,b)=>Number(!!a.origin)-Number(!!b.origin)).filter(t=>{
         const v=masks.get(t.id)&~base
         if(!v||seen.has(v))return false
         seen.add(v);return true
       }).map(t=>t.id)
       function walk(start,n,ids,value){
         if(!n){
           if(considered>=q.budget.evaluations){partial=true;return}
           considered++
           const points=count(value)
           if(points>score){if(choice.length)loser={ids:choice,score};choice=ids;score=points}
           else if(ids.length&&!loser)loser={ids,score:points}
           return
         }
         for(let k=start;k<=keys.length-n&&!partial&&score<pairs.length;k++)walk(k+1,n-1,[...ids,keys[k]],value|masks.get(keys[k]))
       }
       for(let n=0;n<=Math.min(max,keys.length)&&!partial&&score<pairs.length;n++)walk(0,n,[],base)
     }
     const next=mode==='unmark'?watch.filter(x=>!choice.includes(x)):[...new Set([...watch,...choice])]
     const observed=mask(next)
     const coveredPairs=[],remainingPairs=[]
     pairs.forEach(([i,j],n)=>(observed&(1n<<BigInt(n))?coveredPairs:remainingPairs).push([cases[i].id,cases[j].id]))
     const verdicts=next.flatMap(k=>cases.map(c=>({placementId:k,candidateId:c.id,truth:truth(k,c),evidenceRefs:[c.id,k],reason:'symbolic membership'})))
     const note=coveredPairs.length+' of '+pairs.length+' pairs separated · '+remainingPairs.length+' unresolved'
     if(!choice.length)return finish(partial?'partial':'exhausted',note+' · No useful new drop.',{considered,remainingPairs,verdicts})
     const placements=choice.map(k=>{
       const t=targets.get(k)
       return {id:k,operator:t.op,surfaceRef:t.surface,targetRef:k,predicateRef:t.origin||k,mode,origin:'symbolic',placementRev:s.id,offset01:t.offset01,occurrenceRef:t.occurrence?String(t.occurrence):undefined}
     })
     const proposal={id:q.requestId,canonicalCommand:canonical,origin:'symbolic',goal:q.goal,bindings:expectedBindings(s),
       chosenCandidateId,placements,verdicts,coveredPairs,remainingPairs,firstDecisiveEchelon:q.settings?1:2,
       rejectedAlternatives:loser?[loser]:[],premiseRefs:q.scope.candidates,witnessRefs:choice}
     return finish(partial?'partial':'preview',note,{proposal,considered})
   }catch(e){return result(s,q,'blocked',e.message)}
 }
 function expectedBindings(s){return {snapshot:s.id,scope:scope(s),targets:s.targets.map(t=>[t.id,t.op,t.surface,t.origin||t.id,t.endpoints||[],t.guard||''])}}
 function run(s,line,requestId='proposal'){
   try{
     need(typeof line==='string'&&line.length<=512&&!/[;\r\n]/.test(line),'One command at a time')
     const words=line.trim().split(/\s+/)
     need(words.shift()==='atlas.canary','Expected atlas.canary')
     const verb=words.shift()
     if(verb==='help'&&!words.length)return result(s,null,'exhausted','solve distinguish @four --drops 2 · mark @ID · unmark @ID · protect @ID · prove sameInput @board --all · inspect @board · solve collide @board')
     let goal='distinguish',settings,claim
     if(verb==='solve') {goal=words.shift();need(['distinguish','collide'].includes(goal),'Unsupported goal')}
     else if(verb==='prove'){goal='prove';claim=words.shift()}
     else if(['mark','unmark','protect'].includes(verb)){goal=verb==='protect'?'preserve':'trace';settings=verb+':'+(words[0]||'').slice(1)}
     else need(['inspect','trace','compare','capture'].includes(verb),'Unknown command')
     const alias=words.shift()
     need(alias?.startsWith('@')&&(settings||alias==='@'+s.alias),'Unbound alias')
     if(goal==='prove'&&words[0]==='--all')words.shift()
     let drops=2
     if(verb==='solve'&&words[0]==='--drops'){words.shift();const n=words.shift();need(/^\d+$/.test(n),'Invalid drops');drops=Number(n)}
     need(!words.length,'Unexpected arguments')
     const q={schema,requestId,snapshot:s.id,persona,scope:scope(s),goal,tools:s.tools,protect:s.protect||[],exclude:s.exclude||[],budget:{drops,hops:6,evaluations:10000}}
     if(settings)q.settings=settings
     if(claim)q.claim=claim
     if(['inspect','trace','compare','capture'].includes(verb)){
       validate(s,q)
       return result(s,q,'exhausted',s.candidates.length+' symbolic paths',{bindings:expectedBindings(s),paths:s.candidates})
     }
     return planCanary(s,q)
   }catch(e){return result(s,null,'blocked',e.message)}
 }
 function verify(s,r){
   if(r?.disposition!=='preview'||!same(planCanary(s,r.request),r))return false
   // Check the certificate by comparing signature columns, independently of the search bitsets.
   const p=r.proposal
   const eligible=s.candidates.filter(c=>!r.excludedCandidates.includes(c.id))
   const separated=[],remaining=[],columns=new Map()
   for(const x of p.verdicts){
     if(!columns.has(x.placementId))columns.set(x.placementId,new Map())
     columns.get(x.placementId).set(x.candidateId,x.truth)
   }
   for(let i=0;i<eligible.length;i++)for(let j=i+1;j<eligible.length;j++){
     const a=eligible[i].id,b=eligible[j].id
     const differs=[...columns.values()].some(col=>col.get(a)!=null&&col.get(b)!=null&&col.get(a)!==col.get(b))
     ;(differs?separated:remaining).push([a,b])
   }
   return same(separated,p.coveredPairs)&&same(remaining,p.remainingPairs)
 }
 const freeze=s=>json({...s,layers:[...s.layers].sort((a,b)=>a.id<b.id?-1:a.id>b.id?1:0)})
 function session(){
   let current,serial=0
   return {
     dispatch(s,text){
       const r=run(s,text,'p'+(++serial))
       current=r.disposition==='preview'?{frozen:freeze(s),r:structuredClone(r)}:null
       return r
     },
     cancel(){current=null},
     applyCanary(proposalId,s){
       const pending=current
       current=null
       need(pending&&pending.r.proposal.id===proposalId&&pending.frozen===freeze(s)&&verify(s,pending.r),'Stale or invalid proposal')
       const {proposal}=pending.r,watch=new Set(s.watch),protect=new Set(s.protect)
       for(const p of proposal.placements){
         if(p.mode==='unmark')watch.delete(p.id)
         else watch.add(p.id)
         if(p.mode==='protect')protect.add(p.id)
       }
       return {watch:[...watch],protect:[...protect],result:pending.r}
     }
   }
 }
 return {version,persona,schema,operators,command,planCanary,run,verify,session,four,fromRoutes,fromPaths}
})
