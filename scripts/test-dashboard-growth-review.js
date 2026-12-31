const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { validate, filingEvidenceLines, cbEvidenceLines, supplementalEntries, noteContinuityLines, regularCloseDiagnosticLines, businessGrowthLines, businessFilingLines,
  firstEntryLines, filingNoteWorkLines, validateObservations, entryTimingLines, reviewEvidenceHealthLines, derivativeEvidenceLine,
  watchedEntries, watchSummary, cashEvidenceLines, earningsCapitalEvidenceLines, momentumEvidenceLine, scenarioEvidenceLines, ownMultipleHistoryLine, issuerSectorEvidenceLines, normalizedHistoryLines, fundamentalHistoryLines, shareholderGrowthLines, operatingCashDriverLines, assetEfficiencyLines, customerExposureLines, segmentProfitLines, researchInvestmentLines, acquisitionEvidenceLines, scopeRosterLines, profitBridgeLines } = require("./dashboard-growth-review.js");

const root = path.join(__dirname, "..");

test("filing reconciliation distinguishes reported attribution from a cross-period discrepancy",()=>{
  const {marginDurability,marginFollowup,salesHurdle}=require("./dashboard-growth-review.js");
  const book=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  for(const [code,receipt,reason,expected] of [
    ["227950","20261113001062","ownerMissing","81.89%"],
    ["039200","20261113001110","netCaptionUnmatched","118.01억원"],
    ["025560","20261113000612","attributionMismatch","196.42억원"],
    ["196170","20261116001577","netCaptionUnmatched","원문"]
  ]) {
    const row=book.records[`${code}:CFS:${receipt}`];
    const {recent,priorFiled,annual}=row.kindReview.value.periods;
    const c={code,scope:"CFS",recentReceipt:receipt,annualReceipt:row.kindReview.value.annualReceipt,
      priceTime:"2026-12-23T20:00:00+09:00",price:1500,marketCap:500000000000,
      annualOperatingMargin:100*annual.operatingWon/annual.salesWon,recentGrowth:100*(recent.salesWon/priorFiled.salesWon-1),
      recentOperatingMargin:100*recent.operatingWon/recent.salesWon};
    const {originalAttribution,attributionLines}=require("./dashboard-growth-review.js");
    const proof=originalAttribution(row,c);
    const active=marginDurability(row,c);
    assert.equal(proof.state,code==="227950"?"comparisonConflict":"matched");
    assert.equal(active.ownerRate,proof.q.ownerWon/proof.q.salesWon);
    assert.equal(active.executionEnabled,false);
    assert.equal(active.usedForValuation,false);
    assert.equal(originalAttribution(row,{...c,annualReceipt:"20260201000011"}),null);
    assert.equal(originalAttribution(row,{...c,recentReceipt:"20261117000011"}),null);
    assert.equal(originalAttribution(row,{...c,scope:"OFS"}),null);
    const changed=structuredClone(row);
    changed.originalAttribution.documents.recent.periods.quarter.ownerWon++;
    assert.equal(originalAttribution(changed,c),null);
    assert.ok(!marginFollowup(row,c).some(x=>x.startsWith("기존 공시 검토에서")));
    if(code==="227950"){
      assert.equal(proof.vs.ownerWon-proof.before.ownerWon,1);
      const display=attributionLines(row,c).join(" ");
      for(const amount of ["233,619,356원","233,534,768원","84,588원","2,854,534,768원","부분 해소"]) assert.ok(display.includes(amount));
      const wrong=structuredClone(row);
      wrong.originalAttribution.noteReconciliation.finance.cashAddbackWon--;
      assert.ok(!attributionLines(wrong,c).join(" ").includes("부분 해소"));
      assert.equal(salesHurdle(wrong,c).cases,undefined);
      assert.equal(proof.before.minorityWon,233619356);
      assert.ok(salesHurdle(row,c).reason);
    }else{
      assert.ok(salesHurdle(row,c).direct);
      assert.ok(!active.label.includes("잠정"));
    }
    if(code==="039200")assert.equal(proof.q.ownerWon,-17911544674);
    if(code==="025560")assert.equal(proof.q.ownerWon,4965774330);
    if(code==="196170") {
      assert.ok(proof.docs.prior.equity);
      assert.equal(proof.q.ownerWon,42971017763);
      assert.ok(attributionLines(row,c).some(x=>x.includes("자본변동표")));
    }
    // Replay the pre-original evidence too. A collection gap alone cannot clear a hold.
    const archived={...row,originalAttribution:null};
    const x=marginDurability(archived,c), lines=marginFollowup(archived,c);
    assert.equal(row.quarterAttributionGap.value.reason,reason);
    assert.ok(lines.some(l=>l.includes(expected)));
    assert.deepEqual(marginFollowup(row,{...c,recentReceipt:"20261117000001"}),[]);
    assert.equal(x.executionEnabled,false);
    if(code==="196170"){
      assert.equal(x.ownerRate,42971017763/119791545284);
      assert.equal(salesHurdle(archived,c).direct,false);
      assert.match(x.label,/잠정/);
      for(const change of [{scope:"OFS"},{receipt:"20261116000000"},{priorAsFiledOwnerWon:1},
                           {annual:{...row.reportedStatementSnapshot.value.annual,receipt:"20260323001111"}},
                           {singleQuarter:{...row.reportedStatementSnapshot.value.singleQuarter,salesWon:1}}]){
        const alt=structuredClone(archived);
        Object.assign(alt.reportedStatementSnapshot.value,change);
        assert.equal(marginDurability(alt,c).ownerRate,undefined);
      }
    } else if (code==="227950"){
      assert.match(x.lines.join(" "),/전년 보고서/);
      assert.equal(salesHurdle(archived,c).cases,undefined);
    } else {
      assert.equal(x.ownerRate,null);
      assert.match(x.label,/미확인/);
      if(code==="025560")assert.ok(lines.some(s=>s.includes("영업현금")));
    }
  }
});

test("archived filings explain margin-sensitive cases, without approving the scenario", () => {
  const {marginDurability,accountingRecord}=require("./dashboard-growth-review.js");
  const book=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  const snapshot=JSON.parse(fs.readFileSync(path.join(root,"data/market-growth-scan.json"),"utf8"));
  // Keep assertions receipt-bound even when the next weekly run replaces the screen.
  const observations = [
    ["053610","20261113000134",18.58,23.84,/공정가치.*233.54.*-12.89/],
    ["389260","20261113000833",3.78,20.61,/EPC.*100.26/],
    ["080220","20261113000183",19.43,16.43,/채권·재고.*1,902.98/],
    ["257720","20261113000882",2.07,28.75,/외환·환산.*-550.88/]
  ];
  for(const [code,receipt,actual,needed,detail] of observations) {
    const row=book.records[`${code}:CFS:${receipt}`];
    const {recent,priorFiled,annual}=row.kindReview.value.periods;
    const c={code,scope:"CFS",recentReceipt:receipt,annualReceipt:row.kindReview.value.annualReceipt,
      priceTime:"2026-12-23T20:00:00+09:00",price:1000,marketCap:500000000000,
      annualOperatingMargin:100*annual.operatingWon/annual.salesWon,recentGrowth:100*(recent.salesWon/priorFiled.salesWon-1),
      recentOperatingMargin:100*recent.operatingWon/recent.salesWon};
    const x=marginDurability(row,c);
    assert.equal(+(x.ownerRate*100).toFixed(2),actual);
    assert.equal(+(x.neededRate*100).toFixed(2),needed);
    assert.match(x.lines.join(" "),detail);
    assert.ok(x.ownerRate<x.target);
    assert.equal(x.usedForValuation,false);
    assert.equal(x.executionEnabled,false);
    assert.equal(marginDurability(row,{...c,scope:"OFS"}).ownerRate,undefined);
    const bad=structuredClone(row);
    bad.standaloneQuarter.value.amounts.ownerWon++;
    assert.equal(marginDurability(bad,c).ownerRate,undefined);
    const missing={...row,standaloneQuarter:null,originalQuarterProfit:null,originalAttribution:null};
    if (row.reportedStatementSnapshot?.value?.singleQuarter) {
      assert.match(marginDurability(missing,c).label,/잠정/);
      missing.reportedStatementSnapshot=null;
    }
    assert.equal(marginDurability(missing,c).ownerRate,null);
    if (row.quarterCheck) {
      const conflict=structuredClone(row);
      conflict.quarterCheck.value.cumulative.current.salesWon++;
      assert.equal(marginDurability(conflict,c).ownerRate,undefined);
    }
    if(code==="080220") assert.ok(x.cfo<0);
    if(code==="257720") assert.equal(x.opFell,true);
  }
  for(const c of snapshot.items) {
    const x=marginDurability(accountingRecord(book,c),c);
    assert.ok(x.lines.length && x.lines.every(s=>!/(NaN|Infinity|undefined)/.test(s)));
    assert.equal(x.executionEnabled,false);
  }
});

test("cash follow-up filters only verified cash blockers on the same published basis",()=>{
  const {cashFollowup, reviewWithCash}=require("./dashboard-growth-review.js");
  const daily=JSON.parse(fs.readFileSync(path.join(root,"data/daily-valuation-review.json"),"utf8"));
  const book=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  let closed=0,partial=0;
  for (const [code,company] of Object.entries(daily.companies)) {
    const key="autoCashReconciliationPending", f=company.accountingFacts;
    if(!f || !company.reasonCodes.includes(key)) continue;
    const note=cashFollowup(daily,book,code,company);
    if(!note)continue;
    const before=JSON.stringify(company), updated=reviewWithCash(daily,book,code,company);
    assert.equal(updated.status,"held");
    assert.equal(updated.reviewCeilingWon,undefined);
    assert.equal(JSON.stringify(company),before);
    if(!note.proof){
      assert.ok(note.remaining>0);
      assert.ok(updated.reasonCodes.includes(key));
    }
    const restored=note.proof?.verifiedNotes?.method==="zero" && note.remaining===0 &&
      note.verifiedComparisons?.includes("intangibleSpendWon") &&
      ["ownerWon","cfoWon","tangibleSpendWon"].every(k=>f.directPriorMatchedFields.includes(k));
    const expected=company.reasonCodes.filter(x=>x!==key && !(restored && x==="periodFinancialsUnreconciled"));
    assert.deepEqual(updated.reasonCodes.filter(x=>x!==key),expected);
    assert.equal(updated.reasonCodes.includes(key),note.remaining>0);
    assert.equal(cashFollowup({...daily,asOf:"2000-01-01"},book,code,company),null);
    let copy=structuredClone(company);
    copy.accountingFacts.receipts.annual="20250101000000";
    assert.equal(cashFollowup(daily,book,code,copy),null);
    if(note.remaining){ partial++; assert.ok(updated.nextChecks.includes(note.nextCheck)); }
    else {
      closed++;
      assert.ok(!Object.values(updated.holdDiagnostics).flat().some(x=>x.code===key));
      const hit=note.proof.rows[0];
      copy=structuredClone(company);
      copy.accountingFacts.periods[hit.period][hit.field]++;
      assert.equal(cashFollowup(daily,book,code,copy),null);
    }
  }
  if(daily.asOf==="2026-12-28" && daily.companies["483650"]?.accountingFacts?.receipts?.recent==="20261116000110"){
    assert.equal(closed,6);
    assert.equal(partial,0);
  }
});

