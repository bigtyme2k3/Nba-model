(function () {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, x => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
  const numeric = value => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value));
  const fmt = (value, digits=1) => numeric(value) ? Number(value).toLocaleString('en-US',{minimumFractionDigits:0,maximumFractionDigits:digits}) : '—';
  const signed = (value, digits=1) => numeric(value) ? (Number(value)>0?'+':'')+fmt(value,digits) : '—';
  const odds = value => numeric(value) ? (Number(value)>0?'+':'')+String(Number(value)) : '—';
  const pct = value => numeric(value) ? fmt(Number(value)*100,1)+'%' : '—';
  const timeET = value => {
    const d = new Date(value || '');
    return Number.isFinite(d.getTime()) ? new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'}).format(d)+' ET' : 'Time unavailable';
  };
  const dayLabel = value => {
    const d = new Date(String(value)+'T12:00:00Z');
    return Number.isFinite(d.getTime()) ? new Intl.DateTimeFormat('en-US',{timeZone:'America/New_York',weekday:'short',month:'short',day:'numeric'}).format(d) : 'Date unavailable';
  };
  const started = tip => Boolean(tip && new Date(tip).getTime() <= Date.now());
  const bookName = key => ({fanduel:'FanDuel',draftkings:'DraftKings',fanatics:'Fanatics',novig:'Novig'}[key] || key || 'Unavailable');
  const shortBook = key => ({fanduel:'FD',draftkings:'DK',fanatics:'FAN',novig:'NV'}[key] || '—');
  const statName = stat => ({PTS:'Points',REB:'Rebounds',AST:'Assists',THREES:'Threes',PRA:'Pts + reb + ast'}[stat] || stat);
  // First-quarter record this season (W-L-T); context only, not a model input.
  // Sportsbook links from The Odds API (includeLinks); only https URLs are rendered.
  const bookLink = (url,text) => typeof url==='string'&&/^https:\/\//.test(url)?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${text}</a>`:text;
  const q1Record = (team,inline) => { const q=team?.q1; if(!q||!(q.q1_wins+q.q1_losses+q.q1_ties)) return ''; const text=`1Q ${q.q1_wins}-${q.q1_losses}-${q.q1_ties}`; return inline?`${esc(text)} · `:`<span class="small muted">${esc(text)}</span>`; };
  const projectedSpread = game => !numeric(game.spread?.pred) ? 'Unavailable' : Math.abs(Number(game.spread.pred))<.5 ? "Pick’em" : `${Number(game.spread.pred)>0?(game.home.abbr||game.home.name):(game.away.abbr||game.away.name)} -${fmt(Math.abs(Number(game.spread.pred)))}`;
  const quoteFor = (row, book='') => {
    if(row.decision==='BET' && (!book || row.quote?.book_key===book)) return row.quote;
    const offers=(row.offers||[]).filter(q=>(!book||q.book_key===book)&&q.line===row.line&&q.side===row.direction);
    return offers.length ? offers.reduce((a,b)=>Number(a.odds)>Number(b.odds)?a:b) : (!book ? row.quote : null);
  };
  const filterProps = (rows, filters={}) => {
    const search=String(filters.search||'').trim().toLowerCase();
    const result=rows.filter(r=>(!search || `${r.player} ${r.team} ${r.opp}`.toLowerCase().includes(search))
      && (!filters.game||r.game===filters.game) && (!filters.stat||r.stat===filters.stat)
      && (!filters.direction||r.direction===filters.direction) && (!filters.decision||r.decision===filters.decision)
      && (!filters.book||Boolean(quoteFor(r,filters.book))));
    if(filters.sort==='gap'&&filters.stat) return result.sort((a,b)=>Math.abs(b.gap??0)-Math.abs(a.gap??0));
    return result.sort((a,b)=>filters.sort==='time' ? String(a.tip).localeCompare(String(b.tip))||String(a.player).localeCompare(String(b.player)) : String(a.player).localeCompare(String(b.player))||String(a.stat).localeCompare(String(b.stat)));
  };
  const groupedQuotes = offers => {
    const grouped=new Map();
    for(const q of offers||[]) {
      const key=q.book_key+'|'+q.line;
      const row=grouped.get(key)||{book_key:q.book_key,line:q.line};
      if(q.side==='OVER'||q.side==='UNDER') row[q.side]=q.odds;
      grouped.set(key,row);
    }
    return [...grouped.values()].sort((a,b)=>String(a.book_key).localeCompare(String(b.book_key))||a.line-b.line);
  };
  const badge=(text,kind='')=>`<span class="badge ${kind}">${esc(text)}</span>`;
  // Phase history uses the archived market line from that pass, not a closing quote.
  const resultMark = v => v===true?badge('Correct ✓','bet'):v===false?badge('Incorrect ✗','warning'):badge('Not graded');
  const winnerBy = (team,margin) => numeric(margin)&&team?`${team} by ${fmt(Math.abs(Number(margin)),2)}`:'—';
  const historyLine = (label,value) => `<div class="history-pair"><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`;
  const historySection = (label,right,lines) => `<section class="history-section"><div class="history-section-head"><h4>${esc(label)}</h4>${resultMark(right)}</div><dl>${lines.join('')}</dl></section>`;
  function gameTeamTotals(game) {
    const t=game.team_totals||{}, model=t.model||{}, market=t.market_implied||{};
    const rows=['away','home'].map(side=>`<tr><td>${esc(game[side]?.abbr||game[side]?.name||side)}</td><td>${esc(fmt(model[side],2))}</td><td>${esc(fmt(market[side],2))}</td></tr>`).join('');
    return `<div class="game-team-totals"><h3 class="review-heading">Team totals</h3><table class="quote-table team-preview-table"><thead><tr><th>Team</th><th>Model</th><th>Implied market</th></tr></thead><tbody>${rows}</tbody></table><p class="snapshot-note">Derived from game spread and total, not direct team-total quotes.</p></div>`;
  }
  function historyTeamTotals(pair) {
    if(!pair?.home||!pair?.away) return '';
    const cards=['away','home'].map(side=>{
      const r=pair[side];
      const pts=v=>numeric(v)?fmt(v,2)+' pts':'—';
      return `<div class="history-team"><strong>${esc(r.team)}</strong><dl>${historyLine('Model total',fmt(r.model,2))}${historyLine('Implied market total',fmt(r.market_implied,2))}${historyLine('Actual points',fmt(r.actual,0))}${historyLine('Model error',pts(r.model_error))}${historyLine('Implied market error',pts(r.market_error))}</dl><p class="snapshot-note">Opponent prior points-allowed rank: ${r.opponent_defense_rank!=null?esc(fmt(r.opponent_defense_rank,0)):'Unavailable'}</p></div>`;
    }).join('');
    return `<div class="history-team-totals"><h4>Team totals · derived</h4><div class="history-team-grid">${cards}</div></div>`;
  }
  const teamPhaseLabel = phase => phase==='EARLY'?'Early':'Adjusted';
  const teamSampleText = (v,n) => v?.team_games?`${fmt(v.team_games,0)} team scores · ${fmt(v.dates,0)} dates`:n||'No verified team scores';
  function teamTotalsTable(rows) {
    return `<div class="table-wrap"><table class="quote-table team-totals-table"><thead><tr><th>Group</th><th>Team scores</th><th>Model MAE (all)</th><th>Matched</th><th>Model MAE (matched)</th><th>Implied market MAE</th></tr></thead><tbody>${rows.map(([label,r])=>`<tr><td>${esc(label)}</td><td>${esc(fmt(r.team_games,0))}</td><td>${esc(fmt(r.model_mae,2))}</td><td>${esc(fmt(r.matched_team_games,0))}</td><td>${esc(fmt(r.matched_model_mae,2))}</td><td>${esc(fmt(r.market_implied_mae,2))}</td></tr>`).join('')}</tbody></table></div>`;
  }
  function teamTotalsSummary(report) {
    if(!report?.phases) return '<section class="team-totals-report"><h3>Team totals</h3><p class="small muted">Awaiting the next team-score accuracy report.</p></section>';
    const phases=['EARLY','ADJUSTED'], names={home:'Home team',away:'Away team',TOP_10:'Top 10',MIDDLE_10:'Middle 10',BOTTOM_10:'Bottom 10',UNRANKED:'Unranked'};
    const phaseCards=phases.map(phase=>{
      const v=report.phases[phase]||{}, latest=v.latest_date||{};
      const direction=v.directions_graded?`${fmt(v.directions_correct,0)}/${fmt(v.directions_graded,0)} (${pct(v.direction_rate)})`:'—';
      const lines=[historyLine('Model MAE (all)',fmt(v.model_mae,2)),historyLine('Matched team scores',fmt(v.matched_team_games,0)),historyLine('Model MAE (matched)',fmt(v.matched_model_mae,2)),historyLine('Implied market MAE',fmt(v.market_implied_mae,2)),historyLine('Direction vs implied',direction)];
      if(latest.team_games) lines.push(historyLine('Latest date model / implied MAE',`${fmt(latest.matched_model_mae,2)} / ${fmt(latest.market_implied_mae,2)}`));
      return `<article class="team-phase-card"><h4>${teamPhaseLabel(phase)}</h4><p class="small muted">${esc(teamSampleText(v))}</p><dl>${lines.join('')}</dl></article>`;
    }).join('');
    const breakdown=k=>phases.map(phase=>`<h4 class="review-heading">${teamPhaseLabel(phase)}</h4>${teamTotalsTable(Object.entries(report.phases[phase]?.[k]||{}).map(([name,v])=>[names[name]||name,v]))}`).join('');
    return `<section class="team-totals-report"><h3>Team totals · prediction accuracy</h3><p class="subtitle">${esc(report.first_date||'No eligible dates')}${report.latest_date?' to '+esc(report.latest_date):''}. Early and adjusted overlap; do not combine their samples. MAE is in points (lower is better).</p><div class="history-team-grid">${phaseCards}</div><p class="small muted">Implied market totals combine the archived game total and spread. They are not direct sportsbook team-total lines or closing quotes. Direction compares against that implied total; no wagers or ROI are inferred.</p><details class="details-link"><summary>Home / away accuracy</summary>${breakdown('by_venue')}</details><details class="details-link"><summary>Accuracy by opponent scoring defense</summary><p class="small muted">Opponent rank uses points allowed per game in the same clean-era season window, strictly before each slate. Requires all 30 teams with 5+ prior games; not pace-adjusted defensive rating.</p>${breakdown('by_opponent_defense')}</details><details class="details-link"><summary>Accuracy by team</summary>${breakdown('by_team')}</details></section>`;
  }
  function gameHistory(rows) {
    if(!rows||!rows.length) return '';
    const body=rows.slice(0,60).map(r=>{
      const [away,home]=String(r.game||'').split(' @ ');
      const homeLine=numeric(r.market_home_line)?Number(r.market_home_line):null;
      const modelMargin=numeric(r.pred_home_margin)?Number(r.pred_home_margin):null;
      const atsDelta=modelMargin!==null&&homeLine!==null?modelMargin+homeLine:null;
      const atsSide=atsDelta===null||!away||!home?'—':atsDelta===0?'No lean':atsDelta>0?`${home} ${signed(homeLine,2)}`:`${away} ${signed(-homeLine,2)}`;
      const totalDelta=numeric(r.pred_total)&&numeric(r.market_total)?Number(r.pred_total)-Number(r.market_total):null;
      const totalSide=totalDelta===null?'—':totalDelta>0?'Over':totalDelta<0?'Under':'No lean';
      const totalError=value=>numeric(value)&&numeric(r.total)?fmt(Math.abs(Number(value)-Number(r.total)),2)+' pts':'—';
      const phase=r.phase==='EARLY'?'Early':r.phase==='ADJUSTED'?'Adjusted':r.phase||'Unknown phase';
      return `<article class="history-card"><header class="history-card-head"><strong>${esc(r.game)}</strong><span class="small muted">${esc(dayLabel(r.date))} · ${esc(phase)}</span></header><div class="history-sections">${historySection('Winner',r.winner_right,[historyLine('Model',winnerBy(r.pred_winner,r.pred_home_margin)),historyLine('Final',winnerBy(r.winner,r.home_margin))])}${historySection('Spread',r.ats_right,[historyLine('Recorded home line',homeLine!==null?signed(homeLine,2):'—'),historyLine('Model ATS side',atsSide)])}${historySection('Total',r.ou_right,[historyLine('Model total',fmt(r.pred_total,2)),historyLine('Recorded market total',fmt(r.market_total,2)),historyLine('Actual total',fmt(r.total,0)),historyLine('Model direction',totalSide),historyLine('Model error',totalError(r.pred_total)),historyLine('Market error',totalError(r.market_total))])}</div>${historyTeamTotals(r.team_totals)}</article>`;
    }).join('');
    return `<details class="details-link game-history"><summary>Graded game predictions (${fmt(rows.length,0)})</summary><p class="small muted">Recorded market lines are from each prediction phase, not verified closing lines. Spreads are shown from the home team's perspective (the second team listed). Grades use the recorded line; error is the absolute difference from the final total.${rows.length>60?' Showing the latest 60 records.':''}</p><div class="history-list">${body}</div></details>`;
  }
  if(typeof module!=='undefined' && module.exports) {
    module.exports={esc,numeric,fmt,signed,odds,pct,timeET,dayLabel,quoteFor,filterProps,groupedQuotes,gameHistory,gameTeamTotals,historyTeamTotals,teamTotalsSummary};
    return;
  }

  const D=window.DATA||{}, props=D.props||[], games=D.games||[];
  const state={tab:'today',filters:{search:'',game:'',stat:'',book:'',direction:'',decision:'',sort:'player'},limit:25,game:'',resultDate:'',resultBook:'',resultOutcome:''};
  const view=document.getElementById('view');
  const button=(text,action,extra='',primary=false)=>`<button type="button" class="button ${primary?'primary':''}" data-action="${esc(action)}" ${extra}>${esc(text)}</button>`;
  const heading=(title,subtitle='',aside='')=>`<div class="page-heading"><div><h1>${esc(title)}</h1>${subtitle?`<p class="subtitle">${esc(subtitle)}</p>`:''}</div>${aside}</div>`;
  const empty=(title,message,action='')=>`<div class="empty-state"><h2>${esc(title)}</h2><p>${esc(message)}</p>${action}</div>`;
  const metric=(label,value,accent=false)=>`<div><span class="metric-label">${esc(label)}</span><span class="metric-value ${accent?'accent':''}">${esc(value)}</span></div>`;
  const gatePending=()=>{
    const market=D.calibration?.markets?.prop_price;
    return !market || market.status==='MARKET_ONLY' || market.validation==='INSUFFICIENT_DATED_EVIDENCE';
  };
  const options=(items,selected)=>items.map(([value,label])=>`<option value="${esc(value)}" ${value===selected?'selected':''}>${esc(label)}</option>`).join('');
  function progress(label,current,target) {
    const amount=Number(current)||0, maximum=Number(target)||1;
    return `<div class="progress-item"><div class="progress-text"><span>${esc(label)}</span><span>${fmt(amount,0)} / ${fmt(maximum,0)}</span></div><div class="progress-track" role="progressbar" aria-label="${esc(label)}" aria-valuenow="${amount}" aria-valuemin="0" aria-valuemax="${maximum}"><div class="progress-fill" style="width:${Math.max(0,Math.min(100,amount/maximum*100))}%"></div></div></div>`;
  }
  function calibrationResult(c) {
    if(c.validation!=='PASSED'&&c.validation!=='REJECTED_HOLDOUT') return '';
    const w=Number(c.shrink||0), cand=numeric(c.candidate_shrink)?Number(c.candidate_shrink):w;
    const text=c.validation==='REJECTED_HOLDOUT'?`The fitted model weight (${fmt(cand*100,0)}%) did worse than the market on later dates, so calibrated probabilities stay at the market's.`
      :w>0?`Model weight ${fmt(w*100,0)}%: calibrated probabilities blend the model into the market, and edges can appear.`
      :'Model weight 0%: the best fit on earlier dates trusts the market fully, so calibrated probabilities equal the market\u2019s and there is no edge, so no QUALIFIED bet yet (data-collection picks are labelled BET but are not edge bets).';
    return `<p class="small"><strong>Result:</strong> ${esc(text)} (fit through ${esc(c.train_through||'—')}, tested from ${esc(c.holdout_from||'—')}).</p>`;
  }
  function top10Calibration() {
    const t=D.top10_calibration||{}, r=t.top10||{}, tm=t.temporal||{}, live=t.live_data_collection?.record||{};
    if(!r.n) return '';
    const family=D.calibration?.markets?.prop_price?.model_family_id, built=Date.parse(t.generated_at_utc||'');
    if(family&&t.model_family_id&&family!==t.model_family_id) return '<p class="small muted"><strong>Top-10 check (research only):</strong> the last report was for a previous model and is hidden until it is rebuilt.</p>';
    const stale=!Number.isFinite(built)||Date.now()-built>3*864e5;
    const ci=(k)=>{const v=r.intervals_95?.[k];return Array.isArray(v)?` [95% range ${pct(v[0])} to ${pct(v[1])}]`:'';};
    const verdict=tm.status==='MODEL_ADDS_INFORMATION'?`the strongest opinions add information (weight ${fmt(tm.fitted_shrink*100,0)}%)`
      :tm.status==='MARKET_AS_GOOD_OR_BETTER'?'the market is as good or better on later dates (weight 0%)':'not enough dated evidence yet';
    const sample=t.evidence?.status==='SAMPLE_SUFFICIENT'?'':` Exploratory: ${fmt(t.evidence?.dates||0,0)} of ${fmt(t.evidence?.min_dates||20,0)} dates needed, so this is not evidence of an edge either way.`;
    const liveText=live.n?` Data-collection picks actually issued: ${fmt(live.n,0)} graded, won ${pct(live.win_rate)}, follow ${pct(live.follow_roi)}, fade ${pct(live.fade_roi)}.`:'';
    return `<p class="small"><strong>Top-10 check (research only):</strong> on each day\u2019s 10 strongest opinions (${fmt(r.n,0)} graded, chosen before results) the model averaged ${pct(r.mean_model_probability)} and the market ${pct(r.mean_market_probability)}; they won ${pct(r.win_rate)}. Follow ${pct(r.follow_roi)}${ci('follow_roi')}, fade at recorded prices ${pct(r.fade_roi)}${ci('fade_roi_recorded')}. Later-date test: ${esc(verdict)}.${esc(sample)}${esc(liveText)}${stale?' <span class="muted">(report more than 3 days old)</span>':''}</p>`;
  }
  function freshness() {
    const waiting=D.slate_status==='AWAITING_PREDICTIONS', stamp=D.generated||D.last_successful_prediction_at;
    document.getElementById('slate-freshness').innerHTML=`<strong class="${waiting?'waiting':''}">${waiting?'Awaiting today’s predictions':esc(dayLabel(D.date))}</strong><span title="${esc(stamp||'No successful refresh')}">${D.generated?'Updated':'Last refresh'} ${esc(stamp?timeET(stamp):'unavailable')}</span>`;
    const h=D.data_health||{};
    document.getElementById('summary-strip').innerHTML=[[games.length,'Games'],[h.modeled_players||0,'Players'],[h.quote_rows||0,'Prop quotes'],[(D.best_bets||[]).length,'Qualified']].map(([value,label])=>`<div class="summary-item"><div class="summary-value ${label==='Qualified'&&value?'accent':''}">${fmt(value,0)}</div><div class="summary-label">${label}</div></div>`).join('');
  }
  function calibrationPanel() {
    if(D.slate_status==='AWAITING_PREDICTIONS') return empty('Awaiting today’s predictions','Current-slate cards will appear after the next successful refresh. Previous-slate cards stay in Results.');
    if((D.best_bets||[]).length) return '';
    if(!D.data_health?.quote_rows) return empty('Awaiting sportsbook quotes','Current prices will appear when the market feed provides dated sportsbook offers.');
    if(!props.length) return empty('Awaiting player projections','Sportsbook quotes are loaded. Player projections will appear after the next successful model refresh.');
    const pending=gatePending();
    const blocks=Object.entries(D.qualification_audit?.rejection_counts||{})
      .filter(([key])=>key!=='QUALIFIED_GAME_MARKET'&&key!=='PRICED_PROP_SIGNAL')
      .sort((a,b)=>b[1]-a[1]).slice(0,3)
      .map(([key,n])=>`${key.replaceAll('_',' ').toLowerCase()}: ${n}`).join(' · ');
    return `<section class="panel calibration-panel"><div>${badge(pending?'Validation in progress':'Research mode','warning')}<h2>${pending?'Calibration in progress':'No qualified bets in this snapshot'}</h2><p>${pending?'Projections and prices are available. BET signals unlock when later-date validation passes.':'The model has not identified a qualifying play at the recorded lines and prices.'}</p>${blocks?`<p class="small muted">Leading blocks: ${esc(blocks)}</p>`:''}</div>${button('Explore player props','view-props','',true)}</section>`;
  }
  function gameQuoteTable(game) {
    const quotes=game.market_quotes||[];
    if(!quotes.length) return '<p class="snapshot-note">Exact sportsbook quotes are unavailable for this snapshot. Model projections remain visible.</p>';
    const keys=[...new Set(quotes.map(q=>q.book_key))].sort();
    const cell=(book,market,side)=>{
      const q=quotes.find(x=>x.book_key===book&&x.market===market&&x.side===side);
      return q?bookLink(q.link,`${esc(market==='SPREAD'?signed(q.line):fmt(q.line))}<small>${esc(odds(q.price))}</small>`):'—';
    };
    return `<p class="review-heading">Spread · exact handicap and price</p><table class="quote-table"><thead><tr><th>Book</th><th>${esc(game.away.abbr||'Away')}</th><th>${esc(game.home.abbr||'Home')}</th></tr></thead><tbody>${keys.map(book=>`<tr><td>${esc(shortBook(book))}</td><td>${cell(book,'SPREAD','AWAY')}</td><td>${cell(book,'SPREAD','HOME')}</td></tr>`).join('')}</tbody></table><p class="review-heading">Total · exact line and price</p><table class="quote-table"><thead><tr><th>Book</th><th>Over</th><th>Under</th></tr></thead><tbody>${keys.map(book=>`<tr><td>${esc(shortBook(book))}</td><td>${cell(book,'TOTAL','OVER')}</td><td>${cell(book,'TOTAL','UNDER')}</td></tr>`).join('')}</tbody></table><p class="snapshot-note">Quotes captured ${esc(timeET(game.priced_at))}. Each price belongs to the line directly above it.</p>`;
  }
  function marketNote(game,kind) {
    const model=kind==='SPREAD'?game.spread:game.totals;
    const q=model?.selected_quote||model?.reference_quote||(game.market_quotes||[]).find(x=>x.market===kind);
    if(!q) return 'Book quote unavailable';
    const label=kind==='SPREAD'?(q.side==='HOME'?game.home.abbr:game.away.abbr)+' '+signed(q.line):q.side+' '+fmt(q.line);
    return `${shortBook(q.book_key)} · ${label} (${odds(q.price)})`;
  }
  function gameCard(game,expanded=false) {
    const index=games.indexOf(game), isStarted=started(game.tip);
    const bet=(D.best_bets||[]).some(b=>b.game===game.display_name);
    return `<article class="game-card"><div class="game-top"><span>${esc(timeET(game.tip))}</span>${badge(isStarted?'Started · pregame snapshot':bet?'Qualified bet':'Pregame',bet&&!isStarted?'bet':'')}</div><div class="team-row"><div class="team-name"><span class="team-code">${esc(game.away.abbr||'AWY')}</span><span>${esc(game.away.name)}</span></div>${q1Record(game.away)}</div><div class="team-row"><div class="team-name"><span class="team-code">${esc(game.home.abbr||'HME')}</span><span>${esc(game.home.name)}</span></div><span class="small muted">${q1Record(game.home,true)}HOME</span></div><div class="game-models"><div>${metric('Model spread',projectedSpread(game),true)}<p class="market-note">${esc(marketNote(game,'SPREAD'))}</p></div><div>${metric('Model total',fmt(game.totals?.pred),true)}<p class="market-note">${esc(marketNote(game,'TOTAL'))}</p></div></div>${gameTeamTotals(game)}<details class="details-link" ${expanded?'open':''}><summary>Compare books &amp; view game props</summary><div class="details-content">${gameQuoteTable(game)}${numeric(game.spread?.shadow_anchored_margin)?`<p class="snapshot-note">Shadow spread: ${esc(projectedSpread({spread:{pred:game.spread.shadow_anchored_margin},home:game.home,away:game.away}))}. Market-anchored research scenario only, not a bet.</p>`:''}${button('Player props','game-props',`data-game-index="${index}"`)}</div></details>${window.LinemateReview?.render(game,D.date,index)||''}</article>`;
  }
  function modelPicks() {
    const picks=D.model_picks||[];
    if(!picks.length) return '';
    const card=p=>`<article class="panel"><div class="small muted">${esc(p.game)} · ${esc(timeET(p.tip))}</div><h2 class="inline-title">${esc(p.player)} ${esc(statName(p.stat))} ${esc(String(p.side||'').toLowerCase())} ${esc(fmt(p.line))}</h2><p class="subtitle">${esc(bookName(p.book_key))} ${esc(odds(p.odds))} · fade ${esc(odds(p.opposite_odds))} · model ${esc(fmt(p.projection))} · 1u</p></article>`;
    const group=(phase,title,note)=>{const rows=picks.filter(p=>p.phase===phase);return rows.length?`<div class="section-heading"><h2>${title}</h2>${badge(note,'research')}</div><div class="game-grid">${rows.map(card).join('')}</div>`:'';};
    const early=picks.some(p=>p.phase==='EARLY'), adjusted=picks.some(p=>p.phase==='ADJUSTED');
    return group('EARLY','Early picks','Before the injury report')+group('ADJUSTED','Adjusted picks','After the injury report')
      +(early&&!adjusted?'<p class="small muted">Adjusted picks post about 75 minutes before each group of tips, after the injury report.</p>':'')
      +'<p class="small muted">Data-collection picks: the model\u2019s strongest opinions, flat 1 unit, graded both ways (follow and fade). Not qualified bets.</p>';
  }
  function qualifiedBets() {
    if((D.model_picks||[]).length) return modelPicks()+qualifiedOnly();
    return qualifiedOnly(true);
  }
  function qualifiedOnly(includeData=false) {
    const bets=(D.best_bets||[]).filter(b=>!started(b.tip)&&(includeData||b.bet_tier!=='DATA_COLLECTION'));
    if(!bets.length) return '';
    return `<div class="section-heading"><h2>${includeData?"Model picks":"Qualified picks"}</h2>${badge("Forward test","bet")}</div><div class="game-grid">${bets.map(b=>`<article class="panel"><div class="small muted">${esc(b.game)}</div>${b.bet_tier==='DATA_COLLECTION'?badge('Data bet · not qualified','research'):badge('Qualified','bet')}<h2 class="inline-title">${esc(b.play)}</h2><p class="subtitle">${esc(bookName(b.book_key))} · ${esc(odds(b.market_odds))} · ${esc(fmt(b.units))}u</p></article>`).join('')}</div>`;
  }
  function renderToday() {
    const previews=props.filter(r=>r.direction&&r.line!==null&&!r.availability_block&&!started(r.tip)).filter((r,i,all)=>all.findIndex(x=>x.player===r.player)===i).slice(0,3);
    view.innerHTML=heading('Your daily court view',`${fmt(games.length,0)} games · ${fmt(D.data_health?.modeled_players||0,0)} players projected`,badge('Forward testing','research'))+calibrationPanel()+qualifiedBets()+`<div class="section-heading"><h2>Today’s slate</h2><button data-action="view-games" type="button">All games →</button></div><div class="game-grid">${games.map(g=>gameCard(g)).join('')||empty('No current games','The current slate will appear after a successful refresh.')}</div>`+(previews.length?`<div class="section-heading"><h2>Research previews</h2><span class="small muted">Projections to explore</span></div><div class="watch-grid">${previews.map(row=>`<article class="watch-card">${badge('Research','research')}<p><strong>${esc(row.player)}</strong><br><span class="small muted">${esc(statName(row.stat))}</span></p>${metric('Projection',fmt(row.projection),true)}<p class="subtitle">Model lean ${esc(row.direction.toLowerCase())} ${esc(fmt(row.line))}</p>${button('View player','player-props',`data-player="${esc(row.player)}"`)}</article>`).join('')}</div>`:'');
  }
  function renderGames() {
    view.innerHTML=heading('Games','Model projections, exact book quotes and your private Linemate review.')+`<div class="filters"><label class="small muted" for="game-select">Matchup</label><select class="search-input" id="game-select">${options([['','All games'],...games.map(g=>[g.display_name,g.display_name])],state.game)}</select></div><div class="game-grid" id="games-list">${games.filter(g=>!state.game||g.display_name===state.game).map(g=>gameCard(g,Boolean(state.game))).join('')||empty('No current games','Waiting for a dated slate.')}</div>`;
  }
  function propComparison(row) {
    const grouped=groupedQuotes(row.offers);
    if(!grouped.length) return '<p class="snapshot-note">Exact book comparisons are unavailable for this snapshot.</p>';
    return `<table class="quote-table"><thead><tr><th>Book</th><th>Line</th><th>Over</th><th>Under</th></tr></thead><tbody>${grouped.map(q=>`<tr><td>${bookLink((row.offers||[]).find(o=>o.book_key===q.book_key&&o.link)?.link,esc(shortBook(q.book_key)))}</td><td>${esc(fmt(q.line))}</td><td>${esc(odds(q.OVER))}</td><td>${esc(odds(q.UNDER))}</td></tr>`).join('')}</tbody></table><p class="snapshot-note">Prices are recorded quotes. Compare the same line and side. Captured ${esc(timeET(row.offers[0]?.captured_at))}.</p>`;
  }
  function linematePropUrl(row) {
    const game=games.find(g=>g.display_name===row.game);
    return game?window.LinemateReview.matchupUrl(game,D.date):'https://linemate.io/nba';
  }
  function propCard(row) {
    const quote=quoteFor(row,state.filters.book), isStarted=started(row.tip);
    const blocked=row.availability_block;
    const blockText=String(row.block_reason||'availability').replaceAll('_',' ').toLowerCase();
    const dataBet=row.bet_tier==='DATA_COLLECTION';
    const stateLabel=isStarted?'Pregame record':blocked?'Availability blocked':row.decision==='BET'?(dataBet?'Data bet · 1u':'Qualified BET'):'Research';
    return `<details class="prop-card"><summary><div class="prop-header"><span class="player-name">${esc(row.player)}</span>${badge(stateLabel,row.decision==='BET'&&!isStarted?'bet':blocked?'warning':'research')}</div><div class="prop-meta">${esc(statName(row.stat))} · ${esc(row.team)} vs ${esc(row.opp)} · ${esc(timeET(row.tip))}</div><div class="prop-numbers">${metric('Model',fmt(row.projection),true)}${metric('Book line',fmt(row.line))}${metric('Gap',signed(row.gap))}</div><div class="prop-bottom"><span>${row.direction?'Model lean '+esc(row.direction.toLowerCase()):'No directional lean'}</span><span class="quote-price">${quote?esc(shortBook(quote.book_key)+' '+odds(quote.odds)):'Price unavailable'}</span></div><div class="expand-hint">Minutes, recent averages &amp; all sportsbook lines ↓</div></summary><div class="prop-expanded"><div class="detail-metrics">${metric('Expected min',fmt(row.minutes))}${metric('Last 5 avg',fmt(row.last5))}${metric('Last 10 avg',fmt(row.last10))}</div><div class="small muted">${esc((row.role||'Role unavailable').replaceAll('_',' '))} · Rotation ${esc((row.rotation_risk||'unknown').toLowerCase())}<br>Availability: ${esc(row.injury_status==='ACTIVE_OR_UNKNOWN'?'No confirmed restriction recorded':(row.injury_status||'Unknown').replaceAll('_',' '))}</div>${row.minutes_delta?`<p class="small muted">Opportunity adjustment: ${esc(signed(row.minutes_delta))} minutes${row.vacancy_sources?' · '+esc(row.vacancy_sources):''}</p>`:''}${row.minutes_guard?`<p class="small muted">Minutes risk: projected ${esc(fmt(row.minutes))} vs last-5 ${esc(fmt(row.recent_minutes))}. Stabilized minutes ${esc(fmt(row.shadow_stabilized_minutes))} is shadow-only.</p>`:''}<p class="info-note">${blocked?'Signal blocked: '+blockText+'.':row.decision==='BET'?(dataBet?'Data-collection bet: one of the model\u2019s 10 strongest opinions today, flat 1 unit, issued to measure the model (follow or fade). It did not pass the qualification rules.':'This play passed the recorded decision rules. Verify the current book line and price.'):gatePending()?'Calibration pending. The gap is a projection comparison; this is a research observation.':'This observation did not pass all qualification rules.'}</p>${row.decision==='BET'?`<p class="small">Recorded model probability ${esc(pct(row.model_probability))} · EV ${esc(pct(row.ev))}</p>`:''}${propComparison(row)}<p class="small muted">Compare recent form, home/away and teammate splits in <a href="${esc(window.LinemateReview?linematePropUrl(row):'https://linemate.io/nba')}" target="_blank" rel="noopener noreferrer">Linemate ↗</a>. Save observations under this matchup in Games.</p></div></details>`;
  }
  function renderProps() {
    const f=state.filters;
    const filtersOpen=document.querySelector('.filter-toggle')?.open??window.matchMedia('(min-width:900px)').matches;
    const select=(id,label,items)=>`<label for="${id}">${esc(label)}<select id="${id}">${options(items,f[id.replace('filter-','')])}</select></label>`;
    view.innerHTML=heading('Player props','Explore projections, minutes and exact book prices.',badge(`${props.length} projections`,'research'))+`<section class="filters" aria-label="Prop filters"><div class="search-wrap"><input class="search-input" id="player-search" type="search" placeholder="Search a player or team" aria-label="Search a player or team" value="${esc(f.search)}">${button('Reset','reset-filters','',false)}</div><details class="filter-toggle" ${filtersOpen?'open':''}><summary>Filters · game, stat, book and model lean</summary><div class="filter-grid">${select('filter-game','Game',[['','All games'],...games.map(g=>[g.display_name,g.display_name])])}${select('filter-stat','Stat',[['','All stats'],...['PTS','REB','AST','THREES','PRA'].map(s=>[s,statName(s)])])}${select('filter-book','Sportsbook',[['','All books'],...['fanduel','draftkings','fanatics','novig'].map(b=>[b,bookName(b)])])}${select('filter-direction','Model lean',[['','Over & under'],['OVER','Over'],['UNDER','Under']])}${select('filter-decision','Status',[['','All projections'],['BET','Qualified only'],['RESEARCH','Research only']])}${select('filter-sort','Sort',[['player','Player A–Z'],['time','Game time'],...(f.stat?[['gap','Largest gap in this stat']]:[])])}</div></details></section><div class="filter-footer"><span id="props-count" role="status"></span><span>Tap a player for detail</span></div><div id="props-list" class="prop-grid"></div><div id="props-more"></div>`;
    renderPropRows();
  }
  function renderPropRows() {
    const rows=filterProps(props,state.filters), visible=rows.slice(0,state.limit);
    const players=new Set(rows.map(r=>r.player)).size;
    document.getElementById('props-count').textContent=`${rows.length} projection${rows.length===1?'':'s'} · ${players} player${players===1?'':'s'}`;
    document.getElementById('props-list').innerHTML=visible.map(propCard).join('')||empty(props.length?'No matching projections':'Player projections unavailable',state.filters.decision==='BET'&&gatePending()?'Calibration is pending. Choose All projections to explore research observations.':props.length?'Try another player, game, stat or book.':'Awaiting the next current-slate prediction refresh.');
    document.getElementById('props-more').innerHTML=rows.length>state.limit?`<button type="button" class="button load-more" data-action="more-props">Show 25 more (${visible.length} of ${rows.length})</button>`:'';
  }
  function chart(rows) {
    const byDay=new Map();for(const r of rows) byDay.set(r.date,(byDay.get(r.date)||0)+Number(r.profit_units||0));
    const daily=[...byDay.entries()].sort((a,b)=>a[0].localeCompare(b[0]));
    if(!daily.length)return '<p class="small muted">The chart appears when priced BET results are available.</p>';
    let cumulative=0;const values=[0,...daily.map(([,profit])=>cumulative+=profit)];
    const low=Math.min(0,...values),high=Math.max(1,...values),x=i=>30+i/(values.length-1)*560,y=v=>115-(v-low)/(high-low)*90;
    const path=values.map((v,i)=>`${i?'L':'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
    return `<svg class="chart" viewBox="0 0 620 150" role="img" aria-label="Cumulative flat one-unit forward-test profit ${esc(signed(cumulative,2))} units"><line class="chart-zero" x1="30" x2="590" y1="${y(0)}" y2="${y(0)}"/><path class="chart-line" d="${path}"/><text class="chart-label" x="30" y="142">${esc(daily[0][0].slice(5))}</text><text class="chart-label" x="590" y="142" text-anchor="end">${esc(daily[daily.length-1][0].slice(5))}</text><text class="chart-label" x="590" y="16" text-anchor="end">${esc(signed(cumulative,2))}u</text></svg>`;
  }
  function modelStatus() {
    const evidence=D.readiness?.forward_evidence||{}, policy=D.readiness?.promotion_policy||{}, calibration=D.calibration?.markets?.prop_price||{};
    return `<details id="model-status" class="model-status"><summary>Model status &amp; validation</summary><p>Current model evidence is tracked separately from the historical forward-test record.</p>${progress('Current priced BETs',evidence.bet_rows,policy.min_forward_bets||200)}${progress('Current prop BETs',evidence.prop_bets,policy.min_prop_forward_bets||100)}${progress('Matched closing lines',evidence.clv_matched,policy.min_matched_closes||100)}<p>Calibration observations: ${fmt(calibration.graded||0,0)}. Validation uses earlier dates for fitting and later dates for testing.</p>${calibration.validation==='INSUFFICIENT_DATED_EVIDENCE'?`${progress('Graded dates for the current model',calibration.dated_evidence_dates,calibration.min_dated_evidence_dates||5)}<p class="small muted">The training/holdout split starts once the current model has ${fmt(calibration.min_dated_evidence_dates||5,0)} graded dates${numeric(calibration.dated_evidence_dates)?` (it has ${fmt(calibration.dated_evidence_dates,0)})`:''}. A retrain that changes the model starts this count over, so evidence from different models is never mixed.</p>`:`${progress('Calibration training observations',calibration.training_rows,D.calibration?.min_graded||200)}${progress('Calibration holdout observations',calibration.holdout_rows,50)}`}${calibrationResult(calibration)}${top10Calibration()}<p>Data: ${esc(D.readiness?.data_model_healthy?'Ready':'Awaiting healthy inputs')} · Grading: ${esc((D.reconciliation?.status||'Unknown').toLowerCase())}</p></details>`;
  }

  function renderDiagnostics() {
    const report=D.yesterday_diagnostics||{}, sums=report.summary||{}, trailing=D.trailing_diagnostics||{};
    if(report.status!=='COMPLETE'&&report.status!=='PARTIAL_RESULTS')
      return '<section class="panel"><h2>Yesterday · model vs market</h2><p class="small muted">Waiting for dated, final box scores and pregame forecasts.</p></section>';
    const statRows=['PTS','REB','AST','THREES','PRA','MINUTES'].map(key=>{
      const r=report.stats?.[key]||{};
      return `<tr><td>${esc(key)}</td><td>${esc(fmt(r.sample,0))}</td><td>${esc(fmt(r.mae,2))}</td><td>${r.priced_directions?`${esc(fmt(r.directions_correct,0))}/${esc(fmt(r.priced_directions,0))}`:'—'}</td></tr>`;
    }).join('');
    const gameRows=(report.games||[]).map(g=>`<tr><td>${esc(g.game)}</td><td>${esc(fmt(g.model_margin))} / ${esc(fmt(g.actual_margin))}</td><td>${esc(fmt(g.model_total))} / ${esc(fmt(g.actual_total))}</td></tr>`).join('');
    const beatsMarket=numeric(sums.margin_mae_model)&&numeric(sums.margin_mae_market)
      ?Number(sums.margin_mae_model)<Number(sums.margin_mae_market):false;
    return `<section class="panel"><h2>Yesterday · model vs market ${badge('Research only','research')}</h2><p class="subtitle">${esc(dayLabel(report.date))} · ${esc(fmt(sums.completed_games,0))} final games of ${esc(fmt(sums.scheduled_games,0))}. No research lean is counted as a bet.</p><div class="detail-metrics" style="margin-top:16px">${metric('Winner calls',fmt(sums.winner_correct,0)+'/'+fmt(sums.winner_sample,0))}${metric('Spread MAE · model',fmt(sums.margin_mae_model,2))}${metric('Spread MAE · book',fmt(sums.margin_mae_market,2))}${metric('Total MAE · model',fmt(sums.total_mae_model,2))}${metric('Total MAE · book',fmt(sums.total_mae_market,2))}</div><p class="snapshot-note">${beatsMarket?'Model beat the posted spread benchmark this day.':'Book spread benchmark matched or beat the model this day.'} Shadow spread (35% model + 65% book): ${esc(fmt(sums.margin_mae_shadow,2))} MAE. Shadow forecasts are not approved betting lines.</p>${trailing.completed_games?`<p class="snapshot-note">Trailing ${esc(fmt(trailing.lookback_days,0))}-day window · ${esc(fmt(trailing.completed_games,0))} completed games: spread MAE model ${esc(fmt(trailing.margin_mae_model,2))}, market ${esc(fmt(trailing.margin_mae_market,2))}, shadow ${esc(fmt(trailing.margin_mae_shadow,2))}. Total MAE model ${esc(fmt(trailing.total_mae_model,2))}, market ${esc(fmt(trailing.total_mae_market,2))}.</p>`:''}<details class="details-link"><summary>Game-by-game actuals and prop accuracy</summary><div class="details-content"><table class="quote-table"><thead><tr><th>Game</th><th>Margin model / final</th><th>Total model / final</th></tr></thead><tbody>${gameRows}</tbody></table><p class="review-heading">Player stat forecast error</p><table class="quote-table"><thead><tr><th>Market</th><th>Players</th><th>MAE</th><th>Direction</th></tr></thead><tbody>${statRows}</tbody></table></div></details></section>`;
  }
  function pickRecord(r) {
    if(!r||!r.bets) return null;
    return [esc(fmt(r.bets,0)),esc(`${r.model_wins}–${r.model_losses}`),esc(pct(r.model_win_rate)),`${esc(signed(r.follow_units,1))}u<br><span class="small muted" style="white-space:nowrap">${esc(signed(r.follow_roi*100,1))}%</span>`,`${esc(signed(r.fade_units,1))}u<br><span class="small muted" style="white-space:nowrap">${esc(signed(r.fade_roi*100,1))}%</span>`];
  }
  function phaseTable(P) {
    if(!P||!(P.EARLY?.games||P.ADJUSTED?.games)) return '<p class="small muted">Early (morning) and adjusted (after the injury report) game predictions are graded separately once both have been recorded.</p>';
    const r=x=>x&&x.rate!=null?`${x.wins}–${x.losses} (${pct(x.rate)})`:'—';
    const line=(label,p)=>p&&p.games?`<tr><td>${esc(label)}</td><td>${esc(fmt(p.games,0))}</td><td>${esc(r(p.winner))}</td><td>${esc(r(p.ats))}</td><td>${esc(r(p.ou))}</td><td>${esc(fmt(p.margin_mae,1))}</td><td>${esc(fmt(p.total_mae,1))}</td></tr>`:`<tr><td>${esc(label)}</td><td colspan="6" class="muted">Not graded yet</td></tr>`;
    const c=P.changes;
    return `<h3 class="review-heading">Early vs adjusted (after the injury report)</h3><div class="table-wrap"><table class="quote-table"><thead><tr><th>Phase</th><th>Games</th><th>Winner</th><th>ATS</th><th>O/U</th><th>Margin miss</th><th>Total miss</th></tr></thead><tbody>${line('Early',P.EARLY)}${line('Adjusted',P.ADJUSTED)}</tbody></table></div>${c?`<p class="small muted">Adjusted pass moved the spread in ${fmt(c.spread_moved,0)} of ${fmt(c.games_with_both,0)} games (avg ${fmt(c.mean_spread_move,1)} pts), the total in ${fmt(c.total_moved,0)} (avg ${fmt(c.mean_total_move,1)}), and flipped the winner ${fmt(c.winner_flipped,0)} times.</p>`:''}`;
  }
  function gamePredictionResults() {
    const G=D.game_predictions||{};
    if(!G.games) return '';
    const w=G.winner||{}, e=G.error||{};
    const row=(label,r)=>r&&r.games?`<tr><td>${esc(label)}</td><td>${esc(fmt(r.games,0))}</td><td>${esc(`${r.model_wins}–${r.model_losses}`)}</td><td>${esc(pct(r.model_win_rate))}</td><td>${esc(signed(r.follow_units,1))}u<br><span class="small muted" style="white-space:nowrap">${esc(signed(r.follow_roi*100,1))}%</span></td><td>${esc(signed(r.fade_units,1))}u<br><span class="small muted" style="white-space:nowrap">${esc(signed(r.fade_roi*100,1))}%</span></td></tr>`:`<tr><td>${esc(label)}</td><td colspan="5" class="muted">No graded games yet</td></tr>`;
    return `<section class="panel"><h2 class="inline-title">Game predictions</h2><p class="subtitle">${esc(fmt(G.games,0))} regular-season games, ${esc(G.first_date||'')} to ${esc(G.last_date||'')}. Every game the model projected, not only qualified bets.</p>
      <div class="detail-metrics">${metric('Winner · model',`${w.model_wins}–${w.model_losses} (${pct(w.model_rate)})`,true)}${metric('Winner · market favorite',w.games_with_market_line?`${w.market_favorite_wins}–${w.market_favorite_losses} (${pct(w.market_favorite_rate)})`:'—')}${metric('Margin miss (avg)',`${fmt(e.model_margin_mae,1)} pts`)}${metric('Total miss · model vs line',`${fmt(e.model_total_mae,1)} vs ${fmt(e.market_total_mae,1)}`)}</div>
      <div class="table-wrap"><table class="quote-table"><thead><tr><th>Market</th><th>Games</th><th>Model W–L</th><th>Model win %</th><th>Follow</th><th>Fade</th></tr></thead><tbody>${row('Spread (ATS)',G.spread)}${row('Total (O/U)',G.total)}</tbody></table></div>
      ${phaseTable(G.phases)}${teamTotalsSummary(G.phases?.team_totals)}${gameHistory(G.phases?.history)}
      <p class="small muted">Spread and total records use the model\u2019s side at the recorded sportsbook price (follow) and the other side\u2019s price (fade); break-even is about 52.4% at \u2212110. Qualified bets so far: spread ${esc(G.spread?.qualified_bets||'0-0')}, total ${esc(G.total?.qualified_bets||'0-0')}.</p></section>`;
  }
  function pickHistory(rows) {
    if(!rows||!rows.length) return '';
    const body=rows.slice(0,60).map(r=>`<tr><td><strong>${esc(r.player)}</strong><br><span class="small muted">${esc(dayLabel(r.date))} · ${esc(r.phase==='EARLY'?'Early':'Adjusted')}</span></td><td>${esc(statName(r.stat))} ${esc(String(r.side||'').toLowerCase())} ${esc(fmt(r.line))}<br><span class="small muted">${esc(shortBook(r.book_key))} ${esc(odds(r.odds))} · fade ${esc(odds(r.opp_odds))} · actual ${esc(fmt(r.actual))}</span></td><td>${badge(r.outcome==='WIN'?'Win':'Loss',r.outcome==='WIN'?'bet':'warning')}<br><span class="small muted" style="white-space:nowrap">${esc(signed(r.follow_units,2))}u · fade ${esc(signed(r.fade_units,2))}u</span></td></tr>`).join('');
    return `<details class="details-link"><summary>Graded picks (${fmt(rows.length,0)})</summary><div class="table-wrap"><table class="quote-table"><thead><tr><th>Player</th><th>Pick</th><th>Result</th></tr></thead><tbody>${body}</tbody></table></div></details>`;
  }
  function modelPickResults() {
    const R=D.data_bets||{};
    if(!R.retrospective_same_rule&&!R.phases) return '';
    const rows=[['Early picks',R.phases?.EARLY?.overall],['Adjusted picks',R.phases?.ADJUSTED?.overall],
      ['Data bets (ledger)',R.live?.overall],['Same rule, earlier dates',R.retrospective_same_rule?.overall]];
    const head='<thead><tr><th>Group</th><th>Picks</th><th>Model W–L</th><th>Model win %</th><th>Follow</th><th>Fade</th></tr></thead>';
    const body=rows.map(([label,r])=>{const v=pickRecord(r);return v?`<tr><td>${esc(label)}</td>${v.map(x=>`<td>${x}</td>`).join('')}</tr>`:`<tr><td>${esc(label)}</td><td colspan="5" class="muted">No graded picks yet</td></tr>`;}).join('');
    const best=[R.phases?.ADJUSTED,R.phases?.EARLY,R.live,R.retrospective_same_rule].find(x=>x?.overall?.bets>=20)||R.retrospective_same_rule||{};
    const statRows=Object.entries(best.by_stat||{}).map(([k,r])=>{const v=pickRecord(r);return v?`<tr><td>${esc(statName(k))}</td>${v.map(x=>`<td>${x}</td>`).join('')}</tr>`:'';}).join('');
    const ch=R.phase_changes||{};
    const changes=ch.dates_with_both?`<p class="small muted">After the injury report the adjusted pass kept ${fmt(ch.kept_same_side,0)} early picks, flipped ${fmt(ch.flipped_side,0)} and dropped ${fmt(ch.dropped_after_report,0)} (${fmt(ch.dates_with_both,0)} dates).</p>`:'';
    return `<section class="panel"><h2 class="inline-title">Model picks · follow vs fade</h2><p class="subtitle">The model\u2019s 10 strongest prop opinions a day, flat 1u, graded at the recorded price (follow) and at the opposite side\u2019s price at the same book and line (fade).</p><div class="table-wrap"><table class="quote-table">${head}<tbody>${body}</tbody></table></div>${statRows?`<h3 class="review-heading">By stat · ${esc(best===R.retrospective_same_rule?'same rule, earlier dates':'largest graded group')}</h3><div class="table-wrap"><table class="quote-table">${head.replace('Group','Stat')}<tbody>${statRows}</tbody></table></div>`:''}${changes}${pickHistory(R.graded_picks)}<p class="small muted">Fading pays only if the model\u2019s side wins less than about 47.6% at \u2212110 both ways. Earlier-dates rows apply today\u2019s rule to props recorded before it existed; they were not issued as picks at the time.</p></section>`;
  }
  function renderResults() {
    const perf=D.forward_performance||{}, clv=D.clv_report||{}, rows=D.results||[];
    const record=numeric(perf.hit_rate)?`${perf.wins||0}–${perf.losses||0}`:'—';
    const stats=[['Record',record],['Hit rate',pct(perf.hit_rate)],['Flat 1u profit',signed(perf.profit_units,2)+'u'],['ROI',pct(perf.roi)]];
    const days=[...new Set(rows.map(r=>r.date))].sort().reverse();
    view.innerHTML=heading('Results','Historical forward test · priced BET decisions only.',badge('Recorded prices','research'))+`<div class="results-grid">${stats.map(([label,value])=>`<div class="result-stat">${metric(label,value)}</div>`).join('')}</div>${gamePredictionResults()}${modelPickResults()}${renderDiagnostics()}<div class="results-layout"><section class="panel"><h2 class="inline-title">Flat 1u test performance</h2>${chart(rows)}<p class="snapshot-note">Each graded bet risks 1u at its recorded sportsbook price. Consensus-priced game entries are excluded.</p></section><section class="panel"><h2 class="inline-title">Closing-line evidence</h2><p class="subtitle">Did the entry beat the same sportsbook’s closing quote?</p><div class="detail-metrics" style="margin-top:16px">${metric('Matched',fmt(clv.matched_closes||0,0))}${metric('Beat close',pct(clv.beat_close_rate))}${metric('Line CLV',fmt(clv.avg_line_clv,2))}</div><p class="small muted">Pending observations: ${fmt(perf.pending_rows||0,0)}<br>Excluded unpriced BET entries: ${fmt(perf.excluded_unpriced_bets||0,0)}</p></section></div><section class="panel">${modelStatus()}</section><div class="section-heading"><h2>Graded bet history</h2><span class="small muted">${rows.length} results</span></div><section class="filters"><div class="filter-grid"><label for="result-date">Date<select id="result-date">${options([['','All graded dates'],[D.yesterday,'Yesterday · '+dayLabel(D.yesterday)],...days.filter(d=>d!==D.yesterday).map(d=>[d,dayLabel(d)])],state.resultDate)}</select></label><label for="result-book">Sportsbook<select id="result-book">${options([['','All books'],...['fanduel','draftkings','fanatics','novig'].map(b=>[b,bookName(b)])],state.resultBook)}</select></label><label for="result-outcome">Outcome<select id="result-outcome">${options([['','All outcomes'],['WIN','Win'],['LOSS','Loss'],['PUSH','Push']],state.resultOutcome)}</select></label></div></section><section class="panel" id="result-history"></section>`;
    renderResultRows();
  }
  function renderResultRows() {
    const rows=(D.results||[]).filter(r=>(!state.resultDate||r.date===state.resultDate)&&(!state.resultBook||r.sportsbook_key===state.resultBook)&&(!state.resultOutcome||r.outcome===state.resultOutcome));
    document.getElementById('result-history').innerHTML=rows.map(r=>`<article class="result-row"><div><strong>${esc(r.player?`${r.player} · ${r.stat} ${r.side} ${fmt(r.line)}`:`${r.game} · ${r.market} ${r.side} ${fmt(r.line)}`)}</strong><p class="subtitle">${esc(dayLabel(r.date))} · ${esc(bookName(r.sportsbook_key))} ${esc(odds(r.odds))} · Actual ${esc(fmt(r.actual))}</p></div><div><span class="badge ${r.outcome==='WIN'?'bet':''}">${esc(r.outcome)}</span><div class="small ${r.outcome.toLowerCase()}">${esc(signed(r.profit_units,2))}u</div></div></article>`).join('')||empty('No priced BET results for this filter','Research observations and excluded consensus entries do not count as graded bets.');
  }
  function renderConsistency() {
    if(window.Consistency)window.Consistency.open(view);else view.innerHTML=empty('Player consistency unavailable','The consistency module did not load.');
  }
  function renderAnalytics() {
    if(window.BasketballAnalytics)window.BasketballAnalytics.open(view);else view.innerHTML=empty('Analytics unavailable','The analytics module did not load.');
  }
  function renderTab(tab,focus=false) {
    state.tab=tab;
    for(const button of document.querySelectorAll('[data-tab]')){const selected=button.dataset.tab===tab;button.setAttribute('aria-selected',String(selected));button.tabIndex=selected?0:-1;}
    view.setAttribute('aria-labelledby','tab-'+tab);
    ({today:renderToday,games:renderGames,props:renderProps,results:renderResults,consistency:renderConsistency,analytics:renderAnalytics}[tab]||renderToday)();
    window.scrollTo({top:0,behavior:'instant'});
    if(focus)view.focus({preventScroll:true});
  }
  document.addEventListener('click',event=>{
    const control=event.target.closest('[data-tab],[data-action]');if(!control)return;
    if(control.dataset.tab){renderTab(control.dataset.tab);return;}
    switch(control.dataset.action){
      case 'view-props':renderTab('props',true);break;
      case 'view-games':state.game='';renderTab('games',true);break;
      case 'linemate-review':state.game='';renderTab('games',true);document.querySelector('.more-menu').open=false;const review=document.querySelector('.linemate-review');if(review){review.open=true;review.scrollIntoView({block:'start'});}break;
      case 'game-props':state.filters.game=games[Number(control.dataset.gameIndex)]?.display_name||'';state.filters.search='';state.limit=25;renderTab('props',true);break;
      case 'player-props':state.filters={search:control.dataset.player||'',game:'',stat:'',book:'',direction:'',decision:'',sort:'player'};state.limit=25;renderTab('props',true);break;
      case 'reset-filters':state.filters={search:'',game:'',stat:'',book:'',direction:'',decision:'',sort:'player'};state.limit=25;renderProps();document.getElementById('player-search').focus();break;
      case 'more-props':state.limit+=25;renderPropRows();break;
      case 'v2-lab':document.querySelector('.more-menu').open=false;if(window.V2Lab)window.V2Lab.open(view);break;
      case 'model-status':renderTab('results',true);document.querySelector('.more-menu').open=false;document.getElementById('model-status').open=true;document.getElementById('model-status').scrollIntoView({block:'center'});break;
    }
  });
  document.addEventListener('input',event=>{if(event.target.id==='player-search'){state.filters.search=event.target.value;state.limit=25;renderPropRows();}});
  document.addEventListener('change',event=>{
    const id=event.target.id;
    if(id.startsWith('filter-')){state.filters[id.slice(7)]=event.target.value;state.limit=25;if(id==='filter-stat'){if(!state.filters.stat&&state.filters.sort==='gap')state.filters.sort='player';renderProps();}else renderPropRows();}
    if(id==='game-select'){state.game=event.target.value;renderGames();}
    if(id==='result-date'){state.resultDate=event.target.value;renderResultRows();}
    if(id==='result-book'){state.resultBook=event.target.value;renderResultRows();}
    if(id==='result-outcome'){state.resultOutcome=event.target.value;renderResultRows();}
  });
  document.querySelector('.tabs').addEventListener('keydown',event=>{
    const keys=['ArrowLeft','ArrowRight','Home','End'];if(!keys.includes(event.key))return;
    const tabs=[...document.querySelectorAll('[data-tab]')], index=tabs.indexOf(document.activeElement);if(index<0)return;
    event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(index+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;
    renderTab(tabs[next].dataset.tab);tabs[next].focus();
  });
  freshness();renderTab(window.location.hash==='#analytics'?'analytics':'today');
}());
