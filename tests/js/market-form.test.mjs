import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const source=readFileSync(new URL('../../sbsm/static/app.js',import.meta.url),'utf8');
const handler=source.slice(source.indexOf('  if (target.id === "market-test"'),source.indexOf('  if(target.id==="telegram-test")'));
const refresh=source.slice(source.indexOf('async function refresh()'),source.indexOf('\nfunction showToast'));
const form=source.slice(source.indexOf('const marketForm ='),source.indexOf('\nfunction testAlertsCard'));

function context(api){
  const elements={};
  for(const id of ['market-provider','market-symbol','market-result','market-test','market-activate'])elements[id]={id,value:id==='market-provider'?'dhan':id==='market-symbol'?'POLYCAB':'',disabled:false,textContent:''};
  const ctx={state:{source:'account',loading:false},delays:[],api,AbortSignal,URLSearchParams,Promise,
    $:selector=>elements[selector.slice(1)],document:{getElementById:id=>elements[id]},h:String,
    location:{origin:"https://sbsm-trading.vercel.app"},badge:String,date:()=> 'market timestamp',render:()=>{},elements};
  ctx.setTimeout=(resolve,ms)=>{ctx.delays.push(ms);resolve();};
  vm.createContext(ctx);
  vm.runInContext(form+'\n'+refresh+'\nasync function exercise(){const target=elements["market-test"];'+handler+'}\nfunction snapshot(){return {...marketForm};}',ctx);
  return ctx;
}

test('Dhan is selected by default and pending form fields are disabled',()=>{
  const ctx=context(()=>{});
  vm.runInContext('marketForm.busy=true;html=marketDataCard({providers:{dhan:true,kite:false},feed_mode:"kite"})',ctx);
  assert.match(ctx.html,/<option value="dhan" selected>/);
  assert.match(ctx.html,/<select id="market-provider" disabled>/);
  assert.match(ctx.html,/id="market-symbol" disabled/);
});

test('background refresh does not replace a pending quote form',async()=>{
  let calls=0;
  const ctx=context(()=>{calls++;throw Error('unexpected request');});
  vm.runInContext('marketForm.busy=true',ctx);
  await ctx.refresh();
  assert.equal(calls,0);
});

test('rate-limit response retries automatically and preserves symbol/provider',async()=>{
  let calls=0;
  const ctx=context(async path=>{
    calls++;
    assert.match(path,/provider=dhan/);
    assert.match(path,/symbol=POLYCAB/);
    if(calls===1)throw Object.assign(Error('Broker busy'),{status:429,retryAfter:3});
    return {provider:'dhan',symbol:'POLYCAB',fresh:true,quote:{last_price:100,bid:99,ask:100,bid_quantity:10,ask_quantity:10,asof_ms:1}};
  });
  await ctx.exercise();
  assert.equal(calls,2);
  assert.deepEqual(ctx.delays,[3000]);
  const saved=ctx.snapshot();
  assert.equal(saved.provider,'dhan');assert.equal(saved.symbol,'POLYCAB');assert.equal(saved.busy,false);
  assert.match(saved.result,/DHAN.*POLYCAB.*Fresh/);
  assert.equal(ctx.elements['market-provider'].disabled,false);
});

test('repeated throttling stops after bounded retries and re-enables controls',async()=>{
  let calls=0;
  const ctx=context(async()=>{calls++;throw Object.assign(Error('rate limited'),{status:429,retryAfter:3});});
  await ctx.exercise();
  assert.equal(calls,3);
  assert.equal(ctx.delays.length,2);
  assert.equal(ctx.snapshot().busy,false);
  assert.equal(ctx.elements['market-test'].disabled,false);
  assert.equal(ctx.snapshot().result,'rate limited');
});