test("growth persistence splits supplemental rows from daily holdings and never changes live decisions",()=>{
  const api=require("./dashboard-growth-review.js");
  const read=p=>JSON.parse(fs.readFileSync(path.join(root,"data",p+".json"),"utf8"));
  const feed=read("daily-valuation-review"),book=read("growth-accounting-evidence");
  const evidence=book.growthPersistence;
  if(!evidence||evidence.asOf!==feed.asOf||evidence.observedAt!==feed.observedAt||
    evidence.followupAt!==(feed.scanFollowup?.scanAt??null))return;
  const before=JSON.stringify(feed);
  const view=api.persistenceView(feed,book);
  const count=Object.keys(evidence.items).length-(evidence.summary.notComparable||0);
  assert.equal(JSON.stringify(feed),before);
  if(!count){assert.equal(view,null);return;}
  assert.equal(view.list.length,count);
  assert.equal(view.strong,evidence.summary.repeatCashConfirmed||0);
  assert.equal(view.reversal,evidence.summary.recentReversal||0);
  assert.equal(view.total,view.missing+count);
  assert.equal(view.usedForValuation,false);
  assert.equal(view.executionEnabled,false);
  assert.ok(view.list.every(t=>!t.executionEnabled&&!t.usedForValuation));
  assert.doesNotMatch(JSON.stringify(view),/NaN|undefined|Infinity|reviewCeilingWon/);
  const replay=patch=>api.persistenceView(feed,{...book,growthPersistence:{...evidence,...patch}});
  for(const value of [{executionEnabled:true},{usedForValuation:true},{observedAt:null},{asOf:"1999-01-01"},
                      {followupAt:"2001-01-01T09:00:00+09:00"},{items:{}}])
    assert.equal(replay(value),null);
  if(feed.asOf!=="2026-12-30"||feed.scanFollowup?.scanAt!=="2026-12-31T03:25:08+09:00")return;
  const derived=view.list.filter(x=>x.originals);
  assert.deepEqual([view.total,view.repeated,view.cash,view.strong,view.reversal,view.missing],
                   [28,13+derived.filter(x=>evidence.items[x.code].twoWindows).length,9+derived.filter(x=>evidence.items[x.code].originalCash).length,1,1,12-derived.length]);
  if (derived.length) {
    const {code}=derived[0], item=evidence.items[code];
    assert.equal(view.originals,derived.length);
    const funding=derived.filter(x=>evidence.items[x.code].originalCash);
    assert.equal(funding.length,6);
    assert.equal(view.cash,15);
    const build=structuredClone(evidence.items);
    const split=build["098120"];
    assert.equal(split.state,"cashDeficit");
    assert.match(derived.find(x=>x.code==="098120").cashDetail,/건설중/);
    assert.match(derived.find(x=>x.code==="493330").cashDetail,/보류/);
    split.originalCash.periods.recent.constructionWon++;
    assert.equal(replay({items:build}),null);
    const stale=structuredClone(evidence.items);
    stale["000660"].originalCash.usedForValuation=true;
    assert.equal(replay({items:stale}),null);
    const changed=structuredClone(book);
    const apiRow=evidence.items["219130"];
    const stamp="219130:"+apiRow.scope+":"+apiRow.recentReceipt;
    changed.records[stamp].interimOriginals.cashDocuments.prior.note.balancesThousand[0][0]++;
    assert.equal(api.persistenceView(feed,changed),null);
    assert.equal(item.originalMomentum.usedForValuation,false);
    const bad=structuredClone(book);
    const key=code+":"+item.scope+":"+item.recentReceipt;
    bad.records[key].interimOriginals.documents.recent.comparisonSingle.salesWon++;
    assert.equal(api.persistenceView(feed,bad),null);
    const corrupt=structuredClone(evidence.items);
    corrupt[code].originalMomentum.latestQuarter.current.operatingWon++;
    assert.equal(replay({items:corrupt}),null);
    const without=structuredClone(book);
    delete without.records[key].interimOriginals;
    assert.equal(api.persistenceView(feed,without),null);
  }
  assert.equal(view.list[0].code,"458870");
  assert.match(view.list[0].text,/226\.7%.*-128\.2%/);
  assert.equal(view.list[1].code,"170920");
  assert.equal(view.list[1].slowdown,true);
  const code=view.list[1].code;
  for(const bad of [{recentCashWon:1},{recentReceipt:"20260101000001"},{twoWindows:false},{state:"cashDeficit"}])
    assert.equal(replay({items:{...evidence.items,[code]:{...evidence.items[code],...bad}}}),null);
  const altered=structuredClone(feed);
  altered.companies[code].discovery.automaticReview.checks.events=false;
  assert.equal(api.persistenceView(altered,book),null);
  assert.equal(api.persistenceView({...feed,scanFollowup:null},book),null);
  assert.equal(api.persistenceView(feed,null),null);
});

test("missing DART attachments are receipt bound and never marked reconciled by a viewer link",()=>{
  const {missingFilingLinks}=require("./dashboard-growth-review.js");
  const receipt="20261229000208",source="https://dart.fss.or.kr/dsaf001/main.do?rcpNo="+receipt;
  const event={receipt,source,title:"[첨부정정]주요사항보고서"};
  const info={missingOriginalReceipts:[receipt],originalReceipts:[],automaticReview:{unresolvedEvents:[event]},
    originalDiagnostics:{[receipt]:{sourceAttempts:["ko","en"].map(endpoint=>({
      endpoint,issue:"originalDocumentApiRejected",dartStatus:"014"}))}}};
  const docs=missingFilingLinks(info);
  assert.equal(docs.length,1);
  assert.equal(docs[0].source,source);
  assert.match(docs[0].reason,/014/);
  assert.deepEqual(missingFilingLinks({...info,originalReceipts:[receipt]}),[]);
  for(const x of [[event,event],[{...event,source:source+"1"}],[{...event,source:"javascript:void(0)"}]]){
    assert.deepEqual(missingFilingLinks({...info,automaticReview:{unresolvedEvents:x}}),[]);
  }
  assert.doesNotMatch(missingFilingLinks({...info,originalDiagnostics:{}})[0].reason,/014/);
});

test("interim profit diagnostics bind to both receipts; they never release a price",()=>{
  const api=require("./dashboard-growth-review.js");
  const feed=JSON.parse(fs.readFileSync(path.join(root,"data/daily-valuation-review.json"),"utf8"));
  const book=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  let seen=0;
  for (const rec of Object.values(book.records)){
    const note=rec.profitNoteCheck, code=rec.code;
    if(!note || note.asOf!==feed.asOf)continue;
    const row=feed.companies[code];
    if(row?.accountingFacts?.receipts?.recent!==rec.recentReceipt)continue;
    const original=JSON.stringify(row);
    const lines=api.profitNoteLines(feed,book,code,row);
    assert.ok(lines.length>=2);
    assert.doesNotMatch(lines.join(" "),/undefined|NaN|Infinity/);
    assert.equal(row.status,"held");
    assert.equal(row.reviewCeilingWon,undefined);
    assert.equal(JSON.stringify(row),original);
    assert.deepEqual(api.profitNoteLines({...feed,asOf:"2000-01-01"},book,code,row),[]);
    const changed=structuredClone(row);
    changed.accountingFacts.receipts.prior="20250101000000";
    assert.deepEqual(api.profitNoteLines(feed,book,code,changed),[]);
    const read=(patch)=>api.profitNoteLines(feed,{...book,records:{[code+":"+note.scope+":"+rec.recentReceipt]:
        {...rec,profitNoteCheck:{...note,...patch}}}},code,row);
    assert.deepEqual(read({executionEnabled:true}),[]);
    assert.deepEqual(read({usedForValuation:true}),[]);
    assert.deepEqual(read({documents:{...note.documents,notes:{...note.documents.notes,versions:[]}}}),[]);
    if(note.awardLots){
      assert.match(lines.join(" "),new RegExp(note.awardLots.parentOptions.toLocaleString("ko-KR")));
      assert.deepEqual(read({awardLots:{...note.awardLots,parentOptions:-1}}),[]);
    }
    if(note.weights?.diluted?.afterTaxInterestWon)
      assert.deepEqual(read({weights:{...note.weights,diluted:{...note.weights.diluted,afterTaxInterestWon:1}}}),[]);
    if(note.weights?.diluted?.sameByNote)assert.deepEqual(read({weights:{...note.weights,
      diluted:{...note.weights.diluted,sameByNote:"assumed"}}}),[]);
    if(note.weights?.diluted?.convertibleShares)assert.deepEqual(read({weights:{...note.weights,
      diluted:{...note.weights.diluted,convertibleShares:0}}}),[]);
    if(note.revisedPrior){
      const doc=note.documents.prior;
      assert.deepEqual(read({documents:{...note.documents,prior:{...doc,versions:[...doc.versions].reverse()}}}),[]);
    }
    if(note.annualTie){
      const y=note.annualTie, eps=y.annualEPS;
      assert.match(lines.join(" "),/연간 희석 EPS 검산 일치/);
      for(const patch of [{carriedForward:true},{receipt:note.receipts.prior},{usedForValuation:true},
          {annualEPS:{...eps,effectShares:eps.effectShares+1}},{annualEPS:{...eps,dilutedWon:eps.dilutedWon+1}},
          {notes:{...y.notes,versions:[]}}]){
        assert.deepEqual(read({annualTie:{...y,...patch}}),[]);
      }
      if(y.priorAward)assert.deepEqual(read({annualTie:{...y,priorAward:null}}),[]);
    }
    if(note.interimTie){
      const t=note.interimTie;
      assert.deepEqual(read({interimTie:{...t,currentDilutedRecomputed:true}}),[]);
      assert.deepEqual(read({interimTie:{...t,half:{...t.half,end:"2001-06-30"}}}),[]);
      if(t.bridge){
        assert.match(lines.join(" "),/3개월 역산/);
        for(const patch of [{officialCorrectionConfirmed:true},{priorHalf:{...t.bridge.priorHalf,ownerWon:1}},
            {reportedLessImplied:{...t.bridge.reportedLessImplied,minorityWon:0}}])
          assert.deepEqual(read({interimTie:{...t,bridge:{...t.bridge,...patch}}}),[]);
      }
      if(t.awards){
        assert.match(lines.join(" "),/양도제한주식/);
        assert.deepEqual(read({interimTie:{...t,awards:{...t.awards,zeroDilutionAssumed:true}}}),[]);
      }
    }
    if(note.cumulativeEPS){
      const proof=note.cumulativeEPS;
      assert.match(lines.join(" "),new RegExp(proof.current.shares.toLocaleString("ko-KR")));
      assert.deepEqual(read({cumulativeEPS:{...proof,dilutedDenominatorVerified:true}}),[]);
      assert.deepEqual(read({cumulativeEPS:{...proof,current:{...proof.current,shares:1}}}),[]);
    }
    if(note.priorQuarterHold){
      assert.match(lines.join(" "),new RegExp(note.priorQuarterHold.differenceWon.toLocaleString("ko-KR")));
      assert.deepEqual(read({priorQuarterHold:{...note.priorQuarterHold,resolved:true}}),[]);
      assert.deepEqual(read({priorQuarterHold:null}),[]);
      assert.deepEqual(read({priorQuarterHold:{...note.priorQuarterHold,differenceWon:0}}),[]);
      assert.deepEqual(read({documents:{...note.documents,recentEquity:null}}),[]);
    }
    if(note.shareRoll){
      assert.match(lines.join(" "),new RegExp(note.shareRoll.closing.toLocaleString("ko-KR")));
      assert.deepEqual(read({shareRoll:{...note.shareRoll,closing:note.shareRoll.closing+1}}),[]);
    }
    if(note.statementOwnerOnly?.length){
      assert.deepEqual(read({statementOwnerOnly:[]}),[]);
      const mismatch=structuredClone(row);
      mismatch.accountingFacts.periods[note.statementOwnerOnly[0]].ownerWon=42;
      assert.deepEqual(api.profitNoteLines(feed,book,code,mismatch),[]);
    }
    if(note.revisedPrior)assert.match(lines.join(" "),/정정/);
    if(note.epsBasis==="statementOnly")assert.match(lines.join(" "),/검산하지/);
    if(note.epsTie){
      const y=note.epsTie, t=y.current, output=lines.join(" ");
      const reject=(patch)=>assert.deepEqual(read({epsTie:{...y,...patch}}),[]);
      reject({usedForValuation:true});
      reject({executionEnabled:true});
      reject({receipt:note.receipts.prior});
      reject({scope:"invalid"});
      reject({status:"released"});
      if(y.annual){
        assert.match(output,/사업보고서/);
        assert.doesNotMatch(output,/누적 희석 EPS 검산 일치/);
        reject({annual:{...y.annual,receipt:note.receipts.recent}});
        reject({annual:{...y.annual,calculation:{...y.annual.calculation,movement:0}}});
      }else{
        assert.match(output,y.status==="matched"?/누적 희석 EPS 검산 일치/:/산술 일치 · 해석 보류/);
        reject({current:{...t,profitWon:t.profitWon+1}});
        reject({current:{...t,dilutedShares:t.dilutedShares-1}});
        if(y.half){
          assert.match(output,/반기보고서 대조/);
          reject({half:{...y.half,end:note.periodEnd}});
          reject({half:{...y.half,notes:{...y.half.notes,sha256:""}}});
        }
        if(t.conflictingProfitWon){
          assert.match(output,/기본 EPS 주석 불일치/);
          reject({current:{...t,noteQuarterWon:t.quarterWon}});
        }
        if(y.status!=="matched")reject({status:"matched"});
      }
    }
    if(note.incomeEvents?.previousSaleWon)assert.match(lines.join(" "),/처분이익/);
    if(note.weights?.diluted?.derivativeAdjustmentWon && note.incomeEvents?.derivativeWon){
      assert.match(lines.join(" "),/중복 차감/);
      assert.deepEqual(read({incomeEvents:{}}),[]);
    }
    if(note.weights?.diluted?.sameByNote==="noEffect")assert.match(lines.join(" "),/희석 효과가 없/);
    if(note.weights?.diluted?.optionShares)assert.match(lines.join(" "),/선택권/);
    if(note.weights){
      const weight=note.weights.diluted;
      assert.deepEqual(read({weights:{...note.weights,diluted:{...weight,numeratorWon:0}}}),[]);
    }
    if(note.debt?.settled && note.debt?.bw){
      const body=lines.join(" ");
      assert.match(body,/전액 상환/);
      assert.match(body,/신주인수권부사채/);
      assert.match(body,/다시 빼지 않습니다/);
    }
    if(note.options && note.eps.basicWon===note.eps.dilutedWon)assert.match(lines.join(" "),/미행사/);
    if(note.scopeAddition)assert.match(lines.join(" "),/기존 사업/);
    seen++;
  }
  if(feed.asOf==="2026-12-28" && feed.companies["005690"]?.accountingFacts?.receipts?.recent==="20261112000058")
    assert.equal(seen,10);
  if(feed.asOf==="2026-12-29" && feed.companies["054950"]?.accountingFacts?.receipts?.recent==="20261116000448"
      && feed.companies["417840"]?.accountingFacts?.receipts?.recent==="20261113000008"){
    assert.equal(seen,9);
  }
});

