'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {compact,route,validJob}=require('../extension/dispatch');
const {createHash}=require('node:crypto');
const id='01234567-abcd-4412-8899-012345678901';
const key='b'.repeat(32);
const job={action:'send',id,nonce:'a'.repeat(32),v:1,workspace:key,select:false,count:1,
  created:Date.now(),expires:Date.now()+30000,model:'m',message:'hola',delivery:'delivery-001',
  last:'req',history:createHash('sha256').update('req').digest('hex')};
const idle={same:true,model:'m',state:1,completed:42};
const make=(snapshot)=>({snapshot,permitted:()=>true,reserve:()=>assert.fail('reservó envío'),
  submit:()=>assert.fail('envió sin permiso'),selectSession:()=>assert.fail('cambió sesión')});

test('rejects expired, cross-workspace and unknown commands',()=>{
 validJob(job,key,job.nonce,0);
 for(const diff of [{workspace:'b'}, {expires:0}, {delivery:'../other'}, {id:'../other'}, {action:'exec'}, {message:'/new'}]){
  assert.throws(()=>validJob({...job,...diff},key,job.nonce,0));
 }
});
test('matches entire request history and rejects forks with a distinct id',()=>{
 const doc={sessionId:id,requests:[{requestId:'req',modelState:{value:1},message:'anterior'}]};
 assert.equal(compact(doc,job).same,true);
 assert.equal(compact({...doc,sessionId:'another'},job).same,false);
 assert.equal(compact(doc,{...job,history:'1'.repeat(64)}).same,false);
});
test('does not submit if another chat is selected, model changed, draft, duplicate or active request',async()=>{
 for(const bad of [{same:false},{model:'other'},{input:true},{duplicate:true},{state:0},{editing:true}]){
   await assert.rejects(route(job,make(async()=>({...idle,...bad}))),/other_session|changed_model|pending_edit|not_idle/);
 }
});
test('a moving cancellation timestamp is an active session',async()=>{
 let stamp=0;
 await assert.rejects(route(job,make(async()=>({...idle,state:2,completed:++stamp}))),/unstable_session/);
});
test('selection cannot skip validation and expiry is rechecked before reservation',async()=>{
 const api=make(async()=>({same:false}));
 api.selectSession=async target=>assert.equal(target,id);
 await assert.rejects(route({...job,select:true},api),/other_session/);
 await assert.rejects(route(job,{...make(async()=>idle),permitted:()=>false}),/expired_or_disabled/);
});
