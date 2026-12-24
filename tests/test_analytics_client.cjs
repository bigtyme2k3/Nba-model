'use strict';
const assert=require('node:assert/strict');
const {esc,dateOK,partitionName,validateManifest,validatePartition,rankRows,visibleRows,wowySummary,unitValue}=require('../dashboard/analytics.js');
const commit='a'.repeat(40),catalog={player:[{metric:'pts_pg',label:'Points',formula:'PTS / games',unit:'per_game'}],team:[{metric:'net_rating',label:'Net rating',formula:'Off - Def',unit:'points_per_100'}]};
const m={schema:'NBA_ANALYTICS_DASHBOARD_V1',source_commit:commit,as_of_exclusive:'2026-12-23',latest_game_date:'2026-12-22',total_games:1,metric_count:2,catalog,partitions:[{season:2026,phase:'regular',games:1,team_games:2,first_date:'2026-12-22',last_date:'2026-12-22',counts:{player:4,team:2}}]};
assert.equal(validateManifest(m),m);
assert.throws(()=>validateManifest({...m,latest_game_date:m.as_of_exclusive}));
assert.throws(()=>validateManifest({...m,partitions:[...m.partitions,...m.partitions]}));
assert.equal(dateOK('2026-02-30'),false);
assert.equal(partitionName(2026,'regular','player'),'2026-regular-player.json.gz');
assert.throws(()=>partitionName(2026,'../','player'));
assert.equal(esc('<img src=x onerror=alert(1)>'),'&lt;img src=x onerror=alert(1)&gt;');
const row=(id,name,team,val,obs,exposure=100,minutes=200)=>{
  const w=[10,minutes,'2026-12-22',[[val,obs,exposure]]];
  return {id,name,team,team_id:team,player_id:id,windows:{season:w,last5:w,last10:w},recent:[]};
};
const rows=[row('a','Alpha','T1',20,10),row('b','Beta','T2',20,10),row('c','Gamma','T2',10,10),row('d','Missing','T2',null,10)];
const p={schema:m.schema,source_commit:commit,as_of_exclusive:m.as_of_exclusive,season:2026,phase:'regular',scope:'player',rows};
assert.equal(validatePartition(p,m,2026,'regular','player'),p);
assert.throws(()=>validatePartition({...p,source_commit:'b'.repeat(40)},m,2026,'regular','player'));
assert.throws(()=>validatePartition({...p,rows:rows.slice(1)},m,2026,'regular','player'));
const ranked=rankRows(rows,0,'season',10,100,0,'desc');
assert.deepEqual(ranked.map(x=>x.rank),[1,1,3]);
assert.equal(ranked[0].percentile,100*2/3);
assert.equal(visibleRows(ranked,'beta','T2')[0].percentile,ranked[0].percentile);
assert.equal(rankRows(rows,0,'season',10,100,101).length,0);
assert.equal(rankRows(rows,0,'season',11,0,0).length,0);
assert.deepEqual(rankRows(rows,0,'season',10,0,0,'asc').map(x=>x.rank),[1,2,2]);
assert.equal(unitValue(60.5,'percent'),'60.5%');
assert.equal(unitValue(null,'percent'),'—');
const game=(id,donor,complete=1,mins=30,pts=20,ast=5)=>['2026-12-12',id,'T1','opponent',110,105,100,98,complete,[['a','P',mins,pts,ast,6,2,10,5,3],...(donor?[donor]:[])]];
const g={games:[game('1',['b','P',32,15,3,4,1,9,4,2]),game('2',['b','D',null,null,null,null,null,null,null,null],1,20,10,2),game('3',['b','Z',null,null,null,null,null,null,null,null],1,10,10,null),game('4',null),game('5',['b','U',null]),game('6',['b','D',null],0)]};
const w=wowySummary(g,'T1','a','b');
assert.equal(w.groups.with.games,1);
assert.equal(w.groups.without.games,2);
assert.equal(w.groups.without.pts36,24);
assert.equal(w.groups.without.ast36,3.6);
assert.equal(w.groups.without.astN,1);
assert.equal(w.groups.with.off,110);
assert.equal(w.unresolved,2);assert.equal(w.incomplete,1);
assert.equal(w.injuryOut,0);
// Injury-report absence (O) counts as without and is reported separately; unknown (U) and absent stay unresolved.
const gi={games:[...g.games,game('7',['b','O',null,null,null,null,null,null,null,null],1,36,30,6)]};
const wi=wowySummary(gi,'T1','a','b');
assert.equal(wi.groups.without.games,3);assert.equal(wi.injuryOut,1);assert.equal(wi.unresolved,2);
assert.equal(wowySummary(gi,'T1','b','a').injuryOut,0);
console.log('Analytics client: rank, exposure, snapshot identity, escaping and WOWY assertions passed');

// A daily refresh may retain an unchanged partition from an earlier pinned archive.
const mixed={...m,source_commit:'b'.repeat(40),as_of_exclusive:'2026-12-24',
  partitions:[{...m.partitions[0],source_commit:commit,as_of_exclusive:m.as_of_exclusive}]};
assert.equal(validateManifest(mixed),mixed);
assert.equal(validatePartition(p,mixed,2026,'regular','player'),p);
assert.throws(()=>validatePartition({...p,source_commit:mixed.source_commit},mixed,2026,'regular','player'));
assert.throws(()=>validateManifest({...mixed,partitions:[{...mixed.partitions[0],as_of_exclusive:'2026-12-25'}]}));
assert.throws(()=>validateManifest({...mixed,partitions:[{...mixed.partitions[0],as_of_exclusive:'2026-12-22'}]}));
assert.throws(()=>validateManifest({...mixed,partitions:[{...m.partitions[0],source_commit:commit}]}));
console.log('Analytics client: mixed partition provenance assertions passed');