test("report notes never clear a changed receipt, altered residual or acquisition breakdown",()=>{
  const api=require("./dashboard-growth-review.js");
  const feed=JSON.parse(fs.readFileSync(path.join(root,"data/daily-valuation-review.json"),"utf8"));
  const book=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  const methods=[];
  for(const [code,row] of Object.entries(feed.companies)){
    const note=api.cashFollowup(feed,book,code,row), compare=note?.proof?.verifiedNotes;
    if(!compare)continue;
    methods.push(compare.method);
    const before=structuredClone(row);
    const updated=api.reviewWithCash(feed,book,code,row);
    assert.equal(updated.status,"held");
    assert.ok(!updated.reasonCodes.includes("autoCashReconciliationPending"));
    assert.equal(updated.reviewCeilingWon,undefined);
    assert.deepEqual(row,before);
    const lines=api.comparisonBasis(compare).join(" ");
    assert.doesNotMatch(lines,/undefined|NaN|null/);
    assert.equal(api.verifiedCashNotes({...compare,scope:"invalid"},row.accountingFacts),null);
    const wrong=structuredClone(compare);
    wrong.documents["prior:notes"].versions.unshift("29990101000001");
    assert.equal(api.verifiedCashNotes(wrong,row.accountingFacts),null);
    const incorrect=structuredClone(compare);
    if(compare.method==="zero"){
      assert.match(lines,/0원/);
      incorrect.periods.annual.won=1;
    }else if(compare.method==="lease"){
      assert.match(lines,/리스/);
      incorrect.periods.prior.noteThousand++;
    }else if(compare.method==="components"){
      assert.match(lines,/유형자산.*무형자산/);
      incorrect.periods.annual.rightOfUseWon++;
    }
    assert.equal(api.verifiedCashNotes(incorrect,row.accountingFacts),null);
  }
  if(feed.asOf==="2026-12-28" && feed.companies["005690"]?.accountingFacts?.receipts?.recent==="20261112000058")
    assert.deepEqual(methods.sort(),["components","lease","zero"]);
});

test("screen supplements are receipt-bound, independent of daily review and fail closed",()=>{
  const {accountingRecord,recheckEvidence,recheckLines,reviewStage}=require("./dashboard-growth-review.js");
  const book=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  const scan=JSON.parse(fs.readFileSync(path.join(root,"data/market-growth-scan.json"),"utf8"));
  let n=0;
  for(const c of scan.items){
    const r=accountingRecord(book,c);
    if(!r?.screenRecheck)continue;
    const e=recheckEvidence(r,c);
    if(!e && r.screenRecheck.issue)continue;
    assert.ok(e);
    n++;
    assert.equal(recheckEvidence(r,{...c,scope:"unknown"}),null);
    const changed=structuredClone(r);
    changed.screenRecheck.documents.prior.receipt="20250101000000";
    assert.equal(recheckEvidence(changed,c),null);
    if(e.verified.includes("cfoWon")){
      const altered=structuredClone(r);
      altered.screenRecheck.documents.recent.comparison.cfoWon++;
      assert.equal(recheckEvidence(altered,c),null);
    }
    assert.match(reviewStage({companies:{}},c),/선별만/);
    assert.match(reviewStage({companies:{[c.code]:{status:"held",reasonCodes:["issuerReviewIncomplete"]}}},c),/가격 보류/);
    const detail=recheckLines(r,c).join(" ");
    assert.doesNotMatch(detail,/undefined|NaN|Infinity/);
    if(e.allocationSupport)assert.match(detail,/귀속 판단 보류/);
    if(e.taxSign==="paymentConfirmedApiUsesFlowSign")assert.match(detail,/법인세 납부/);
  }
  if(scan.updatedAt.startsWith("2026-12-24"))assert.ok(n>=19);
});

test("sales hurdle connects matching cumulative earnings to the screen price, not an entry approval", () => {
  const {salesHurdle,hurdleLines}=require("./dashboard-growth-review.js");
  const candidate={code:"123456",scope:"CFS",annualReceipt:"20260320000001",recentReceipt:"20261113000001",
    price:5000,marketCap:200000000000,priceTime:"2026-12-23T20:00:00+09:00",
    annualOperatingMargin:20,recentOperatingMargin:25,recentGrowth:50};
  const amount=(sales,op,profit)=>({salesWon:sales*1e8,operatingWon:op*1e8,ownerWon:profit*1e8});
  const annual=amount(1000,200,100),prior=amount(600,120,60),recent=amount(900,225,180);
  const row={code:candidate.code,scope:candidate.scope,recentReceipt:candidate.recentReceipt,periodEnd:"2026-09-30",
    usedForValuation:false,kindReview:{value:{usedForValuation:false,annualReceipt:candidate.annualReceipt,
      periods:{annual,priorFiled:prior,recent}}},
    summary:{usedForValuation:false,annualReceipt:candidate.annualReceipt,reported:{recent,priorDirect:prior},
      directCashComparison:true,matchedTrailingCashWon:-1e8,cash:{annual:{receipt:candidate.annualReceipt},recent:{receipt:candidate.recentReceipt}}}};
  const h=salesHurdle(row,candidate);
  assert.deepEqual(h.trailing,amount(1300,305,220));
  assert.equal(h.direct,true);
  assert.equal(h.cash,-1e8);
  assert.equal(h.usedForValuation,false);
  assert.equal(h.executionEnabled,false);
  assert.ok(!("reviewCeilingWon" in h));
  const policy=JSON.parse(fs.readFileSync(path.join(__dirname,"shadow/growth-paper-policy.json"),"utf8"));
  assert.equal(h.years,policy.valueYears);
  assert.equal(h.annualReturn*10000,policy.valueReturnBps);
  assert.equal(h.fee*10000,policy.assumedFeeBpsPerSide);
  assert.deepEqual(h.cases.map(v=>v.per),[12,15]);
  for (const v of h.cases) {
    assert.ok(v.rate<v.priorRate);
    for (const [rate,margin] of [[v.rate,h.margin],[v.priorRate,h.annualMargin]]) {
      const proceeds=h.trailing.salesWon*(1+rate)**3*margin*v.per*(1-h.fee);
      assert.ok(Math.abs(proceeds/(candidate.marketCap*(1+h.fee))-1.12**3)<1e-9);
    }
  }
  assert.ok(hurdleLines(h,candidate).every(l=>!/(NaN|undefined|Infinity|미확인)/.test(l)));
  const provisional=salesHurdle({...row,summary:{...row.summary,reported:{recent,priorDirect:{}},directCashComparison:false}},candidate);
  assert.equal(provisional.direct,false);
  assert.equal(provisional.cash,null);
  assert.match(hurdleLines(provisional,candidate)[0],/잠정/);
  for(const change of [{scope:"OFS"},{annualReceipt:"20260321000001"},{recentReceipt:"20261114000001"},
      {marketCap:null},{priceTime:"2026-11-13T20:00:00+09:00"},{recentGrowth:45},{annualOperatingMargin:12}])
    assert.ok(salesHurdle(row,{...candidate,...change}).reason);
  for(const bad of [null,{...row,periodEnd:"2026-06-30"},{...row,usedForValuation:true},
      {...row,summary:{...row.summary,reported:{recent,priorDirect:{...prior,ownerWon:5}}}},
      {...row,kindReview:{value:{...row.kindReview.value,periods:{annual:{...annual,ownerWon:null},priorFiled:prior,recent}}}}])
    assert.equal(salesHurdle(bad,candidate).cases,undefined);
});

const load = () => JSON.parse(fs.readFileSync(path.join(root, "data/daily-valuation-review.json"), "utf8"));

