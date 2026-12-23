'use strict';
const assert = require('node:assert/strict');
const {esc,numeric,fmt,odds,timeET,dayLabel,quoteFor,filterProps,groupedQuotes,gameHistory,gameTeamTotals,historyTeamTotals,teamTotalsSummary} = require('../dashboard/app.js');
assert.equal(timeET('2026-11-11T00:30:00Z'), '7:30 PM ET');
assert.equal(timeET('2026-07-01T00:30:00Z'), '8:30 PM ET');
assert.equal(dayLabel('2026-11-10'), 'Tue, Nov 10');
assert.equal(odds(104), '+104'); assert.equal(odds(-137), '-137');
assert.equal(fmt(null), '—'); assert.equal(numeric(0), true);
assert.equal(esc('<script>"&'), '&lt;script&gt;&quot;&amp;');
const offer=(side,line,price,book='draftkings')=>({side,line,odds:price,book_key:book});
const first={player:'Jalen Brunson',team:'NYK',opp:'MIL',game:'MIL @ NYK',stat:'THREES',direction:'OVER',line:2.5,gap:1,decision:'RESEARCH',offers:[offer('UNDER',2.5,-137),offer('OVER',2.5,104),offer('OVER',3.5,190),offer('OVER',2.5,-104,'fanduel')]};
const second={...first,player:'Another Player',stat:'PTS',gap:10,offers:[offer('UNDER',2.5,-110)]};
assert.equal(quoteFor(first).odds,104);
assert.equal(quoteFor(first,'fanduel').odds,-104);
assert.equal(quoteFor(second,'draftkings'),null);
const qualified={...first,decision:'BET',quote:offer('OVER',2.5,-110,'fanduel')};
assert.equal(quoteFor(qualified).odds,-110);
assert.equal(filterProps([first,second],{search:'brunson',stat:'THREES',book:'draftkings',direction:'OVER',game:'MIL @ NYK'}).length,1);
assert.equal(filterProps([first,second],{book:'draftkings'}).length,1);
assert.equal(filterProps([first,second],{decision:'BET'}).length,0);
const input=[first,{...first,player:'B Player',gap:2}];
assert.equal(filterProps(input,{stat:'THREES',sort:'gap'})[0].gap,2);
assert.equal(input[0],first);
assert.equal(filterProps([first,second],{sort:'gap'})[0].player,'Another Player');
const grouped=groupedQuotes(first.offers);
assert.equal(grouped.length,3);
assert.equal(grouped.find(q=>q.book_key==='draftkings'&&q.line===2.5).UNDER,-137);
assert.equal(grouped.find(q=>q.book_key==='draftkings'&&q.line===3.5).UNDER,undefined);
// Early and adjusted grades must use each phase's recorded market (not closing) line.
const detroit={date:'2026-12-22',phase:'EARLY',game:'Detroit Pistons @ Oklahoma City Thunder',
  pred_winner:'Oklahoma City Thunder',winner:'Detroit Pistons',pred_home_margin:1.6,home_margin:-10,
  market_home_line:-1.5,pred_total:222,market_total:218.62,total:244,
  winner_right:false,ats_right:false,ou_right:true};
const history=gameHistory([detroit]);
const pair=(label,value)=>`<dt>${label}</dt><dd>${value}</dd>`;
for(const [label,value] of [
  ['Model','Oklahoma City Thunder by 1.6'],['Final','Detroit Pistons by 10'],
  ['Recorded home line','-1.5'],['Model ATS side','Oklahoma City Thunder -1.5'],
  ['Model total','222'],['Recorded market total','218.62'],['Actual total','244'],
  ['Model direction','Over'],['Model error','22 pts'],['Market error','25.38 pts']
]) assert.ok(history.includes(pair(label,value)), label);
assert.match(history,/not verified closing lines/);
assert.match(history,/Tue, Dec 22 · Early/);
assert.equal((history.match(/Incorrect ✗/g)||[]).length,2);
assert.equal((history.match(/Correct ✓/g)||[]).length,1);
const adjusted=gameHistory([{...detroit,phase:'ADJUSTED',market_home_line:1.5,pred_home_margin:-4.2,
  pred_winner:'Detroit Pistons',pred_total:216,ats_right:true,ou_right:false}]);
