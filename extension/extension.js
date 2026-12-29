'use strict';
const vscode = require('vscode');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {atomic, handle, shortError, compact, delay} = require('./dispatch');
const run = (command,...args) => vscode.commands.executeCommand(command,...args);
const norm = value => path.resolve(value).toLowerCase();
const read = file => JSON.parse(fs.readFileSync(file,'utf8'));
const age = file => Date.now()-fs.statSync(file).mtimeMs;
const ask = /^ask-([0-9a-f]{32})\.json$/;
const cmd = {export:'workbench.action.chat.export',submit:'workbench.action.chat.submit',
             select:'workbench.action.chat.openSessionInEditorGroup',editor:'workbench.action.focusActiveEditorGroup'};

// A fresh in-memory file provider accepts a single export. It never exposes the chat to other clients.
async function snapshot(job){
  const scheme='codexthread'+crypto.randomBytes(10).toString('hex');
  const uri=vscode.Uri.parse(scheme+':/verify.json');
  const events=new vscode.EventEmitter();
  let meta=null,size=0;
  const deny=()=>{throw vscode.FileSystemError.NoPermissions()};
  const provider=vscode.workspace.registerFileSystemProvider(scheme,{
    onDidChangeFile:events.event,watch:()=>({dispose(){}}),
    stat(u){
      if(!u.path||u.path==='/')return {type:vscode.FileType.Directory,ctime:0,mtime:0,size:0};
      if(size && u.path===uri.path)return {type:vscode.FileType.File,ctime:0,mtime:Date.now(),size};
      throw vscode.FileSystemError.FileNotFound(u);
    },
    readDirectory:()=>[],createDirectory:deny,delete:deny,rename:deny,readFile:deny,
    writeFile(u,data){
      if(u.path!==uri.path || size) return deny();
      size=data.byteLength;
      meta=compact(JSON.parse(Buffer.from(data.buffer,data.byteOffset,size).toString('utf8')),job);
    }
  },{isCaseSensitive:true});
  try {await run(cmd.export,uri);return meta;}
  finally{provider.dispose();events.dispose();}
}

async function selectSession(sid) {
  const uri=vscode.Uri.from({scheme:'vscode-chat-session',authority:'local',
                             path:'/'+Buffer.from(sid).toString('base64url')});
  await run(cmd.select,{resource:uri});
  await run(cmd.editor);
}

function makeAPI(ctx,key,store,dir,permitted,job){
  const transcript=job?.action==='send' && typeof job.id==='string'
    && /^[a-f0-9-]{36}$/.test(job.id) ? path.join(store,'GitHub.copilot-chat','transcripts',job.id+'.jsonl') : null;
  let offset=null;
  return {key,store,dir,permitted,snapshot,selectSession,
    async ping(){
      const set=new Set(await vscode.commands.getCommands(false));
      return {status:'online',version:ctx.extension.packageJSON.version,vscode:vscode.version,
        available:Object.fromEntries(Object.entries(cmd).map(([k,v])=>[k,set.has(v)])),
        localPrompt:set.has('workbench.action.chat.openSessionWithPrompt.local'),
        targetedInput:set.has('_chat.voice.acceptInput')};
    },
    submit(message){
      offset=transcript && fs.existsSync(transcript)?fs.statSync(transcript).size:0;
      return run(cmd.submit,{inputValue:message,acceptInputOptions:{preserveFocus:true,preserveInput:true}});
    },
    async confirm(j){
      // Confirm in the requested session, not just by the return value of submit.
      const until=Math.min(j.expires-1500,Date.now()+5000);
      while(Date.now()<until){
        await delay(225);
        if(!transcript || !fs.existsSync(transcript))continue;
        const bytes=fs.statSync(transcript).size-offset;
        if(bytes<0 || bytes>4*1024*1024)break;
        if(!bytes)continue;
        const f=fs.openSync(transcript,'r');
        const buf=Buffer.alloc(bytes);
        try{fs.readSync(f,buf,0,bytes,offset);}finally{fs.closeSync(f);}
        for(const line of buf.toString('utf8').split('\n')){
          if(!line.includes('"user.message"'))continue;
          let e;
          try{e=JSON.parse(line);}catch{continue;}
          if(e.type==='user.message' && e.data?.content?.replace(/\r\n/g,'\n').trim()===j.message.trim()){
            return {status:'sent',evidence:'transcript',message_id:e.id};
          }
        }
      }
      const after=await snapshot(j);
      if(after?.accepted)return {status:'sent',evidence:'history',request_id:after.accepted};
      return {status:'unknown',error:'missing_confirmation'};
    }
  };
}

function activate(context){
  if(!vscode.workspace.isTrusted || !process.env.APPDATA || !context.storageUri ||
     vscode.env.remoteName || process.platform!=='win32')return;
  const store=path.dirname(context.storageUri.fsPath);
  const key=path.basename(store);
  if(!/^[a-f0-9]{32}$/.test(key))return;
  const target=vscode.workspace.workspaceFile || vscode.workspace.workspaceFolders?.[0]?.uri;
  if(target?.scheme!=='file')return;
  const dir=path.join(process.env.APPDATA,'CodexVSCodeBridge','v1',key);
  const conf=path.join(dir,'enabled.json');
  function enabled(){
    try{
      const config=read(conf);
      return config.key===key && norm(config.path)===norm(target.fsPath) &&
         Number.isSafeInteger(config.since) && vscode.workspace.isTrusted ? config.since : null;
    }catch{return null;}
  }
  let busy=false,stopped=false,lastClean=0;
  async function poll(){
    if(stopped || busy)return;
    busy=true;
    try{
      const since=enabled();
      if(!since)return;
      const files=fs.readdirSync(dir);
      if(Date.now()-lastClean>60000){
        lastClean=Date.now();
        for(const file of files){
          if(!/^(?:reply|work)-[a-f0-9]{32}\.json$/.test(file))continue;
          const p=path.join(dir,file);
          try{if(age(p)>300000)fs.unlinkSync(p);}catch{}
        }
      }
      for(const file of files){
        const token=ask.exec(file)?.[1];
        if(!token || stopped || enabled()!==since)continue;
        const claim=path.join(dir,'work-'+token+'.json');
        try{fs.renameSync(path.join(dir,file),claim);}catch{continue;}
        let response;
        try{
          const stat=fs.lstatSync(claim);
          if(!stat.isFile() || stat.size>100000)throw new Error('invalid_payload');
          const job=read(claim);
          fs.unlinkSync(claim);
          const permitted=()=>!stopped && enabled()===since && Date.now()<job.expires;
          const api=makeAPI(context,key,store,dir,permitted,job);
          response=await handle(job,{...api,token,since});
        }catch(err){response={status:'rejected',error:shortError(err)};}
        finally{try{fs.unlinkSync(claim);}catch{}}
        atomic(path.join(dir,'reply-'+token+'.json'),{...response,nonce:token,workspace:key});
      }
    }catch(err){console.warn('[Codex Thread Bridge]',shortError(err));}
    finally{busy=false;}
  }
  const timer=setInterval(poll,1000);
  context.subscriptions.push({dispose(){stopped=true;clearInterval(timer);}});
  void poll();
}
module.exports={activate};