test("profit conversion uses same-scope net income and withholds conflicting cash tax", () => {
  const {earningsCashLines,normalizationLines,accountingStatus}=require("./dashboard-growth-review.js");
  const b=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  const dalba=b.records["483650:CFS:20261116000110"];
  assert.ok(normalizationLines(dalba).some(line=>line.includes("보류")));
  assert.ok(!normalizationLines(dalba).some(line=>line.includes("순환급")));
  const prot=b.records["053610:CFS:20261113000134"];
  const q=earningsCashLines(prot);
  assert.ok(q.some(l=>l.includes("연결 순이익 644.4억원") && l.includes("646.21억원")));
  assert.ok(q.some(l=>l.includes("20.19%") && l.includes("2.75%")));
  assert.ok(accountingStatus(prot,{}).checks[0].includes("영업현금 감소"));
  const hd=b.records["071970:CFS:20261116001343"];
  assert.ok(earningsCashLines(hd).some(l=>l.includes("증감 계산을 보류")));
  const pharma=b.records["214450:CFS:20261113001686"];
  assert.ok(earningsCashLines(pharma).some(l=>l.includes("-353.93억원")&&l.includes("58.06억원")&&l.includes("-295.87억원")));
  const semi=b.records["080220:CFS:20261113000183"];
  assert.ok(earningsCashLines(semi).some(l=>l.includes("-37.73%")&&l.includes("-40.48%")));
  const micro=b.records["098120:CFS:20261116002180"];
  assert.ok(earningsCashLines(micro).some(l=>l.includes("투자 후 현금 비율은 지출 확인 전까지 보류")));
  assert.deepEqual(earningsCashLines({summary:{earningsCashQuality:{...prot.summary.earningsCashQuality,usedForValuation:true}}}),[]);
});

test("receipt-bound accounting book keeps historical adjustments and partial cash distinct", () => {
  const {accountingRecord, accountingStatus, accountingInterpretationLines}=require("./dashboard-growth-review.js");
  const book=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  const p={code:"005690",scope:"OFS",recentReceipt:"20261112000058",annualReceipt:"20260318000243"};
  const r=accountingRecord(book,p);
  assert.ok(r);
  assert.match(accountingStatus(r,p).normalized,/302.46억원.*과거/);
  assert.match(accountingStatus(r,{...p,annualReceipt:"20261201000001"}).normalized,/미확정/);
  assert.equal(accountingRecord(book,{...p,scope:"CFS"}),null);
  assert.equal(accountingRecord(book,{...p,recentReceipt:"20261112000059"}),null);
  const f={code:"025560",scope:"CFS",recentReceipt:"20261113000612",annualReceipt:"20260319001166"};
  const cash=accountingRecord(book,f).summary.cash.recent;
  assert.match(accountingStatus({summary:{reported:{},cash:{recent:{upperBoundWon:cash.kindTangibleOnlyWon,upperBoundBasis:"kindTangibleOnly"}}}},f).cash,/-191.33억원 이하.*유형자산만/);
  const j={code:"080220",scope:"CFS",recentReceipt:"20261113000183",annualReceipt:"20260319000001"};
  assert.ok(accountingInterpretationLines(accountingRecord(book,j)).some(v=>v.includes("매출채권")&&v.includes("재고")));
  assert.match(accountingStatus(null,p).cash,/미확인/);
});

test("partial tax normalization never appears as consolidated adjusted earnings", () => {
  const {accountingRecord, accountingStatus, normalizationLines}=require("./dashboard-growth-review.js");
  const b=JSON.parse(fs.readFileSync(path.join(root,"data/growth-accounting-evidence.json"),"utf8"));
  const row={code:"053610",scope:"CFS",recentReceipt:"20261113000134",annualReceipt:"20260320000304"};
  const r=accountingRecord(b,row);
  assert.match(accountingStatus(r,row).normalized,/미확정/);
  assert.ok(normalizationLines(r).some(line=>line.includes("561.83억원")&&line.includes("연결 정상화 이익이 아닙니다")));
  const sk=accountingRecord(b,{code:"000660",scope:"CFS",recentReceipt:"20261116001715"});
  assert.ok(normalizationLines(sk).some(line=>line.includes("402,561.53억원")&&line.includes("1,847,775.6억원")));
  const sample=accountingRecord(b,{code:"252990",scope:"OFS",recentReceipt:"20261113000516"});
  assert.ok(normalizationLines(sample).some(line=>line.includes("순환급 11.89억원")));
});

test("profit bridge displays volatile finance and direct partial comparisons without price approval",()=>{
  const s=JSON.parse(fs.readFileSync(path.join(root,"research/growth-profit-bridge-originals-2026-12-24.json"),"utf8"));
  const sk=profitBridgeLines(s["20261116001715"]);
  assert.ok(sk.some(x=>/금융상품 평가.*402,561.53억원.*최근 3개월 -229,181.21억원/.test(x)));
  const silicon=profitBridgeLines(s["20261113000882"]);
  assert.ok(silicon.some(x=>/외환·환산.*-355.93억원/.test(x)));
  assert.ok(silicon.some(x=>/파생상품.*-60.88억원/.test(x)));
  assert.ok(silicon.some(x=>/전년 직접 원문 대조 일치/.test(x)));
  const p=profitBridgeLines(s["20261112000058"]);
  assert.ok(p.some(x=>/직접 원문 일부 항목 미표기/.test(x)));
  assert.ok(p.some(x=>/직접 비교 미표기: 법인세비용/.test(x)));
  assert.ok(profitBridgeLines(s["20261116001659"]).some(x=>/계속영업 순이익.*중단영업 순이익.*1,131.19억원/.test(x)));
  assert.deepEqual(profitBridgeLines({...s["20261116001715"],usedForValuation:true}),[]);
});

test("business acquisitions and roster summaries are not organic growth or price approval",()=>{
  const s=JSON.parse(fs.readFileSync(path.join(root,"research/growth-acquisition-originals-2026-12-24.json"),"utf8"));
  assert.ok(acquisitionEvidenceLines(s["20261113001605"]).some(x=>/순자산 -23.6억원.*영업권 149.36억원/.test(x)));
  assert.ok(acquisitionEvidenceLines(s["20261113001605"]).some(x=>/34.24억원.*151원.*이익·투자 회수 아님/.test(x)));
  assert.ok(acquisitionEvidenceLines(s["20261113001686"]).some(x=>/420.04억원.*50.99%/.test(x)));
  assert.ok(acquisitionEvidenceLines(s["20261116001659"]).some(x=>/1,336.57억원.*-58.53억원.*연결 기여액/.test(x)));
  assert.deepEqual(acquisitionEvidenceLines({...s["20261116001659"],usedForValuation:true}),[]);
  const p=JSON.parse(fs.readFileSync(path.join(root,"research/growth-scope-roster-originals-2026-12-24.json"),"utf8"))["20261113000882"];
  const lines=scopeRosterLines(p);
  assert.ok(lines.some(x=>/12 → 21개.*새 명칭 9개/.test(x)));
  assert.ok(lines.some(x=>/-8.66억원.*적자 7개.*내부거래/.test(x)));
  assert.ok(lines.some(x=>/일본.*매출 금액 미확인/.test(x)));
  assert.deepEqual(scopeRosterLines({...p,consolidatedContributionVerified:true}),[]);
});

test("reported research costs and development assets stay separate from normalized profit",()=>{
  const s=JSON.parse(fs.readFileSync(path.join(root,"research/growth-research-investment-originals-2026-12-24.json"),"utf8"));
  const sk=researchInvestmentLines(s["20261116001715"]);
  assert.ok(sk.some(x=>/3,998.27억원.*3.96%.*이익 차감 가정 아님/.test(x)));
  assert.ok(sk.some(x=>/117.22%.*현재 보고서 비교값/.test(x)));
  assert.ok(researchInvestmentLines(s["20261112000058"]).some(x=>/24.87%.*전년 직접 원문/.test(x)));
  assert.ok(researchInvestmentLines(s["20261112000058"]).some(x=>/대시\(0으로 단정하지 않음\)/.test(x)));
  assert.ok(researchInvestmentLines(s["20261113001605"]).some(x=>/손상 -2.1121억원/.test(x)));
  assert.ok(researchInvestmentLines(s["20261113001686"]).some(x=>/잔여 상각 기간 28개월/.test(x)));
  assert.ok(researchInvestmentLines(s["20261116001343"]).some(x=>/기초 1,000원 → 기말 1,000원/.test(x)));
  assert.deepEqual(researchInvestmentLines({...s["20261116001715"],usedForValuation:true}),[]);
  assert.match(researchInvestmentLines(null,"newerPeriodicReportPending")[0],/판단 보류/);
});

test("segment profit distinguishes underlying losses and reported technology revenue from forecasts",()=>{
  const s=JSON.parse(fs.readFileSync(path.join(root,"research/growth-segment-profit-originals-2026-12-23.json"),"utf8"));
  assert.ok(segmentProfitLines(s["20261112000058"]).some(x=>/이익 직접 대조 미완료/.test(x)));
  assert.ok(segmentProfitLines(s["20261112000058"]).some(x=>/바이오메디컬.*-38.32억원/.test(x)));
  const h=segmentProfitLines(s["20261113001605"]);
  assert.ok(h.some(x=>/회사 전체 이익 성장에도 일부 부문 이익 감소/.test(x)));
  assert.ok(h.some(x=>/84.27%.*해당 항목 제외 매출 변화 1.75%.*정상화 매출 아님/.test(x)));
  assert.ok(segmentProfitLines(s["20261116001659"]).some(x=>/단일 보고 부문/.test(x)));
  assert.deepEqual(segmentProfitLines({...s["20261113001605"],usedForValuation:true}),[]);
  assert.match(segmentProfitLines(null,"originalEvidencePending")[0],/원문 근거 대기/);
});

test("material customer exposure separates observed dependence from stress and anonymous identity",()=>{
  const s=JSON.parse(fs.readFileSync(path.join(root,"research/growth-customer-originals-2026-12-23.json"),"utf8"));
  const lines=customerExposureLines(s["20261116001322"]);
  assert.ok(lines.some(x=>/82.70%.*31.98%/.test(x)));
  assert.ok(lines.some(x=>/불일치.*증감 판단 보류/.test(x)));
  assert.ok(customerExposureLines(s["20261113001605"]).some(x=>/5.97% 감소.*14.81% 증가.*전망 아님/.test(x)));
  assert.ok(customerExposureLines(s["20261113000516"]).some(x=>/공개 금액 집합 대조 일치.*익명 고객 동일성 미검증/.test(x)));
  assert.ok(customerExposureLines(s["20261113000882"]).some(x=>/공시상 10% 이상 고객 없음/.test(x)));
  assert.deepEqual(customerExposureLines({...s["20261116001322"],customerIdentityVerified:true}),[]);
  assert.match(customerExposureLines(null,"originalEvidencePending")[0],/원문 대조 대기/);
});

test("asset efficiency reconciles actual asset use without promoting ROIC or valuation",()=>{
  const originals=JSON.parse(fs.readFileSync(path.join(root,"research/growth-asset-efficiency-originals-2026-12-23.json"),"utf8"));
  const lines=assetEfficiencyLines(originals["20261112000058"]);
  assert.ok(lines.some(x=>/53.92%.*41.79%/.test(x)));
  assert.ok(lines.some(x=>/회전율 저하/.test(x)));
  assert.ok(lines.some(x=>/투하자본수익률.*미검증/.test(x)));
  assert.ok(assetEfficiencyLines(originals["20261116001343"]).some(x=>/자본 내부 재분류 영향/.test(x)));
  assert.ok(assetEfficiencyLines(originals["20261116001715"]).some(x=>/동기 자산 효율 비교 근거 미확보/.test(x)));
  assert.deepEqual(assetEfficiencyLines({...originals["20261112000058"],usedForValuation:true}),[]);
  assert.match(assetEfficiencyLines(null,"originalEvidencePending")[0],/원문 대조 대기/);
});