test('waiting signals display their next session without changing the stored outcome',()=>{
  const helpers=source.slice(source.indexOf('function signalOutcome'),source.indexOf('function stock'));
  const ctx={human:v=>String(v??'—'),date:v=>'IST:'+v};
  vm.createContext(ctx);
  vm.runInContext(helpers,ctx);
  const signal={status:'ACCEPTED',reason:'WAITING_NEXT_SESSION',decision:{wait_until_ms:12345}};
  assert.equal(ctx.signalOutcome(signal),'WAITING_SESSION');
  assert.match(ctx.signalReason(signal),/Waiting for next session.*IST:12345/);
  assert.equal(signal.status,'ACCEPTED');
  assert.equal(ctx.signalOutcome({status:'EXPIRED',reason:'ENTRY_EXPIRED'}),'EXPIRED');
  assert.equal(ctx.signalOutcome({status:'FILLED',reason:null}),'FILLED');
});

test('Breeze appears alongside Dhan and Kite with private credential instructions',()=>{
  const ctx=context(()=>{});
  vm.runInContext('html=marketDataCard({providers:{breeze:false,dhan:true,kite:true},feed_mode:"dhan"})',ctx);
  for(const provider of ['breeze','dhan','kite'])assert.match(ctx.html,new RegExp('option value="'+provider+'"'));
  assert.match(ctx.html,/SBSM_BREEZE_API_KEY/);
  assert.match(ctx.html,/SBSM_BREEZE_API_SECRET/);
  assert.match(ctx.html,/SBSM_BREEZE_SESSION_TOKEN/);
  assert.match(ctx.html,/Active paper feed · Dhan/);
});

test('Breeze stream setup message is shown when no quote is available',async()=>{
  const ctx=context(async()=>({provider:'breeze',symbol:'ICICIBANK',quote:null,message:'Select Breeze as the active provider to start its worker stream.'}));
  ctx.elements['market-provider'].value='breeze';
  await ctx.exercise();
  assert.match(ctx.snapshot().result,/BREEZE.*Select Breeze as the active provider/);
});

 test('Connect Breeze explains daily login without redeploy and uses the same-origin callback',()=>{
  const ctx=context(()=>{});
  vm.runInContext('html=marketDataCard({providers:{breeze:true,dhan:true,kite:true},feed_mode:"breeze"})',ctx);
  assert.match(ctx.html,/id="breeze-connect"/);
  assert.match(ctx.html,/without a Render redeploy/);
  assert.match(ctx.html,/https:\/\/sbsm-trading.vercel.app\/auth\/breeze\/callback/);
});

 test('unlinked Breeze shows one-time account ID field and linked accounts hide it',()=>{
  const ctx=context(()=>{});
  vm.runInContext('html=marketDataCard({providers:{breeze:true},feed_mode:"breeze",breeze_session:{account_linked:false,updated_ms:1,expires_ms:0}})',ctx);
  assert.match(ctx.html,/id="breeze-account"/);
  assert.doesNotMatch(ctx.html,/Session saved/);
  vm.runInContext('html=marketDataCard({providers:{breeze:true},feed_mode:"breeze",breeze_session:{account_linked:true}})',ctx);
  assert.doesNotMatch(ctx.html,/id="breeze-account"/);
});

test('saved Breeze session is distinguished from a login prompt',()=>{
 const ctx=context(()=>{});
 vm.runInContext('html=marketDataCard({providers:{breeze:true},feed_mode:"breeze",breeze_session:{account_linked:true,saved_session:true}})',ctx);
 assert.match(ctx.html,/Reconnect Breeze/);
 assert.match(ctx.html,/Breeze session is saved/);
 assert.doesNotMatch(ctx.html,/No usable Breeze session/);
});

test('Breeze failures show a specific safe explanation and never reflect unknown URL values',()=>{
 const ctx={};vm.createContext(ctx);
 const helper=source.slice(source.indexOf('function breezeLoginMessage'),source.indexOf('async function init'));
 vm.runInContext(helper,ctx);
 assert.match(ctx.breezeLoginMessage('failed','ACCOUNT_MISMATCH'),/does not match/);
 assert.match(ctx.breezeLoginMessage('failed','BROWSER_COOKIE_MISSING'),/cookie/);
 assert.doesNotMatch(ctx.breezeLoginMessage('failed','SECRET_IN_URL'),/SECRET_IN_URL/);
});
