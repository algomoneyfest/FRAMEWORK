'use strict';
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const hash = value => crypto.createHash('sha256').update(value).digest('hex');
const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
const nonce = /^[0-9a-f]{32}$/;
const delivery = /^[a-zA-Z0-9][a-zA-Z0-9_-]{7,95}$/;
const text = item => (typeof item?.message === 'string' ? item.message : item?.message?.text || '').replace(/\r\n/g, '\n').trim();
const delay = ms => new Promise(resolve => setTimeout(resolve,ms));

function requireThat(cond, message) {
  if (!cond) throw new Error(message);
}
function validJob(j, key, token, since) {
  const now = Date.now();
  requireThat(j && j.v===1 && j.workspace===key && nonce.test(token) && j.nonce===token, 'invalid_route');
  requireThat(Number.isSafeInteger(j.created) && Number.isSafeInteger(j.expires)
      && j.created>=since && j.created<=now+500 && j.expires>now && j.expires-j.created<=120000,'expired');
  requireThat(['ping','probe','send'].includes(j.action),'unknown_operation');
  if (j.action==='ping') return;
  requireThat(typeof j.id==='string' && uuid.test(j.id) && Number.isSafeInteger(j.count) && j.count>0
    && typeof j.last==='string' && !!j.last && typeof j.history==='string'
    && /^[a-f0-9]{64}$/.test(j.history) && typeof j.select==='boolean','invalid_history');
  if (j.action==='probe') return;
  requireThat(typeof j.delivery==='string' && delivery.test(j.delivery)
    && typeof j.message==='string' && !!j.message.trim() && !/^[/@]/.test(j.message.trim())
    && !j.message.includes('\0') && Buffer.byteLength(j.message)<=48000,'invalid_message');
}

// Export only the metadata needed to identify history. No conversation is stored by the provider.
function compact(doc,job) {
  const rows = doc?.requests || [];
  const last = rows.at(-1);
  const same = (!doc?.sessionId || doc.sessionId===job.id) && rows.length===job.count
    && last?.requestId===job.last && hash(rows.map(r=>r.requestId||'').join('\n'))===job.history;
  return {
    same, model:last?.modelId, state:last?.modelState?.value, completed:last?.modelState?.completedAt,
    editing:!!rows.some(r=>r.shouldBeRemovedOnSend),
    input:!!(doc?.inputState?.inputText?.trim() || doc?.inputState?.attachments?.length || doc?.pendingRequests?.length),
    duplicate:job.action==='send' && text(last)===job.message.trim(),
    accepted:job.action==='send' && rows.length>job.count &&
      hash(rows.slice(0,job.count).map(r=>r.requestId||'').join('\n'))===job.history &&
      text(rows[job.count])===job.message.trim() ? rows[job.count].requestId : null
  };
}

async function route(job, api) {
  let live=await api.snapshot(job);
  if(job.action==='probe') return {status:'checked', id:job.id, matches:!!live?.same,
    idle:!!live?.same && live.state===1 && !live.editing && !live.input};
  if(!live?.same && job.select){
    requireThat(api.permitted(), 'expired_or_disabled');
    await api.selectSession(job.id);
    live=await api.snapshot(job);
  }
  requireThat(live?.same, 'other_session_or_changed_history');
  requireThat(!live.editing && !live.input && !live.duplicate, 'pending_edit_or_duplicate');
  requireThat(live.model && live.model===job.model,'changed_model');
  requireThat([1,2,3].includes(live.state) && live.completed, 'not_idle');
  if(live.state===2){
    // On some builds a running request exports as cancelled with a moving timestamp.
    await delay(80);
    const again=await api.snapshot(job);
    requireThat(again?.same && again.completed===live.completed && again.state===2 &&
      !again.editing && !again.input && again.model===live.model,'unstable_session');
  }
  requireThat(api.permitted(), 'expired_or_disabled');
  api.reserve(); // single use, no retry once submit may have started
  await api.submit(job.message);
  return await api.confirm(job);
}

function atomic(file, object){
  const tmp = file+'.'+crypto.randomUUID()+'.part';
  fs.writeFileSync(tmp,JSON.stringify(object),{flag:'wx'});
  fs.renameSync(tmp,file);
}

async function handle(job,ctx){
  validJob(job,ctx.key,ctx.token,ctx.since);
  if(job.action==='ping') return ctx.ping();
  const file=path.join(ctx.store,'chatSessions',job.id+'.jsonl');
  requireThat(fs.existsSync(file) && fs.lstatSync(file).isFile(),'unknown_thread');
  if(job.action==='probe')return route(job,ctx);
  const folder=path.join(ctx.dir,'receipts');
  fs.mkdirSync(folder,{recursive:true});
  const receipt = path.join(folder,job.delivery+'.json');
  const base={workspace:ctx.key,id:job.id,delivery:job.delivery,hash:hash(job.message),previous:job.last};
  if(fs.existsSync(receipt)){
    const previous=JSON.parse(fs.readFileSync(receipt,'utf8'));
    requireThat(previous.id===job.id && previous.hash===base.hash,'delivery_conflict');
    return previous;
  }
  let reserved=false;
  const reserve=()=>{
    fs.writeFileSync(receipt, JSON.stringify({...base,status:'in_flight',at:new Date().toISOString()}),{flag:'wx'});
    reserved=true;
  };
  let result;
  try {result=await route(job,{...ctx,reserve});}
  catch(error){result={status:reserved?'unknown':'rejected',error:shortError(error)};}
  const record={...base,...result,at:new Date().toISOString()};
  if(reserved) atomic(receipt,record);
  else fs.writeFileSync(receipt,JSON.stringify(record),{flag:'wx'});
  return record;
}

function shortError(err){
  const msg=String(err.message);
  return /^[a-z_]{2,60}$/.test(msg)?msg:'command_or_storage_error';
}
module.exports={atomic,handle,shortError,compact,validJob,route,delay};