assert.ok(adjusted.includes(pair('Recorded home line','+1.5')));
assert.ok(adjusted.includes(pair('Model ATS side','Detroit Pistons -1.5')));
assert.ok(adjusted.includes(pair('Model direction','Under')));
assert.match(adjusted,/Adjusted/);
const missing=gameHistory([{...detroit,market_home_line:null,market_total:null,pred_total:null,ats_right:null,ou_right:null}]);
for(const label of ['Recorded home line','Model ATS side','Model total','Recorded market total','Model direction','Model error','Market error']) {
  assert.ok(missing.includes(pair(label,'—')),label);
}
assert.equal((missing.match(/Not graded/g)||[]).length,2);
const even=gameHistory([{...detroit,pred_home_margin:0,market_home_line:0,pred_total:244,market_total:244,
  ats_right:null,ou_right:null}]);
assert.ok(even.includes(pair('Model ATS side','No lean')));
assert.ok(even.includes(pair('Model direction','No lean')));
assert.ok(even.includes(pair('Model error','0 pts')));
assert.equal(gameHistory([]),'');
const escaped=gameHistory([{...detroit,game:'<script> @ Home',pred_winner:'<script>'}]);
assert.ok(escaped.includes('&lt;script&gt;'));
assert.ok(!escaped.includes('<script>'));
const limited=gameHistory(Array(61).fill(detroit));
assert.equal((limited.match(/class="history-card"/g)||[]).length,60);
assert.match(limited,/Showing the latest 60 records/);
const daily={away:{abbr:'DET'},home:{abbr:'OKC'},team_totals:{model:{away:110.2,home:111.8},market_implied:{away:108.56,home:110.06}}};
const dailyMarkup=gameTeamTotals(daily);
assert.match(dailyMarkup,/<td>DET<\/td><td>110.2<\/td><td>108.56<\/td>/);
assert.match(dailyMarkup,/<td>OKC<\/td><td>111.8<\/td><td>110.06<\/td>/);
assert.match(dailyMarkup,/not direct team-total quotes/);
assert.match(gameTeamTotals({...daily,team_totals:{model:daily.team_totals.model}}),/<td>DET<\/td><td>110.2<\/td><td>—<\/td>/);
const bySide={away:{team:'Detroit Pistons',model:110.2,market_implied:108.56,actual:127,model_error:16.8,market_error:18.44},
              home:{team:'Oklahoma City Thunder',model:111.8,market_implied:110.06,actual:117,model_error:5.2,market_error:6.94}};
const teamHistory=gameHistory([{...detroit,team_totals:bySide}]);
assert.ok(teamHistory.includes(pair('Actual points','127')));
assert.ok(teamHistory.includes(pair('Model error','16.8 pts')));
assert.ok(teamHistory.includes(pair('Implied market error','18.44 pts')));
assert.equal(historyTeamTotals(null),'');
assert.match(teamTotalsSummary({}),/Awaiting the next/);
const metric={team_games:2,dates:1,model_mae:11,matched_team_games:1,matched_model_mae:5.2,market_implied_mae:6.94,
              directions_graded:1,directions_correct:1,direction_rate:1,by_venue:{away:{team_games:1,matched_team_games:0}}};
const summary=teamTotalsSummary({first_date:'2026-12-22',latest_date:'2026-12-22',phases:{EARLY:metric,ADJUSTED:metric}});
assert.ok(summary.includes(pair('Model MAE (all)','11')));
assert.ok(summary.includes(pair('Matched team scores','1')));
assert.ok(summary.includes(pair('Model MAE (matched)','5.2')));
assert.ok(summary.includes(pair('Implied market MAE','6.94')));
assert.match(summary,/not direct sportsbook team-total lines or closing quotes/);
assert.match(summary,/Home \/ away accuracy/);
assert.match(summary,/opponent scoring defense/);
console.log('Dashboard client assertions passed (game results and derived team totals)');