test("operating cash bridge distinguishes reported cash, unknown subtotal and customer advances",()=>{
  const originals=JSON.parse(fs.readFileSync(path.join(root,"research/growth-cash-drivers-originals-2026-12-23.json"),"utf8"));
  const p=originals["20261112000058"];
  assert.ok(operatingCashDriverLines(p).some(x=>/현금 부담이 확대/.test(x)));
  assert.ok(operatingCashDriverLines(p).some(x=>/정상화 현금 아님/.test(x)));
  assert.ok(operatingCashDriverLines(originals["20261116001343"]).some(x=>/선수금의 양/.test(x)));
  assert.ok(operatingCashDriverLines(originals["20261116001715"]).some(x=>/합계 미확인/.test(x)));
  assert.deepEqual(operatingCashDriverLines({...p,usedForValuation:true}),[]);
});

test("original reported EPS distinguishes quarter declines and missing direct originals",()=>{
  const originals=JSON.parse(fs.readFileSync(path.join(root,"research/growth-shareholder-originals-2026-12-23.json"),"utf8"));
  const p=originals["20261112000058"];
  const lines=shareholderGrowthLines({...p,currentOriginalRechecked:false});
  assert.match(lines[0],/정상화 EPS 아님/);
  assert.match(lines[1],/410→506원.*23.41%.*146→138원.*-5.48%/);
  assert.match(shareholderGrowthLines(originals["20261116001715"])[2],/전년 직접 원문 미확보/);
  assert.deepEqual(shareholderGrowthLines({...p,normalizedEpsVerified:true}),[]);
});

test("fundamental history shows signed cash and insufficient longitudinal evidence without activating a price", () => {
  const h={basis:"reviewedSignedFundamentalPeriods",usedForValuation:false,normalizedFutureEarningsVerified:false,projectPaybackVerified:false,
    reviewSession:"2026-12-10",firstObservedOn:"2026-12-22",periodEnd:"2026-09-30",currentBasisObserved:false,distinctAnnualPeriods:1,
    directlyLinkedSamePeriodCount:2,threeYearPathObserved:false,
    samePeriodPoints:[{periodEnd:"2025-09-30",receipt:"20251113000199",adjustedOwnerWon:24540690686,stressedCashWon:17122840453},
      {periodEnd:"2026-09-30",receipt:"20261112000058",adjustedOwnerWon:30246295888,stressedCashWon:8806109850}]};
  const lines=fundamentalHistoryLines(h,null);
  assert.match(lines[0],/과거 확인 기록/);
  assert.match(lines[3],/23.25%.*-48.57%/);
  assert.match(lines[4],/장기 정상화 이익 지속성 판단 보류/);
  assert.deepEqual(fundamentalHistoryLines({...h,normalizedFutureEarningsVerified:true},null),[]);
  const negative={basis:"matchedReportedAnnualCash",usedForValuation:false,projectPaybackVerified:false,reviewSession:"2026-12-21",
    points:[{year:2025,cfoWon:100,tangibleSpendWon:200,intangibleSpendWon:0,leaseSpendWon:0,reportedPostInvestmentWon:-100}],
    recovery:{projectPaybackVerified:false,scopeContinuityBeyondReportsVerified:false,periods:1,netCashWon:-100,negativeCashYears:1,
      episodes:[{startYear:2025,deficitWon:100,subsequentSurplusWon:0,outstandingWon:100,coveredOnYear:null}]}};
  assert.ok(fundamentalHistoryLines(null,negative).some(x=>/직접 투자 회수 미검증/.test(x)));
});

test("business evidence never equates estimated backlog or physical capacity to forecast sales", () => {
  const d = { state: "observed", receipt: "20261113000537", usedForValuation: false, forecastRevenueVerified: false,
    orders: { state: "estimatedDemandBacklog", estimateThroughYear: 2029, firmCommitmentVerified: false, recognizedFutureRevenueVerified: false,
      tables: [{ reportedOrderTotalWon: 3279643000000, reportedDeliveredWon: 2380681000000, reportedBacklogWon: 898962000000, recognizedFutureRevenueVerified: false }] },
    capacity: [{ capacity: 34513, actual: 29305, reportedUtilizationPct: 85, physicalHeadroomPct: 17.77, salesCapacityVerified: false }] };
  const a = { state: "forwardRevenueEvidenceInsufficient", usedForValuation: false, forecastVerified: false, annualSalesCoverageVerified: false,
    requiredGrowthScenarios: [{ multiple: 12, requiredAnnualSalesGrowthBps: 5580, observedYtdSalesGrowthBps: 4179, requiredTerminalSalesIncreaseWon: 409625788768 }], nextEvidence: ["납품 일정 확인"] };
  const lines = businessFilingLines({ businessFilingEvidence: d, growthFeasibility: a });
  assert.match(lines[0], /추정.*확정 매출 아님.*2029/);
  assert.match(lines[1], /8,989.62억원/);
  assert.match(lines[2], /85%.*17.77%.*매출 여력과 별도/);
  assert.match(lines[3], /달성 가능성.*미확인/);
  assert.match(lines[4], /55.8%.*41.8%.*과거 실적은 전망 아님/);
  assert.deepEqual(businessFilingLines({ businessFilingEvidence: { ...d, forecastRevenueVerified: true }, growthFeasibility: {...a, forecastVerified: true} }), []);
});

test("growth drivers reconcile operating and owner changes and requirements remain conditional", () => {
  const d = { schema: 1, basis: "reportedYtdOperatingBridge", usedForValuation: false, organicGrowthVerified: false,
    scope: "CFS", recentReceipt: "20261112000058", priorReceipt: "20251113000199",
    operating: { operatingChangeWon: 13553861435, salesEffectWon: 10316618276, marginEffectWon: 3237243159, classification: "salesLed" },
    ownerBridge: { ownerChangeWon: 5755832202, ownerLessOperatingChangeWon: -7798029233, normalizedOwnerGrowthVerified: false } };
  const req = { schema: 1, basis: "reviewedBaseToTrailingSalesConditional", forecastVerified: false, terminalMultipleVerified: false,
    usedForValuation: false, changesValuation: false, closeWon: 9220, reviewedBaseWon: 17314125458, trailingSalesWon: 147260239679,
    baseToSalesBps: 1175, years: 3, rows: [{ multiple: 12, requiredTerminalBaseWon: 65475885299,
      requiredTerminalSalesAtSameConversionWon: 556886028447, requiredAnnualSalesGrowthBps: 5580, requiredConversionAtFlatSalesBps: 4447 }] };
  const lines = businessGrowthLines({ reportedGrowthDrivers: d, businessPriceRequirement: req });
  assert.match(lines[0], /매출 증가 효과 우세.*유기적 성장 미확인/);
  assert.match(lines[1], /지배주주 순이익 증감.*잔차.*미분리/);
  assert.match(lines[3], /종료 12배 가정.*매출 불변 시/);
  assert.deepEqual(businessGrowthLines({ reportedGrowthDrivers: { ...d, organicGrowthVerified: true },
    businessPriceRequirement: { ...req, forecastVerified: true } }), []);
});

test("joint earnings and cash requirements do not turn sales growth into a forecast", () => {
  const receipt = "20261112000058", periodEnd = "2026-09-30";
  const req = {schema: 1, basis: "reviewedBaseToTrailingSalesConditional", forecastVerified: false, terminalMultipleVerified: false,
    usedForValuation: false, changesValuation: false, closeWon: 9220, recentReceipt: receipt, periodEnd, years: 3,
    reviewedBaseWon: 17314125458, trailingSalesWon: 147260239679, baseToSalesBps: 1175,
    rows: [{multiple: 12, requiredTerminalBaseWon: 65475885299, requiredTerminalSalesAtSameConversionWon: 556886028447,
      requiredAnnualSalesGrowthBps: 5580, requiredConversionAtFlatSalesBps: 4447}]};
  const j = {schema: 1, basis: "reviewedOwnerAndStressedCashJointRequirement", usedForValuation: false,
    forecastVerified: false, changesValuation: false, sameSalesGrowthVerifiedInFuture: false,
    recentReceipt: receipt, periodEnd, years: 3, trailingSalesWon: req.trailingSalesWon,
    reviewedComponents: {annualAdjustedOwnerWon: 33420625397, trailingAdjustedOwnerWon: 39126230599,
      annualStressedCashWon: 25630856061, trailingStressedCashWon: req.reviewedBaseWon},
    limitingComponents: ["trailingStressedCashWon"], trailingOwnerToSalesBps: 2656, trailingCashToSalesBps: 1175,
    observedYtdSalesGrowthBps: 4179, conditionalTerminalSalesWon: 419789569618,
    rows: [{multiple: 12, requiredTerminalBaseWon: 65475885299, requiredAnnualOwnerGrowthBps: 1873,
      requiredAnnualCashGrowthBps: 5580, requiredOwnerAndCashToSalesAtObservedGrowthBps: 1560,
      requiredSalesToCoverBothAtUnchangedTrailingConversionsWon: 556886028447,
      ownerShortfallAtObservedSalesAndConversionWon: 0, cashShortfallAtObservedSalesAndConversionWon: 16119118733}]};
  const lines = businessGrowthLines({businessPriceRequirement: {...req, jointEarningsCashRequirement: j}});
  assert.match(lines[2], /제한 요인 · 최근 12개월 스트레스 현금/);
  assert.match(lines[3], /41.79%.*실제 전망치 아님/);
  assert.match(lines[4], /18.73%.*55.80%.*현금.*161.19억원/);
  assert.equal(businessGrowthLines({businessPriceRequirement: {...req, jointEarningsCashRequirement: {...j, forecastVerified: true}}}).length, 2);
  assert.equal(businessGrowthLines({businessPriceRequirement: {...req, jointEarningsCashRequirement: {...j, recentReceipt: "20261113000000"}}}).length, 2);
});

test("regular close diagnostics show disputed source values without inventing a price", () => {
  const initial = { status: "regularDailyPricesDisagree", daumOHLC: [14550, 14690, 14340, 14690],
    yahooOHLC: [14550, 14690, 14340, 14550] };
  const d = { initial, final: initial, retried: true, verified: false, usedForValuation: false };
  const lines = regularCloseDiagnosticLines({ regularCloseDiagnostic: d });
  assert.match(lines[0], /불일치.*재대조 실패/);
  assert.match(lines[1], /14,690.*Yahoo.*14,550/);
  assert.match(regularCloseDiagnosticLines({ regularCloseDiagnostic: { ...d, final: { status: "closeObserved" }, verified: true } })[0], /재대조 일치/);
  assert.deepEqual(regularCloseDiagnosticLines({ regularCloseDiagnostic: { ...d, usedForValuation: true } }), []);
  const feed = { asOf: "2026-12-21", entryTimingHealth: { asOf: "2026-12-21", status: "incomplete",
    counts: { calendarFetchFailed: 1, calendarRecoveredFromQuote: 1 } } };
  assert.match(entryTimingLines(feed)[0], /달력 수집 실패 1건.*정규장 일봉으로 거래일 확인 1건/);
});

