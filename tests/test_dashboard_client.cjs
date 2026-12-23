'use strict';
const assert = require('node:assert/strict');
const {esc,numeric,fmt,odds,timeET,dayLabel,quoteFor,filterProps,groupedQuotes,gameHistory} = require('../dashboard/app.js');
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
console.log('Dashboard client assertions passed (including game results history)');
