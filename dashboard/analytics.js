/* NBA outcome analytics: detached from DATA, prices, and prediction logic. */
(function () {
  'use strict';
  const SCHEMA='NBA_ANALYTICS_DASHBOARD_V1', PHASES=['regular','play_in','postseason'], WINDOWS=['season','last5','last10'];
  const esc=v=>String(v??'').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
  const num=v=>typeof v==='number'&&Number.isFinite(v);
  const dateOK=d=>typeof d==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(d)&&!isNaN(Date.parse(d+'T00:00:00Z'))&&new Date(d+'T00:00:00Z').toISOString().slice(0,10)===d;
  const fmt=(v,d=1)=>num(v)?v.toLocaleString('en-US',{maximumFractionDigits:d}):'—';
  const signed=(v,d=1)=>num(v)?(v>0?'+':'')+fmt(v,d):'—';
  const phaseLabel=p=>({regular:'Regular season',play_in:'Play-in',postseason:'Playoffs'}[p]||p);
  const seasonLabel=y=>y+'–'+String(y+1).slice(-2);
  const windowLabel=w=>({season:'Season',last5:'Last 5 games',last10:'Last 10 games'}[w]||w);
  const unitValue=(v,unit)=>!num(v)?'—':unit==='percent'?fmt(v,1)+'%':fmt(v,unit==='per_minute'?3:unit==='ratio'?2:1);
  const partitionName=(season,phase,scope)=>{
    if(!Number.isInteger(season)||season<1900||season>2199||!PHASES.includes(phase)||!['player','team','wowy'].includes(scope))throw Error('Invalid requested partition');
    return season+'-'+phase+'-'+scope+'.json.gz';
  };
  const partIdentity=(m,p)=>({source_commit:p?.source_commit??m.source_commit,as_of_exclusive:p?.as_of_exclusive??m.as_of_exclusive});
  function validateManifest(m){
    if(!m||m.schema!==SCHEMA||!dateOK(m.as_of_exclusive)||!dateOK(m.latest_game_date)||m.latest_game_date>=m.as_of_exclusive||!/^[0-9a-f]{40}$/.test(m.source_commit||'')||!Array.isArray(m.partitions)||!m.partitions.length)throw Error('Invalid analytics manifest');
    const seen=new Set();
    for(const p of m.partitions){
      partitionName(p.season,p.phase,'player');const k=p.season+'-'+p.phase;
      if(seen.has(k)||!dateOK(p.first_date)||!dateOK(p.last_date)||p.first_date>p.last_date||p.last_date>=m.as_of_exclusive||!Number.isInteger(p.games)||p.games<1||p.team_games!==2*p.games||!p.counts||!['player','team'].every(s=>Number.isInteger(p.counts[s])&&p.counts[s]>=0))throw Error('Invalid partition metadata');
      const identity=partIdentity(m,p);
      if(('source_commit' in p)!==('as_of_exclusive' in p)||!/^[0-9a-f]{40}$/.test(identity.source_commit)||!dateOK(identity.as_of_exclusive)||p.last_date>=identity.as_of_exclusive||identity.as_of_exclusive>m.as_of_exclusive)throw Error('Invalid partition provenance');
      seen.add(k);
    }
    for(const scope of ['player','team']){
      const c=m.catalog?.[scope];
      if(!Array.isArray(c)||!c.length||new Set(c.map(x=>x.metric)).size!==c.length||c.some(x=>typeof x.metric!=='string'||typeof x.label!=='string'||typeof x.formula!=='string'||typeof x.unit!=='string'))throw Error('Invalid metric catalog');
    }
    if(m.metric_count!==m.catalog.player.length+m.catalog.team.length||m.total_games!==m.partitions.reduce((n,p)=>n+p.games,0))throw Error('Manifest totals conflict');
    return m;
  }
  function validatePartition(p,m,season,phase,scope){
    const meta=m.partitions.find(x=>x.season===season&&x.phase===phase);if(!meta)throw Error('Unknown snapshot partition');
    const identity=partIdentity(m,meta);
    if(!p||p.schema!==SCHEMA||p.as_of_exclusive!==identity.as_of_exclusive||p.source_commit!==identity.source_commit||p.season!==season||p.phase!==phase||p.scope!==scope)throw Error('Snapshot identity mismatch');
    if(scope==='wowy'){
      if(!Array.isArray(p.games)||p.games.length!==meta.team_games||p.games.some(g=>!Array.isArray(g)||g.length!==10||!dateOK(g[0])||g[0]>=identity.as_of_exclusive||!Array.isArray(g[9])))throw Error('Invalid appearance data');
      return p;
    }
    if(!Array.isArray(p.rows)||p.rows.length!==meta.counts[scope])throw Error('Profile coverage mismatch');
    const ids=new Set();
    for(const r of p.rows){
      if(typeof r.id!=='string'||ids.has(r.id)||typeof r.name!=='string'||typeof r.team!=='string'||typeof r.team_id!=='string'||!Array.isArray(r.recent))throw Error('Invalid profile identity');
      ids.add(r.id);
      for(const win of WINDOWS){
        const w=r.windows?.[win];
        if(!Array.isArray(w)||!Number.isInteger(w[0])||w[0]<1||(w[1]!==null&&(!num(w[1])||w[1]<0))||!dateOK(w[2])||w[2]>=identity.as_of_exclusive||!Array.isArray(w[3])||w[3].length!==m.catalog[scope].length)throw Error('Invalid profile window');
        if(w[3].some(a=>!Array.isArray(a)||a.length!==3||(a[0]!==null&&!num(a[0]))||!Number.isInteger(a[1])||a[1]<0||a[1]>w[0]||(a[2]!==null&&(!num(a[2])||a[2]<0))))throw Error('Invalid metric observation');
      }
    }
    return p;
  }
  function rankRows(rows,index,window,minGames,minMinutes,minExposure,dir='desc'){
    const qualified=[];
    for(const r of rows){
      const w=r.windows?.[window],a=w?.[3]?.[index];
      if(!w||!a||!num(a[0])||a[1]<minGames||(minMinutes>0&&(!num(w[1])||w[1]<minMinutes))||(minExposure>0&&(!num(a[2])||a[2]<minExposure)))continue;
      qualified.push({row:r,value:a[0],observed:a[1],exposure:a[2],games:w[0],minutes:w[1]});
    }
    // Whole qualifying league cohort; ties receive their midrank percentile.
    qualified.sort((a,b)=>a.value-b.value||a.row.id.localeCompare(b.row.id));
    for(let i=0;i<qualified.length;){
      let j=i+1;while(j<qualified.length&&qualified[j].value===qualified[i].value)j++;
      const percentile=100*(i+(j-i)/2)/qualified.length,rank=dir==='asc'?i+1:qualified.length-j+1;
      for(let k=i;k<j;k++){qualified[k].percentile=percentile;qualified[k].rank=rank;}
      i=j;
    }
    return qualified.sort((a,b)=>a.rank-b.rank||a.row.name.localeCompare(b.row.name)||a.row.id.localeCompare(b.row.id));
  }
  function visibleRows(ranked,search,team){
    const q=String(search||'').trim().toLowerCase();
    return ranked.filter(x=>(!team||x.row.team_id===team)&&(!q||(x.row.name+' '+x.row.team).toLowerCase().includes(q)));
  }
  function rating(pts,poss){return num(pts)&&num(poss)&&poss>0?100*pts/poss:null;}
  function wowySummary(data,team,recipient,donor){
    const blank=()=>({games:0,minutes:0,pts:0,ast:0,reb:0,threes:0,ptsN:0,astN:0,rebN:0,threesN:0,ptsMin:0,astMin:0,rebMin:0,threesMin:0,teamPts:0,teamAllowed:0,ownPoss:0,oppPoss:0,teamN:0});
    const groups={with:blank(),without:blank()};let unresolved=0,incomplete=0,injuryOut=0;
    if(!recipient||!donor||recipient===donor)return {groups,unresolved,incomplete,injuryOut};
    for(const g of data?.games||[]){
      if(g[2]!==team||!Array.isArray(g[9]))continue;
      const p=g[9].find(r=>r[0]===recipient),d=g[9].find(r=>r[0]===donor);
      if(!p||p[1]!=='P'||!num(p[2])||p[2]<=0)continue;
      if(g[8]!==1){incomplete++;continue;}
      // O = absent from the box score and listed Out on that day's injury report.
      const group=d?.[1]==='P'&&num(d[2])&&d[2]>0?'with':d&&['D','Z','O'].includes(d[1])?'without':null;
      if(!group){unresolved++;continue;}
      if(d[1]==='O')injuryOut++;
      const a=groups[group];a.games++;a.minutes+=p[2];
      for(const [i,k] of [[3,'pts'],[4,'ast'],[5,'reb'],[6,'threes']]){
        if(num(p[i])){a[k]+=p[i];a[k+'N']++;a[k+'Min']+=p[2];}
      }
      if([g[4],g[5],g[6],g[7]].every(num)&&g[6]>0&&g[7]>0){
        a.teamPts+=g[4];a.teamAllowed+=g[5];a.ownPoss+=g[6];a.oppPoss+=g[7];a.teamN++;
      }
    }
    for(const a of Object.values(groups)){
      for(const k of ['pts','ast','reb','threes'])a[k+'36']=a[k+'Min']>0?36*a[k]/a[k+'Min']:null;
      a.off=rating(a.teamPts,a.ownPoss);a.def=rating(a.teamAllowed,a.oppPoss);
    }
    return {groups,unresolved,incomplete,injuryOut};
  }
  if(typeof module!=='undefined'&&module.exports){module.exports={esc,dateOK,partitionName,validateManifest,validatePartition,rankRows,visibleRows,wowySummary,unitValue};return;}
  const state={scope:'player',season:null,phase:'regular',window:'season',metric:'pts_pg',direction:'desc',search:'',team:'',minGames:10,minMinutes:100,minExposure:0,limit:30,selected:'',donor:'',showWow:false};
  let manifest=null,root=null,frame=null,partition=null,wowy=null,serial=0,wowSerial=0;
  const caches=new Map();
  const remember=(k,p)=>{caches.delete(k);caches.set(k,p);while(caches.size>5)caches.delete(caches.keys().next().value);};
  const option=(v,l,s)=>`<option value="${esc(v)}" ${String(v)===String(s)?'selected':''}>${esc(l)}</option>`;
  const getMeta=()=>manifest?.partitions.find(x=>x.season===state.season&&x.phase===state.phase);
  const getCatalog=()=>manifest.catalog[state.scope];
  const getMetric=()=>getCatalog().find(x=>x.metric===state.metric);
  const metricIndex=()=>getCatalog().findIndex(x=>x.metric===state.metric);
  const active=token=>token===serial&&root?.isConnected;
  const fetchJSON=async file=>{
    const res=await fetch('analytics-data/'+file,{cache:'no-cache',credentials:'same-origin'});
    if(!res.ok)throw Error('Snapshot file unavailable');
    if(!file.endsWith('.gz'))return res.json();
    // Some static hosts transparently decode Content-Encoding; detect the bytes.
    const bytes=new Uint8Array(await res.arrayBuffer());
    if(bytes[0]!==0x1f||bytes[1]!==0x8b)return JSON.parse(new TextDecoder().decode(bytes));
    if(typeof DecompressionStream!=='function')throw Error('Browser does not support gzip analytics snapshots');
    return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).json();
  };
  const chooseDefaults=()=>{
    if(state.phase==='play_in'){state.minGames=1;state.minMinutes=0;}
    else if(state.window==='last5'){state.minGames=3;state.minMinutes=state.scope==='player'?50:0;}
    else if(state.window==='last10'){state.minGames=5;state.minMinutes=state.scope==='player'?75:0;}
    else if(state.phase==='postseason'){state.minGames=3;state.minMinutes=state.scope==='player'?50:0;}
    else{state.minGames=10;state.minMinutes=state.scope==='player'?100:0;}
    state.minExposure=0;
  };
  function groupMetric(m){
    const k=m.metric;
    if(k.startsWith('opp_')||k.startsWith('allowed_'))return 'Opponent performance';
    if(/(fg_pct|two_pct|three_pct|ft_pct|efg_pct|ts_pct|pa_rate|fta_rate|ftm_rate|points_share|shot_equiv)/.test(k))return 'Shooting & shot mix';
    if(/(rating|pace|poss_pg|margin_pg|tov_play|per100|oreb_pct|dreb_pct)/.test(k))return 'Efficiency & possessions';
    if(/(usage|_box_est|_share|ast_tov|ast_fgm)/.test(k))return 'Opportunity & involvement';
    if(/_pm$|_p36$/.test(k))return 'Per-minute & per-36 production';
    return 'Production & observed impact';
  }
  function controlMenu(){
    const seasons=[...new Set(manifest.partitions.map(x=>x.season))].sort((a,b)=>b-a);
    const phases=manifest.partitions.filter(x=>x.season===state.season).map(x=>x.phase).sort((a,b)=>PHASES.indexOf(a)-PHASES.indexOf(b));
    const groups=new Map();
    for(const m of getCatalog()){const g=groupMetric(m);if(!groups.has(g))groups.set(g,[]);groups.get(g).push(m);}
    const teams=[...new Map((partition?.rows||[]).map(r=>[r.team_id,r.team])).entries()].sort((a,b)=>a[1].localeCompare(b[1]));
    return `<div class="an-mode" aria-label="Analytics scope" role="group"><button type="button" data-an-action="player" aria-pressed="${state.scope==='player'}">Players</button><button type="button" data-an-action="team" aria-pressed="${state.scope==='team'}">Teams</button></div>
      <div class="an-filter-grid">
       <label>Season<select id="an-season">${seasons.map(y=>option(y,seasonLabel(y),state.season)).join('')}</select></label>
       <label>Competition<select id="an-phase">${phases.map(p=>option(p,phaseLabel(p),state.phase)).join('')}</select></label>
       <label>Sample window<select id="an-window">${WINDOWS.map(w=>option(w,windowLabel(w),state.window)).join('')}</select></label>
       <label class="an-wide">Metric<select id="an-metric">${[...groups].map(([g,ms])=>`<optgroup label="${esc(g)}">${ms.map(m=>option(m.metric,m.label,state.metric)).join('')}</optgroup>`).join('')}</select></label>
       <label>Team<select id="an-team">${option('','All teams',state.team)}${teams.map(([k,v])=>option(k,v,state.team)).join('')}</select></label>
       <label class="an-search-label">Search ${state.scope==='player'?'players':'teams'}<input id="an-search" type="search" placeholder="${state.scope==='player'?'Player or team name':'Team name'}" value="${esc(state.search)}" autocomplete="off"></label>
      </div>
      <details class="an-qualifiers"><summary>Sample requirements &amp; sort</summary>
        <div class="an-filter-grid">
          <label>Min. observed games<input id="an-min-games" type="number" min="1" max="100" step="1" value="${state.minGames}"></label>
          ${state.scope==='player'?`<label>Min. window minutes<input id="an-min-minutes" type="number" min="0" max="5000" step="1" value="${state.minMinutes}"></label>`:''}
          <label>Min. metric denominator<input id="an-min-exposure" type="number" min="0" max="100000" step="1" value="${state.minExposure}"></label>
          <label>Rank order<select id="an-direction">${option('desc','Highest first',state.direction)}${option('asc','Lowest first',state.direction)}</select></label>
        </div>
      </details>`;
  }
  function heading(){
    const p=getMeta();
    return `<div class="an-heading"><div><h1>Basketball analytics</h1><p class="subtitle">Observed performance · Historical research, not predictions</p></div><span class="badge research">Read-only</span></div>
      <div class="an-provenance"><div><span class="an-label">Snapshot through</span><strong>${esc(manifest.latest_game_date)}</strong></div><div><span class="an-label">Archived games</span><strong>${fmt(manifest.total_games,0)}</strong></div><div><span class="an-label">Metric definitions</span><strong>${fmt(manifest.metric_count,0)}</strong></div></div>
      <p class="an-note">Selected archive: ${esc(p?.first_date||'—')} to ${esc(p?.last_date||'—')} · ${fmt(p?.games,0)} games. Exclusive cutoff ${esc(partIdentity(manifest,p).as_of_exclusive)}. This is a dated snapshot, not a live feed.</p>`;
  }
  function loading(message){
    root.innerHTML=`<div class="page-heading"><h1>Basketball analytics</h1><span class="badge research">Read-only</span></div><div class="empty-state" role="status"><h2>${esc(message)}</h2><p>Loading the dated historical snapshot.</p></div>`;
  }
  function errorView(){
    root.innerHTML='<div class="page-heading"><h1>Basketball analytics</h1></div><div class="empty-state"><h2>Analytics snapshot unavailable</h2><p>No current, valid warehouse export could be read. Prediction tabs are unaffected.</p><button class="button" type="button" data-an-action="retry">Retry</button></div>';
  }
  function normalizeSelection(){
    const seasons=[...new Set(manifest.partitions.map(x=>x.season))].sort((a,b)=>b-a);
    if(!seasons.includes(state.season))state.season=seasons[0];
    const pp=manifest.partitions.filter(x=>x.season===state.season);
    if(!pp.some(x=>x.phase===state.phase))state.phase=pp.find(x=>x.phase==='regular')?.phase||pp[0].phase;
    if(!getMetric())state.metric=state.scope==='player'?'pts_pg':'net_rating';
  }
  async function load(){
    const token=++serial;++wowSerial;loading('Loading analytics');
    try{
      if(!manifest){const m=validateManifest(await fetchJSON('manifest.json'));if(!active(token))return;manifest=m;}
      normalizeSelection();
      const path=partitionName(state.season,state.phase,state.scope),key=manifest.source_commit+'|'+manifest.as_of_exclusive+'|'+path;
      let p=caches.get(key);
      if(!p){p=validatePartition(await fetchJSON(path),manifest,state.season,state.phase,state.scope);remember(key,p);}
      if(!active(token))return;
      partition=p;wowy=null;state.selected='';state.donor='';state.showWow=false;
      render();
    }catch(e){if(active(token))errorView();}
  }
  function render(){
    root.innerHTML=heading()+`<section class="an-controls panel" aria-label="Analytics filters">${controlMenu()}</section><section id="an-results" class="an-results"></section><section id="an-detail" class="an-detail" aria-live="polite"></section><details class="an-method"><summary>Data provenance &amp; metric notes</summary><p>Seasons and competition phases are separate; traded players have separate team-season profiles. Rates pool observed numerator/denominator counts. Nulls and missing exposures stay unavailable. Percentile is the numeric midrank among qualified profiles across the league, not a probability or a quality rating. The same numeric percentile applies regardless of sort or team/search filter.</p><p>Selected partition source archive commit: <code>${esc(partIdentity(manifest,getMeta()).source_commit)}</code>. The snapshot is date-filtered from a pinned archive, not an independently stored first-observed feed. Actual outcome data is descriptive only.</p><p>Box-estimated possessions, usage, assists and rebound opportunities are approximations. Individual fouls are absent from current box scores, so Game Score is unavailable. No player tracking, actual lineup on/off data or market odds are used.</p></details>`;
    renderResults();renderDetail();
  }
  function renderResults(){
    const m=getMetric(),i=metricIndex();
    if(!m||i<0)return;
    const ranked=rankRows(partition.rows,i,state.window,state.minGames,state.scope==='player'?state.minMinutes:0,state.minExposure,state.direction);
    const vis=visibleRows(ranked,state.search,state.team);
    const selected=vis.slice(0,state.limit);
    const league=ranked.length;
    root.querySelector('#an-results').innerHTML=`<div class="an-metric-heading"><div><h2>${esc(m.label)}</h2><p class="an-formula">${esc(m.formula)} ${m.estimated?' · Estimated':''}</p></div><button type="button" class="button an-sort" data-an-action="sort" aria-label="Reverse rank order">${state.direction==='desc'?'High → low':'Low → high'}</button></div>
      <div class="an-table-meta" role="status">${fmt(vis.length,0)} matching · ${fmt(league,0)} qualified league profiles · ${fmt(partition.rows.length,0)} archived profiles</div>
      <p class="an-note an-rank-note">Numeric league percentile; higher means a higher value, not always better. Select a row to inspect its sample and recent games.</p>
      ${selected.length?`<div class="an-table-wrap"><table class="an-table"><thead><tr><th class="an-rank" scope="col">#</th><th scope="col">${state.scope==='player'?'Player / team':'Team'}</th><th class="an-number" scope="col">Value</th><th class="an-number" scope="col">Pctile</th><th class="an-number" scope="col">GP</th><th class="an-exposure an-number" scope="col">Exposure</th></tr></thead><tbody>${selected.map(x=>`<tr class="${x.row.id===state.selected?'an-selected':''}"><td class="an-rank">${x.rank}</td><td><button class="an-entity" type="button" data-an-action="detail" data-an-id="${esc(x.row.id)}" aria-pressed="${x.row.id===state.selected}">${esc(x.row.name)}</button>${state.scope==='player'?`<small>${esc(x.row.team)}</small>`:''}</td><td class="an-number an-val">${esc(unitValue(x.value,m.unit))}</td><td class="an-number"><span class="an-percentile">${fmt(x.percentile,0)}</span><span class="an-pct-track" aria-hidden="true"><span style="width:${Math.max(0,Math.min(100,x.percentile))}%"></span></span></td><td class="an-number" title="Observed games / window games">${fmt(x.observed,0)}<small>/ ${fmt(x.games,0)}</small></td><td class="an-number an-exposure">${fmt(x.exposure,1)}</td></tr>`).join('')}</tbody></table></div>`:'<div class="empty-state"><h2>No eligible profiles</h2><p>Try another metric, time window or sample requirement. Missing observations never become zero.</p></div>'}
      ${vis.length>state.limit?`<button type="button" class="button an-more" data-an-action="more">Show ${Math.min(30,vis.length-state.limit)} more</button>`:''}`;
  }
  const logLabel=k=>({minutes:'MIN',pts:'PTS',ast:'AST',reb:'REB',three_pm:'3PM',three_pa:'3PA',fga:'FGA',ts_pct:'TS%',opp_pts:'Allowed',pace48:'Pace',off_rating:'ORtg',def_rating:'DRtg',net_rating:'Net',efg_pct:'eFG%'}[k]||k);
  function renderDetail(){
    const el=root.querySelector('#an-detail');if(!el)return;
    const row=partition.rows.find(r=>r.id===state.selected),m=getMetric(),i=metricIndex();
    if(!row){el.innerHTML='';return;}
    const headers=state.scope==='player'?manifest.player_log:manifest.team_log;
    const windows=WINDOWS.map(w=>{const v=row.windows[w],a=v[3][i];return `<div class="an-window-card ${w===state.window?'an-active-window':''}"><span class="an-label">${esc(windowLabel(w))}</span><strong>${esc(unitValue(a[0],m.unit))}</strong><small>${fmt(a[1],0)} / ${fmt(v[0],0)} observed games · exposure ${fmt(a[2])}${num(v[1])?` · ${fmt(v[1],0)} min`:''}</small></div>`}).join('');
    let consistency='';
    if(state.scope==='player'&&row.consistency){
      const stats=['pts','ast','reb','three_pm','minutes'],names={pts:'Points',ast:'Assists',reb:'Rebounds',three_pm:'Threes',minutes:'Minutes'};
      consistency=`<h3>Season consistency</h3><p class="an-note">Same season and phase; CV is sample SD divided by mean, shown as a percentage.</p><div class="an-table-wrap"><table class="an-log"><thead><tr><th>Stat</th><th>GP</th><th>Median</th><th>SD</th><th>IQR</th><th>CV</th></tr></thead><tbody>${stats.map(k=>{const a=row.consistency[k]||[];return `<tr><th scope="row">${esc(names[k])}</th><td>${fmt(a[0],0)}</td><td>${fmt(a[3])}</td><td>${fmt(a[1])}</td><td>${fmt(a[4])}</td><td>${num(a[2])?fmt(100*a[2],1)+'%':'—'}</td></tr>`}).join('')}</tbody></table></div>`;
    }
    const ww=state.scope==='player'?`<section class="an-wowy"><h3>With / without teammate</h3><p class="an-note">Descriptive game-level comparison using recorded played and DNP / zero-minute roster records, plus injury-report absences (not in the box score, listed Out that day). Not shared-floor on/off, injury causality or W1 forecasts.</p><button type="button" class="button" data-an-action="wowy">${state.showWow?'Hide comparison':'Explore teammate comparison'}</button><div id="an-wowy-body"></div></section>`:'';
    el.innerHTML=`<div class="panel an-detail-panel"><div class="an-detail-title"><div><span class="an-label">${esc(seasonLabel(state.season))} · ${esc(phaseLabel(state.phase))}</span><h2>${esc(row.name)}</h2>${state.scope==='player'?`<p class="subtitle">${esc(row.team)}</p>`:''}</div><button type="button" class="button ghost" data-an-action="close-detail">Close</button></div><h3>${esc(m.label)} · window comparison</h3><div class="an-window-grid">${windows}</div><h3>Recent actual games</h3><div class="an-table-wrap"><table class="an-log"><thead><tr><th scope="col">Date</th><th scope="col">Opponent</th>${headers.map(k=>`<th scope="col">${esc(logLabel(k))}</th>`).join('')}</tr></thead><tbody>${row.recent.slice().reverse().map(g=>`<tr><td>${esc(g[0].slice(5))}</td><td>${esc(g[1])}</td>${headers.map((k,j)=>`<td>${k.endsWith('pct')&&num(g[j+2])?fmt(g[j+2],1)+'%':fmt(g[j+2],1)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>${consistency}${ww}</div>`;
    if(state.showWow)renderWow();
  }
  async function loadWow(){
    const token=serial,wt=++wowSerial,el=root.querySelector('#an-wowy-body');
    if(el)el.innerHTML='<p class="an-note" role="status">Loading roster appearances…</p>';
    try{
      const file=partitionName(state.season,state.phase,'wowy'),key=manifest.source_commit+'|'+manifest.as_of_exclusive+'|'+file;
      let p=caches.get(key);
      if(!p){p=validatePartition(await fetchJSON(file),manifest,state.season,state.phase,'wowy');remember(key,p);}
      if(!active(token)||wt!==wowSerial||!state.showWow)return;wowy=p;renderWow();
    }catch(e){if(active(token)&&wt===wowSerial&&state.showWow){const x=root.querySelector('#an-wowy-body');if(x)x.innerHTML='<p class="an-note">Roster snapshot unavailable.</p><button type="button" class="button" data-an-action="retry-wowy">Retry</button>';}}
  }
  function renderWow(){
    const box=root.querySelector('#an-wowy-body'),r=partition.rows.find(x=>x.id===state.selected);if(!box||!r||!state.showWow)return;
    if(!wowy){loadWow();return;}
    const peers=partition.rows.filter(x=>x.team_id===r.team_id&&x.player_id!==r.player_id).sort((a,b)=>a.name.localeCompare(b.name));
    if(!peers.some(p=>p.player_id===state.donor))state.donor='';
    const s=wowySummary(wowy,r.team_id,r.player_id,state.donor),a=s.groups.with,b=s.groups.without;
    const lines=[['Games','games',0],['Minutes','minutes',0],['Points / 36','pts36',2],['Assists / 36','ast36',2],['Rebounds / 36','reb36',2],['Threes / 36','threes36',2],['Team offensive rating','off',1],['Team defensive rating','def',1]];
    box.innerHTML=`<label class="an-donor">Teammate<select id="an-donor">${option('','Choose a teammate',state.donor)}${peers.map(p=>option(p.player_id,p.name,state.donor)).join('')}</select></label>${state.donor?`<div class="an-table-wrap"><table class="an-log an-wowy-table"><thead><tr><th>Observed</th><th>With</th><th>Without</th><th>Difference*</th></tr></thead><tbody>${lines.map(([l,k,d])=>`<tr><th scope="row">${esc(l)}</th><td>${fmt(a[k],d)}</td><td>${fmt(b[k],d)}</td><td>${k==='games'||k==='minutes'?'—':num(a[k])&&num(b[k])?esc(signed(b[k]-a[k],d)):'—'}</td></tr>`).join('')}</tbody></table></div><p class="an-note">*Without minus with. ${s.injuryOut?`${fmt(s.injuryOut,0)} of ${fmt(b.games,0)} without games come from injury reports (not in the box score, listed Out that day), not box-score DNPs. `:''}${fmt(s.unresolved,0)} recipient games omitted because teammate status was not resolved; ${fmt(s.incomplete,0)} incomplete roster contexts omitted. Team ratings use ${a.teamN} with / ${b.teamN} without games. ${a.games<3||b.games<3?'Small sample: fewer than 3 games in at least one group. ':''}Player rates pool actual minutes with known stat counts. No sample shrinkage or predictive claim.</p>`:'<p class="an-note">Choose a teammate to compare recorded games in this team stint, season and phase.</p>'}`;
  }
  function resetPartition(){
    state.team='';state.search='';state.limit=30;state.selected='';state.donor='';state.showWow=false;chooseDefaults();load();
  }
  function click(e){
    const b=e.target.closest('[data-an-action]');if(!b||!root.contains(b))return;
    const action=b.dataset.anAction;
    if(action==='retry'){manifest=null;caches.clear();load();return;}
    if(['player','team'].includes(action)&&state.scope!==action){state.scope=action;state.metric=action==='player'?'pts_pg':'net_rating';state.direction='desc';resetPartition();return;}
    if(action==='sort'){state.direction=state.direction==='desc'?'asc':'desc';state.limit=30;const x=root.querySelector('#an-direction');if(x)x.value=state.direction;renderResults();return;}
    if(action==='more'){state.limit+=30;renderResults();return;}
    if(action==='detail'){state.selected=b.dataset.anId;state.donor='';state.showWow=false;++wowSerial;renderResults();renderDetail();root.querySelector('#an-detail')?.scrollIntoView({block:'start',behavior:'instant'});return;}
    if(action==='close-detail'){state.selected='';state.showWow=false;++wowSerial;renderResults();renderDetail();return;}
    if(action==='wowy'){state.showWow=!state.showWow;++wowSerial;renderDetail();return;}
    if(action==='retry-wowy'){loadWow();return;}
  }
  function change(e){
    const id=e.target.id,v=e.target.value;
    if(id==='an-season'){state.season=Number(v);state.phase='regular';normalizeSelection();resetPartition();return;}
    if(id==='an-phase'){state.phase=v;resetPartition();return;}
    if(id==='an-window'){state.window=v;chooseDefaults();state.limit=30;render();return;}
    if(id==='an-metric'){state.metric=v;state.direction=v==='def_rating'?'asc':'desc';state.minExposure=0;state.limit=30;render();return;}
    if(id==='an-team'){state.team=v;state.limit=30;renderResults();return;}
    if(id==='an-direction'){state.direction=v;state.limit=30;renderResults();return;}
    if(id==='an-donor'){state.donor=v;renderWow();return;}
    const rules={'an-min-games':['minGames',1,100],'an-min-minutes':['minMinutes',0,5000],'an-min-exposure':['minExposure',0,100000]};
    if(rules[id]){const [k,min,max]=rules[id],n=Number(v);state[k]=Math.max(min,Math.min(max,Number.isFinite(n)?Math.trunc(n):min));e.target.value=state[k];state.limit=30;renderResults();}
  }
  function open(view){
    const container=document.createElement('section');container.className='analytics-view';view.replaceChildren(container);root=container;
    root.addEventListener('click',click);root.addEventListener('change',change);root.addEventListener('input',e=>{if(e.target.id==='an-search'){state.search=e.target.value;state.limit=30;renderResults();}});
    load();
  }
  window.BasketballAnalytics={open};
}());