test("review evidence health separates first run, waiting, and missing required records", () => {
  const f = {asOf: "2026-12-21", executionEnabled: false};
  assert.match(reviewEvidenceHealthLines(f)[0], /미게시/);
  const h = {schema: 1, asOf: f.asOf, scope: "daily", executionEnabled: false, usedForValuation: false, status: "awaitingEvidence",
    tracked: 1, monitored: 1, fullReviewRequested: 1, fullApproved: 0,
    recordOutcomes: {normalizedHistory: {}, valueRevision: {}}, storedCompanies: {normalizedHistory: 0, valueRevision: 0},
    peerSnapshot: {state: "awaitingFirstUniverseScan", attachedCompanies: 0}, archiveGaps: []};
  assert.ok(reviewEvidenceHealthLines({...f, reviewEvidenceHealth: h}).some(t => /이번 기록할 승인 근거 없음/.test(t)));
  const broken = {...h, status: "incomplete", fullApproved: 1,
    recordOutcomes: {normalizedHistory: {inputUnverified: 1}, valueRevision: {missingOutcome: 1}},
    archiveGaps: [{code: "005690",topic: "valueRevision",state: "missingOutcome"}]};
  const lines = reviewEvidenceHealthLines({...f,reviewEvidenceHealth:broken});
  assert.match(lines[0], /기록 확인 필요/);
  assert.ok(lines.some(t => /005690.*기록 결과 누락/.test(t)));
  assert.match(reviewEvidenceHealthLines({...f,reviewEvidenceHealth: {...broken, fullApproved: 0}})[0], /검증 불가/);
});

test("normalized evidence distinguishes a modeled per-share amount from published EPS and holds missing comparisons", () => {
  const r = {basis: "reviewedAdjustedOwnerEarningsAndStressedCash", usedForValuation: false, accountingDilutedEps: false,
    periodEnd: "2026-09-30", firstReviewedOn: "2026-12-18", mode: "ttm", adjustedOwnerWon: 39126230599,
    stressedCashWon: 17314125458, valuationBaseWon: 17314125458, dilutedShares: 60354014, reviewedBasisCount: 1,
    distinctPeriods: 1, adjustedOwnerPerModeledShareHundredthsWon: 64828, comparisonStatus: "priorComparablePeriodMissing"};
  const lines = normalizedHistoryLines(r);
  assert.match(lines[1], /회계상 희석 EPS 아님/);
  assert.match(lines[2], /성장률 보류/);
  assert.deepEqual(normalizedHistoryLines({...r, accountingDilutedEps: true}), []);
});

test("issuer durability does not infer missing years or approve industry multiples", () => {
  const r = {asOf: "2026-12-17", usedForValuation: false, futureGrowthForecastVerified: false, terminalMultipleVerified: false,
    issuerReportedHistory: {observedYears: [2019,2020,2022,2024], oneYearComparisons: 1, bothGrewComparisons: 1,
      longestConsecutiveBothGrowth: 1, operatingDeclines: 0, nonPositiveOperatingYears: 0, missingCalendarYears: 2},
    annualOriginalHistory: {firstYear: 2020, lastYear: 2025, oneYearComparisons: 5, bothGrewComparisons: 2, nonPositiveOperatingYears: 1, negativeAfterTangibleYears: 2},
    screenedIndustryPeers: {quoteDate: "2026-12-16", industry: "Example", peerCount: 0, positiveNetCount: 0, observedPerProxy: {n: 0}},
  };
  const lines = issuerSectorEvidenceLines(r);
  assert.match(lines[0], /공백 2년.*동반 증가 1\/1회/);
  assert.ok(lines.some(t => /비양수 영업이익 1년.*현금 음수 2년/.test(t)));
  assert.ok(lines.some(t => /타사 0건.*비교 배수 미확보/.test(t)));
  assert.ok(lines.some(t => /적정 종료 배수는 아직 미검증/.test(t)));
  assert.deepEqual(issuerSectorEvidenceLines({...r, terminalMultipleVerified: true}), []);
  assert.ok(!issuerSectorEvidenceLines({...r, issuerReportedHistory: {...r.issuerReportedHistory, oneYearComparisons: 3}}).some(t => /공백 2년/.test(t)));
  const peers = {basis: "eligibleUniverseAnnualTotalNetMultipleProxy", usedForValuation: false, terminalMultipleVerified: false,
    quoteDate: "2026-12-17", annualPeriod: "2025-12-31", eligible: 100, matched: 90, peerCount: 10,
    positiveNetCount: 8, nonPositiveNetCount: 2, observedPerProxy: {n: 8,min: 7,median: 10,max: 20}};
  assert.ok(issuerSectorEvidenceLines({...r, universeIndustryPeers: peers}).some(t => /선별 전 조회 대상 100개.*비양수 순이익 2개.*배수 대용 7~20배.*적정 배수 아님/.test(t)));
});

test("conditional value shows terminal and present values separately and flags unsupported required growth", () => {
  const s = (growthBps, exitMultiple, terminal, present) => ({growthBps, exitMultiple, terminalBaseEarningsWon: 200000000,
    terminalGrossPerShareMinWon: terminal, terminalGrossPerShareMaxWon: terminal, presentReviewValueMinWon: present, presentReviewValueMaxWon: present});
  const r = (multiple, annualGrowthBps) => ({multiple, annualGrowthBps, terminalBaseEarningsWon: 600000000, terminalEpsWon: 1000,
    years: 3, returnBps: 1200, growthVsReviewedRange: "aboveReviewedGrowth", aboveModelGrowthLimit: true});
  const report = {schema: 1, basis: "reviewedConditionalValueOnly", executionEnabled: false, changesValuation: false,
    futureGrowthForecastVerified: false, terminalGrossBeforeImmediateCashStress: true, cashStressInPresentValue: true,
    closeWon: 9430, valuationBaseWon: 17314125458, reviewCeilingWon: 2400, reviewedUpperPresentValueWon: 3527,
    years: 3, returnBps: 1200, modelGrowthLimitBps: 3000, reviewedGrowthRangeBps: [0, 500], pricePosition: "aboveReviewedUpperPresentValue",
    scenarios: [s(0,12,3442,2438), s(0,15,4303,3047), s(500,12,3985,2822), s(500,15,4981,3527)], requiredGrowthAtClose: [r(12,5698),r(15,4572)]};
  const lines = scenarioEvidenceLines(report);
  assert.match(lines[1], /3년 뒤 조건부 주당 3,442원.*현재 평가 2,438원/);
  assert.match(lines[5], /연 56.98% 성장 필요.*검토 가정 초과.*한도\(30%\) 초과/);
  assert.match(lines[6], /연 45.72% 성장 필요/);
  assert.equal(scenarioEvidenceLines({...report, futureGrowthForecastVerified: true}).length, 0);
  assert.equal(scenarioEvidenceLines({...report, reviewedUpperPresentValueWon: 3528}).length, 0);
  assert.equal(scenarioEvidenceLines({...report, scenarios: [null]}).length, 0);
  const ref = {basis: "historicalReportedBasicEpsAnnualizedProxy", asOf: "2026-12-17", usedForValuation: false,
    terminalMultipleVerified: false, planned: 64, paired: 33, bothAssumptionsObserved: 6, proxyEntryGatePicked: 7, pickedPriceOnlyReturnTargetMet: 1};
  report.scenarios[0].historicalReference = ref;
  report.unapprovedDownsideStress = [{growthBps: -2000, exitMultiple: 12, stressPresentMinWon: 1248, stressPresentMaxWon: 1248, usedForValuation: false}];
  const withReference = scenarioEvidenceLines(report);
  assert.match(withReference[1], /동시 달성 6\/33건.*적정 배수 아님/);
  assert.ok(withReference.some(line => /하락 스트레스 연 -20%.*현재 평가 1,248원.*기존 상한에 미반영/.test(line)));
  ref.bothAssumptionsObserved = 34;
  assert.doesNotMatch(scenarioEvidenceLines(report)[1], /동시 달성/);
  assert.equal(scenarioEvidenceLines({...report, terminalMultipleVerified: true}).length, 0);
  report.capitalSensitivity={schema:1,basis:"reviewedExitMultipleAndIncrementalShareStress",usedForValuation:false,
    forecastVerified:false,futureIssuanceVerified:false,changesValuation:false,newProceedsOrEarningsIncluded:false,closeWon:9430,
    minimumExitMultiples:[{growthBps:0,minimumExitMultipleHundredths:4641}],
    shareCapacityScenarios:[{growthBps:0,exitMultiple:12,modeledShares:60354014,maximumTotalSharesAtClose:15604300,additionalShareHeadroom:-44749714}]};
  const capitalLines=scenarioEvidenceLines(report);
  assert.ok(capitalLines.some(l=>/최소 종료 배수 46.41배.*검토 배수 초과/.test(l)));
  assert.ok(capitalLines.some(l=>/기존 검토 주식 수부터 가격 조건 미충족.*발행 예측 아님/.test(l)));
  assert.ok(!scenarioEvidenceLines({...report,capitalSensitivity:{...report.capitalSensitivity,futureIssuanceVerified:true}}).some(l=>/최소 종료 배수/.test(l)));
});

test("own observed diluted trailing multiple never certifies terminal value", () => {
  const own = {basis: "ownAnnualDilutedTrailingMultiple", asOf: "2026-12-08", usedForValuation: false,
    terminalMultipleVerified: false, positiveYears: 5, lossYears: 1, trailingPERMin: 7.284,
    trailingPERMedian: 16.562, trailingPERMax: 26.28};
  assert.match(ownMultipleHistoryLine(own), /7\.284~26\.28배.*중앙 16\.562배.*적자 1년.*적정 종료 배수 미검증/);
  assert.equal(ownMultipleHistoryLine({...own, usedForValuation: true}), null);
  assert.equal(ownMultipleHistoryLine({...own, trailingPERMin: 30}), null);
});

test("quarter momentum shows reported slowing without projecting value", () => {
  const report = { schema: 1, basis: "reconciledReportedQuarterAndCumulativeApi", usedForValuation: false,
    recentReceipt: "20261113000001", priorReceipt: "20251113000001", periodEnd: "2026-09-30",
    latestQuarter: {salesGrowthPct: 25, operatingProfitGrowthPct: -12.5, operatingMarginChangePp: -6},
    earlierYearToDateExcludingQuarter: {salesGrowthPct: 37.5, operatingProfitGrowthPct: 57.14, operatingMarginChangePp: 2.5},
    salesGrowthDirection: "lower", operatingGrowthDirection: "lower", marginChangeDirection: "lower" };
  assert.match(momentumEvidenceLine(report).text, /매출 증가율 \+25%.*앞선 누적 \+37.5%, 둔화.*영업이익 증가율 -12.5%/);
  assert.equal(momentumEvidenceLine({...report, usedForValuation: true}), null);
  assert.equal(momentumEvidenceLine({...report, salesGrowthDirection: "higher"}), null);
});

