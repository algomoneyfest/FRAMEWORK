// VS Code test double. The real extension and transport run against temporary fixtures only.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const root=process.argv[2],key='a'.repeat(32),store=path.join(root,'storage',key);
assert.ok(fs.existsSync(path.join(root,'TEST_ONLY')));
process.env.APPDATA=root;
let current=process.argv[3];
const seen=new Map(),commands=[];
function trace(op) {fs.appendFileSync(path.join(root,'events'),JSON.stringify(op)+'\n');}
const uri=s=>({scheme:s.split(':')[0],path:s.split(':')[1]});
const vscode={
 version:'test',env:{}, Uri:{parse:uri,from:obj=>obj},EventEmitter:class{dispose(){}},
 FileType:{File:1,Directory:2},
 workspace:{
  workspaceFile:{scheme:'file',fsPath:path.join(root,'demo.code-workspace')},
  isTrusted:true,registerFileSystemProvider(s,p){seen.set(s,p);return {dispose:()=>seen.delete(s)}}
 },
 commands:{
  getCommands:async()=>commands,
  async executeCommand(op,arg){
   const file=path.join(store,'chatSessions',current+'.jsonl');
   if(op==='workbench.action.chat.export'){
    const doc=JSON.parse(fs.readFileSync(file,'utf8')).v;
    delete doc.sessionId;
    const provider=seen.get(arg.scheme);
    provider.writeFile(arg,Buffer.from(JSON.stringify(doc)));
    assert.ok(provider.stat(arg).size);
   } else if(op==='workbench.action.chat.openSessionInEditorGroup'){
    assert.equal(arg.resource.scheme,'vscode-chat-session');
    current=Buffer.from(arg.resource.path.slice(1),'base64url').toString();
    trace({op:'select',current});
   } else if(op==='workbench.action.focusActiveEditorGroup'){
    trace({op:'selected',current});
   } else if(op==='workbench.action.chat.submit'){
    assert.deepEqual(arg.acceptInputOptions,{preserveFocus:true,preserveInput:true});
    trace({op:'send',current,input:arg.inputValue});
    const log=path.join(store,'GitHub.copilot-chat','transcripts');
    fs.mkdirSync(log,{recursive:true});
    fs.appendFileSync(path.join(log,current+'.jsonl'),JSON.stringify({
     type:'user.message',data:{content:arg.inputValue},id:'mock-'+current})+'\n');
   }else throw Error('unexpected_operation');
  }
 }
};
// Load the same module with a test-only VS Code adapter, without requiring Electron.
const entry=path.resolve(__dirname,'../extension/extension.js');
const req=require('node:module').createRequire(entry);
const mod={exports:{}};
const run=require('node:vm').compileFunction(fs.readFileSync(entry,'utf8'),['require','module']);
run(name=>name==='vscode'?vscode:req(name),mod);
mod.exports.activate({storageUri:{fsPath:path.join(store,'fake')},subscriptions:[],extension:{packageJSON:{version:'test'}}});