test("reported earnings and completed capital changes cannot imply normal earnings or current dilution", () => {
  const receipt = "20261113000301";
  const e = { receipt, basis: "reportedInterimPretaxComponents", usedForValuation: false, allEarningsAdjustmentsVerified: false,
    groups: { tangibleDisposal: { entries: { gain: {reportedEffectWon: 6451000}, loss: {reportedEffectWon: -8801000} },
      reportedNetPretaxWon: -2350000, afterTaxOwnerAdjustmentWon: null, grossGainStressCandidateWon: 6451000 } } };
  const bridge = { state: "completedChangesIncludedInReportedShares", openingCommonShares: 24411695, convertedCommonShares: 1554770,
    exercisedOptionShares: 589600, closingCommonShares: 26556065, additionalSharesForCompletedChanges: 0,
    otherDilutionUnverified: true, verifiedListedShares: 26586065, listedMinusPeriodCommon: 30000, usedForValuation: false };
  const d = { receipt, usedForValuation: false, shareBridge: bridge, instruments: [ { receipt, issuer: "Other", basis: "originalIssueTerms",
    reportedConvertibleShares: 509519, parentShareTreatment: "excludeOtherIssuer", usedForValuation: false, currentMaximumDilutionVerified: false } ] };
  const row = (earnings, dilution) => ({filingEvidenceLedger: {topics: {earnings: {interpretation: earnings}, dilution: {interpretation: dilution}}}});
  const lines = earningsCapitalEvidenceLines(row(e, d));
  assert.match(lines[0].text, /세전 순액 -2,350,000원.*보수적 차감 검토.*미반영.*세후 정상 이익 미확정/);
  assert.match(lines[1].text, /이미 포함.*중복 가산 금지/);
  assert.match(lines[2].text, /차이 30,000주.*현재 희석 별도 확인/);
  assert.match(lines[3].text, /모회사 주식 분모에서 제외/);
  assert.equal(earningsCapitalEvidenceLines(row({...e, usedForValuation: true}, {...d, usedForValuation: true})).length, 0);
  assert.equal(earningsCapitalEvidenceLines(row(null, {...d, instruments: [], shareBridge: {...bridge, additionalSharesForCompletedChanges: 1}})).length, 0);
});

test("cash interpretation shows investment burden without approving valuation", () => {
  const prior = { receipt: "20251116000001", cfoWon: 1000, investmentAndFinancingLeaseWon: 900, cashAfterInvestmentAndFinancingLeaseWon: 100 };
  const recent = { receipt: "20261116000001", cfoWon: 1200, investmentAndFinancingLeaseWon: 1500, cashAfterInvestmentAndFinancingLeaseWon: -300 };
  const trend = { schema: 1, basis: "matchedReportedInterimCash", usedForValuation: false, periodEnd: "2026-09-30",
    state: "turnedNegative", periods: { prior, recent }, changesWon: {cfoWon: 200, investmentAndFinancingLeaseWon: 600, cashAfterInvestmentAndFinancingLeaseWon: -400} };
  const tax = { state: "comparativePresentationReconciled", field: "cashTaxPaidWon", paymentWon: 1000,
    previousInterpretationWon: -1000, directReport: {receipt: prior.receipt}, comparativeReport: {receipt: recent.receipt} };
  const row = (cash) => ({ filingEvidenceLedger: { topics: { cash } } });
  const lines = cashEvidenceLines(row({cashTrend: trend, cashTaxPresentation: tax}));
  assert.match(lines[0].text, /적자 전환.*차감 후 -300원.*가격 판단 별도/);
  assert.match(lines[2].text, /법인세 납부 1,000원.*부호 해소/);
  assert.equal(cashEvidenceLines(row({cashTrend: {...trend, usedForValuation: true}})).length, 0);
  assert.equal(cashEvidenceLines(row({cashTrend: {...trend, changesWon: {...trend.changesWon, cfoWon: 201}}})).length, 0);
  const growth = {schema: 1, basis: "matchedReportedSalesOperatingAndPostInvestmentCash", usedForValuation: false,
    normalizedFutureCashVerified: false, scope: "CFS", periodEnd: trend.periodEnd, priorReceipt: prior.receipt, recentReceipt: recent.receipt,
    state: "growthWithCashDeficit", priorCashToSalesBps: 200, recentCashToSalesBps: -300,
    cashChangeWon: -400, cfoChangeWon: 200, investmentAndLeaseChangeWon: 600};
  const enriched = {...trend, scope: "CFS", growthAlignment: growth};
  assert.match(cashEvidenceLines(row({cashTrend: enriched}))[1].text, /매출·영업이익 증가에도 투자 후 현금 적자.*2.00% → -3.00%/);
  assert.equal(cashEvidenceLines(row({cashTrend: {...enriched, growthAlignment: {...growth, normalizedFutureCashVerified: true}}})).length, 2);
});

test("priced watch is independent of rank and never labels stale prices current", () => {
  const session = "2026-12-17", code = "123456";
  const record = { code, name: "Sample", state: "unchangedBasis", lastMonitoredOn: session,
    currentCloseWon: 2200, currentReviewCeilingWon: 2400, lastApproved: { reviewCeilingWon: 2400 } };
  const book = { schema: 1, executionEnabled: false, asOf: session, records: { [code]: record } };
  assert.equal(watchedEntries({ asOf: session, companies: {}, valuationWatch: book }).length, 1);
  assert.equal(watchedEntries({ asOf: session, valuationWatch: { ...book, executionEnabled: true } }).length, 0);
  assert.match(watchSummary(record, session).text, /검토 상한 이내.*현재 상한/);
  assert.match(watchSummary({ ...record, currentCloseWon: 2600 }, session).text, /상한 대기/);
  for (const r of [{ ...record, state: "detailedReviewHeld" }, { ...record, lastMonitoredOn: "2026-12-16" }]) {
    const summary = watchSummary(r, session);
    assert.equal(summary.active, false);
    assert.match(summary.text, /과거 상한.*현재 효력 미확인/);
    assert.doesNotMatch(summary.text, /현재 상한/);
  }
});

test("disclosure bridge shows derivative offsets and scaled CB evidence without approving valuation", () => {
  const receipt = "20261116001006";
  const bridge = { receipt, basis: "interimYearToDatePretaxFinanceLines", usedForValuation: false,
    normalizedOwnerEarningsAdjustmentWon: null, derivativeNetWon: 320, components: {
      valuationGainWon: { won: 430 }, valuationLossWon: { won: 0 },
      tradingGainWon: { won: 70 }, tradingLossWon: { won: 180 } } };
  const record = (d) => ({ filingEvidenceLedger: { topics: { earnings: { derivativeBridge: d }, dilution: {
    cbBaseline: { state: "parentBalanceReportedInScaledUnits", receipt, usedForValuation: false },
    reportedIssueTerms: [{ receipt, series: 1, periodEnd: "2026-09-30", issuerRelation: "parent",
      includedInParentShareBasis: false, reportedOutstandingFaceWon: 100000000000, balanceScaleWon: 1000000,
      reportedConversionPriceWon: 238664 }],
  } } } });
  assert.match(derivativeEvidenceLine(record(bridge)).text, /평가 순액 430원.*거래 순액 -110원.*세후 귀속 조정 미확인/);
  assert.equal(derivativeEvidenceLine(record({ ...bridge, derivativeNetWon: 430 })), null);
  assert.match(cbEvidenceLines(record(bridge)).at(-1).text, /100,000백만원.*238,664원.*현재 잔액 미확인/);
});

test("entry timing shows both dates and prices only as opening observations", () => {
  const row = { name: "Sample", signalDate: "2026-12-17", ceilingWon: 2400, waitThrough: "2027-02-15",
    commonReviewOnOrAfter: "2029-12-17", immediate: { state: "observedOpen", session: "2026-12-18", openWon: 2600 },
    waitForCeiling: { state: "observedOpenAtOrBelowCeiling", session: "2026-12-21", openWon: 2300, unverifiedWeekdays: 1 } };
  const timing = { schema: 1, mode: "sameSignalOpenOnly", executionEnabled: false, performanceMeasured: false,
    asOf: "2026-12-21", total: 1, waitCalendarDays: 60, commonHorizonYears: 3, recent: [row] };
  const lines = (data) => entryTimingLines({ asOf: "2026-12-21", entryTimingComparison: data });
  assert.match(lines(timing)[0], /체결·수익률 미측정/);
  assert.match(lines(timing)[1], /바로: 2026-12-18 2,600원.*대기: 2026-12-21 2,300원.*미확인 평일 1일/);
  assert.equal(lines({ ...timing, recent: [{ ...row, waitForCeiling: { ...row.waitForCeiling, openWon: 2500 } }] }).length, 1);
  assert.deepEqual(lines({ ...timing, performanceMeasured: true }), []);
});

test("timing status distinguishes absent, carried, healthy with no prices, and missing market data", () => {
  const feed = { asOf: "2026-12-21" };
  const entryTimingComparison = { schema: 1, mode: "sameSignalOpenOnly", executionEnabled: false,
    performanceMeasured: false, asOf: "2026-12-18", total: 0, waitCalendarDays: 60, commonHorizonYears: 3, recent: [] };
  const report = (status, counts, asOf = "2026-12-18") => entryTimingLines({ ...feed, entryTimingComparison,
    entryTimingHealth: { asOf: feed.asOf, status, counts, observationsAsOf: asOf, latestVerifiedOpenSession: asOf } });
  assert.deepEqual(entryTimingLines({ ...feed, entryTimingComparison }), []);
  assert.match(report("carriedForward", {})[0], /갱신 실패.*2026-12-18/);
  assert.equal(report("carriedForward", {}).length, 2);
  assert.match(report("checkedNoNewObservations", {}, feed.asOf)[0], /새 관측 없음/);
  assert.match(report("incomplete", { openUnverified: 1, marketClosed: 1 })[0], /거래일 시가 미확인 1건.*공식 휴장 1건/);
});

test("note work distinguishes missing originals, indexing and interpretation without promoting a price", () => {
  const receipt = "20261116001006";
  const work = { schema: 1, usedForValuation: false, topics: {
    earnings: { state: "indexPending", indexed: 12, remaining: 3, nextIndex: { receipt, position: 25 } },
    dilution: { state: "interpretationPending", indexed: 3, remaining: 0, nextComparison: { receipt, block: 14 } },
  }, sourceGaps: [{ receipt, state: "sourceUnavailable" }, { receipt: "javascript:alert(1)", state: "sourceUnavailable" }] };
  const [earnings, dilution, missing, ...extra] = filingNoteWorkLines({ filingNoteWork: work });
  assert.match(earnings.text, /추출 중.*25번째/);
  assert.match(dilution.text, /대조 필요/);
  assert.match(missing.text, /수집 또는 열람 실패/);
  assert.equal(dilution.receipt, receipt);
  assert.deepEqual(extra, []);
  assert.deepEqual(filingNoteWorkLines({ filingNoteWork: { ...work, usedForValuation: true } }), []);
});

test("public feed preserves holds and cannot represent execution", () => {
  const feed = load();
  assert.equal(validate(feed), true);
  const [code, held] = Object.entries(feed.companies).find(([, row]) => row.status === "held");
  assert.equal(validate({ ...feed, executionEnabled: true }), false);
  assert.equal(validate({ ...feed, companies: { ...feed.companies, [code]: { ...held, reviewCeilingWon: 1 } } }), false);
  assert.equal(validate({ ...feed, companies: { ...feed.companies, [code]: { ...held, nextChecks: [] } } }), false);
});

test("optional discovery details only accept structured evidence", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies)[0];
  const discovery = { track: "verified", topics: ["earnings"], originalReceipts: ["20261113001234"],
    missingOriginalReceipts: [], statementStatus: "reconciled" };
  const make = (d) => ({ ...feed, companies: { ...feed.companies, [code]: { ...row, discovery: d } } });
  assert.equal(validate(make(discovery)), true);
  assert.equal(validate(make({ ...discovery, topics: null })), false);
});

test("a delayed collection retains the earlier market date and records the actual collection time", () => {
  const feed = { ...load(), mode: "dailyCollection", asOf: "2026-12-11",
    observedAt: "2026-12-11T20:43:00+09:00", collectedAt: "2026-12-12T13:29:53+09:00" };
  assert.equal(validate(feed), true);
  assert.equal(validate({ ...feed, collectedAt: "2026-12-11T12:00:00+09:00" }), false);
  assert.equal(validate({ ...feed, asOf: "2026-12-12" }), false);
});

test("growth thesis details cannot turn a held candidate into a price scenario", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies).find(([, candidate]) => candidate.status === "held");
  const check = (thesisReview) => validate({ ...feed, companies: { ...feed.companies, [code]: { ...row, thesisReview } } });
  assert.equal(check({ evidenceStatus: "unverified" }), true);
  assert.equal(check({ evidenceStatus: "observed", receipt: "20261113000008" }), false);
  assert.equal(check({ evidenceStatus: "unverified", priceRequirement: {
    terminalEpsWon: 1000, annualGrowthBps: 500, years: 3, multiple: 8, returnBps: 1200 } }), false);
});

test("confirmed weaknesses in the feed require a source, period, and negative amount", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies).find(([, candidate]) => candidate.status === "held");
  const check = (entry) => validate({ ...feed, companies: { ...feed.companies, [code]: { ...row,
    holdDiagnostics: { collectionFailure: [], interpretationNeeded: [], confirmedWeakness: [entry] } } } });
  const base = { code: "reportedPostInvestmentCashNegative", nextCheck: "Check cash.", periodEnd: "2026-09-30",
    source: "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261113000008", receipt: "20261113000008", valueWon: -100 };
  assert.equal(check(base), true);
  assert.equal(check({ ...base, valueWon: 1 }), false);
  assert.equal(check({ ...base, receipt: "" }), false);
});

test("dashboard registers overview and per-company entry points", () => {
  const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
  assert.match(html, /data-view="reviewView"/);
  assert.match(html, /scripts\/dashboard-growth-review\.js/);
  assert.match(html, /id="companyGrowthReview"/);
});

test("automatic recheck evidence cannot mislabel a held result as calculated", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies).find(([, candidate]) => candidate.status === "held");
  const check = (recheck) => validate({ ...feed, companies: { ...feed.companies, [code]: { ...row, recheck } } });
  const base = { trigger: "newFiling", checkedOn: "2026-12-14", outcome: "stillHeld",
    nextCheckOn: "2026-12-28", newReceipts: ["20261211000001"], resolvedReasons: [], newReasons: [] };
  assert.equal(check(base), true);
  assert.equal(check({ ...base, outcome: "calculated" }), false);
  assert.equal(check({ ...base, newReceipts: ["invalid"] }), false);
  assert.equal(check({ ...base, nextCheckOn: null }), false);
});

test("optional evidence handles three stages and never renders a held record as priced", () => {
  const feed = load();
  const [code, row] = Object.entries(feed.companies).find(([, candidate]) => candidate.status === "held");
  const topics = { earnings: { state: "observed", nextCheck: "세후 귀속액 대조" },
    cash: { state: "reconciled", nextCheck: null }, dilution: { state: "notVerified", nextCheck: null } };
  const ledger = { schema: 1, executionEnabled: false, valuationStatus: "held", topics };
  assert.deepEqual(filingEvidenceLines({ ...row, filingEvidenceLedger: ledger }).map((line) => line.state),
    ["공시 표기 확인 · 대조 대기", "대조 완료 · 가격 미반영", "미확인"]);
  const malformed = { ...row, filingEvidenceLedger: { ...ledger, topics: { ...topics, dilution: { state: "usedByValuation" } } } };
  assert.deepEqual(filingEvidenceLines(malformed), []);
  assert.equal(validate({ ...feed, companies: { ...feed.companies, [code]: malformed } }), true);
});

test("CB evidence separates a zero reported balance, cash paid, and conversion price", () => {
  const bond = { series: 2, periodEnd: "2026-09-30", quarterEndFaceWon: 17462500000,
    quarterEndConversionPriceWon: 5555, receipt: "20261111000395", reportedFaceEffectiveDate: "2026-11-30",
    reportedFaceAfterLastBuybackWon: 0, reconciledBuybacks: [{ receipt: "20261130900851",
      conversionPriceWon: 5555, reportedAcquisitionPaymentWon: 19534121778 }] };
  const cb = { state: "reportedBuybackReconciled", usedForValuation: false, coverageThrough: "2026-12-15", bonds: [bond] };
  const lines = (cbRollforward) => cbEvidenceLines({ filingEvidenceLedger: { topics: { dilution: { cbRollforward } } } });
  assert.match(lines(cb)[0].text, /검토 가격 미반영/);
  assert.match(lines(cb)[2].text, /잔액 0원.*19,534,121,778원.*5,555원/);
  assert.equal(lines(cb)[2].receipt, "20261130900851");
  assert.equal(lines({ ...cb, usedForValuation: true }).length, 0);
  const unresolved = lines({ ...cb, state: "unresolvedNotices", unresolvedNotices: [
    { receipt: "20261130900851", title: "전환청구권행사" }, { receipt: "javascript:", title: "invalid" }] });
  assert.deepEqual(unresolved.map((row) => row.receipt), [undefined, "20261111000395", "20261130900851"]);
  assert.equal(unresolved.some((row) => row.text.includes("잔액 0원")), false);
});

test("late same-session candidates render separately and cannot replace a primary review", () => {
  const base = load();
  const row = Object.values(base.companies).find((v) => v.status === "held");
  const extra = { asOf: base.asOf, executionEnabled: false, scanAt: "2026-12-17T05:16:09+09:00",
    collectedAt: "2026-12-17T05:30:00+09:00", companies: { ZZ9087: row } };
  assert.deepEqual(supplementalEntries({ ...base, scanFollowup: extra }), [["ZZ9087", row]]);
  for (const invalid of [{ ...extra, asOf: "2026-01-01" }, { ...extra, executionEnabled: true },
    { ...extra, companies: { [Object.keys(base.companies)[0]]: row } }]) {
    const feed = { ...base, scanFollowup: invalid };
    assert.equal(supplementalEntries(feed), null);
    assert.equal(validate(feed), true);
  }
});

test("CB baseline labels distinguish a download failure, an unreadable table, and no observed balance", () => {
  const line = (state) => cbEvidenceLines({ filingEvidenceLedger: { topics: { dilution: {
    cbBaseline: { state, usedForValuation: false, receipt: "20261113000612" } } } } })[0];
  assert.match(line("originalCollectionFailed").text, /수집 실패/);
  assert.match(line("balanceTableUnreconciled").text, /대조 미완료/);
  assert.match(line("noBalanceEvidenceObserved").text, /CB 없음으로 판단하지 않음/);
  assert.match(line("otherIssuerBalanceOnly").text, /타 발행사/);
  assert.equal(line("balanceTableUnreconciled").receipt, "20261113000612");
  assert.equal(line("bogus"), undefined);
});

test("filing continuation distinguishes verified progress, wait, and failures", () => {
  const baseline = load();
  const audit = { asOf: baseline.asOf, executionEnabled: false, indexedItemsThisRun: 595, remainingItems: 939,
    states: { resumed: 1, notSelectedThisRun: 4, originalUnavailable: 2, continuityMismatch: 1 } };
  const report = (obj) => noteContinuityLines({ ...baseline, filingNoteContinuity: obj });
  const lines = report(audit);
  assert.match(lines[0], /595개.*939개/);
  assert.match(lines[1], /재개: 1건/);
  assert.match(lines[2], /대상 아님: 4건/);
  assert.match(lines[3], /확보 실패: 2건/);
  assert.match(lines[4], /불일치: 1건/);
  assert.deepEqual(report({ ...audit, asOf: "2026-01-01" }), []);
  assert.deepEqual(report({ ...audit, executionEnabled: true }), []);
  const aged = report({ ...audit, remainingIssuers: 24, remainingDocuments: 58, olderThanRetentionWindowDocuments: 2 });
  assert.match(aged[1], /24개 기업.*58건 공시/);
  assert.match(aged[2], /45일 초과.*2건.*기록 유지/);
  const populated = report({ ...audit, previouslyOpenDocuments: 58, queueFlow: { previousRemainingItems: 1897, resumedItems: 55,
    indexCompletedDocuments: 1, newOrChangedPendingDocuments: 15, newOrChangedPendingItems: 335 } });
  assert.match(populated[1], /1,897개.*55개.*색인 완료 1건/);
  assert.match(populated[2], /신규·변경 대기 15건.*335개.*회계 해석과 별도/);
  const reservedContinuation = { state: "resumed", code: "000660", receipt: "20260317000635", previousOffset: 24,
    indexedBefore: 24, indexedNow: 24, previousRemaining: 45, remainingUnindexed: 21,
    clearedForValuation: false, priorCheckpointReused: true };
  assert.match(report({ ...audit, reservedContinuation }).at(-1), /000660.*24.*48.*21개/);
  assert.deepEqual(report({ ...audit, reservedContinuation: { ...reservedContinuation, indexedBefore: 1 } }), lines);
});

test("first-entry evidence shows an observed opening, never a fill or performance", () => {
  const feed = load();
  const observed = { schema: 1, asOf: feed.asOf, executionEnabled: false, performanceMeasured: false, cases: [
    { name: "Sample", signalDate: "2026-12-16", closeWon: 2500, reviewBasis: { reviewCeilingWon: 2400 },
      status: "openAtOrBelowCeiling", openingPriceWon: 2350, openingIsNotAFill: true, etfOpen: { openWon: 40000 } }] };
  const rows = (j) => firstEntryLines({ ...feed, firstEntryEvidence: j });
  assert.match(rows(observed)[0], /시가 상한 이내 2,350원.*ETF 시가 40,000원/);
  assert.deepEqual(rows({ ...observed, performanceMeasured: true }), []);
  assert.deepEqual(rows({ ...observed, executionEnabled: true }), []);
  const longTerm = { archivedCases: 85, verifiedOpeningPairs: 12, dueForThreeYearReview: 3 };
  assert.match(rows({ ...observed, cases: [], longTerm })[0], /장기 장부 85건.*3년 도래 3건/);
  assert.deepEqual(rows({ ...observed, cases: [], longTerm: { ...longTerm, dueForThreeYearReview: 91 } }), []);
});

test("single-metric observations need matching slots and cannot enable execution", () => {
  const base = { schema: 1, mode: "matchedObservationOnly", executionEnabled: false };
  const a = "000001", b = "000002", receipt = "20261110000001";
  const row = { name: "Sample", industry: "Parts", salesGrowthPct: 20, operatingMarginPct: 7,
    receipt, source: `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=${receipt}` };
  const feed = { ...base, scanAt: "2026-12-17T20:11:00+09:00", slotsPerRoute: 1,
    coverage: { sampled: 2, compared: 2 }, groups: [{ slot: 1, codes: [a, b] }],
    routes: { salesGrowthOnly: [{ slot: 1, code: a }], operatingMarginOnly: [{ slot: 1, code: b }] },
    companies: { [a]: { ...row, code: a }, [b]: { ...row, code: b } } };
  assert.equal(validateObservations({ ...base, status: "awaitingFirstScan" }), true);
  assert.equal(validateObservations(feed), true);
  assert.equal(validateObservations({ ...feed, executionEnabled: true }), false);
  assert.equal(validateObservations({ ...feed, groups: [{ slot: 1, codes: [a, "000003"] }] }), false);
  assert.equal(validateObservations({ ...feed, companies: { ...feed.companies, [b]: { ...row, code: b, source: "https://example.com" } } }), false);
});
