'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const renameWait = new Int32Array(new SharedArrayBuffer(4));

function atomicText(file, value) {
  const tmp = file + '.' + crypto.randomUUID() + '.tmp';
  fs.writeFileSync(tmp, value, {flag:'wx', mode:0o600});
  try {
    // Windows readers may briefly deny replacement of the destination. Keep
    // the old JSON intact and retry only these transient sharing failures.
    for (let attempt=0;;attempt++) {
      try { fs.renameSync(tmp, file); break; }
      catch (error) {
        if (process.platform!=='win32' || !['EPERM','EACCES','EBUSY'].includes(error.code) || attempt>=5) throw error;
        Atomics.wait(renameWait,0,0,10*2**attempt);
      }
    }
  } finally { if (fs.existsSync(tmp)) fs.unlinkSync(tmp); }
}
function atomicJson(file, value) {
  atomicText(file,JSON.stringify(value,null,2));
}
function readJson(file, fallback = null) {
  if (!fs.existsSync(file)) return fallback;
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}
function stateDir(folder) {
  const jobs=path.resolve(__dirname,'../../data/wecom_jobs');
  if(path.dirname(path.resolve(folder))===jobs && /^[a-f0-9]{64}$/.test(path.basename(folder)))
    return path.resolve(jobs,'../wecom_control',path.basename(folder));
  return folder; // standalone validation fixtures
}
function stateFile(folder,name){return path.join(stateDir(folder),name);}
function readState(folder,name,fallback=null){
  const file=stateFile(folder,name);
  return readJson(fs.existsSync(file)?file:path.join(folder,name),fallback);
}
function writeState(folder,name,value){
  fs.mkdirSync(stateDir(folder),{recursive:true});atomicJson(stateFile(folder,name),value);
}
function status(folder, values) {
  const next = {...readState(folder,'status.json',{}), ...values, updatedAt:new Date().toISOString()};
  writeState(folder,'status.json',next); return next;
}

class SerialQueue {
  constructor({limit=20, perSender=4, concurrency=1} = {}) {
    if (!Number.isInteger(concurrency) || concurrency<1) throw Error('INVALID_CONCURRENCY');
    this.limit=limit; this.perSender=perSender; this.concurrency=concurrency;
    this.pending=0; this.counts=new Map();
    this.jobs=new Map();
    this.waiting=[];
    this.running=new Set();
    this.releaseWaiters=[];
  }
  canAccept(key) { return this.pending < this.limit && (this.counts.get(key)||0) < this.perSender; }
  willWait(key) { return this.running.has(key) || this.running.size>=this.concurrency; }
  waitForRelease() { return new Promise(resolve=>this.releaseWaiters.push(resolve)); }
  async drain() { while (this.pending) await this.waitForRelease(); }
  get tail() { return this.drain(); }

  release(entry) {
    if (entry.started) this.running.delete(entry.key);
    if (entry.id) this.jobs.delete(entry.id);
    this.pending--;
    const left=this.counts.get(entry.key)-1;
    if (left) this.counts.set(entry.key,left); else this.counts.delete(entry.key);
    for (const resolve of this.releaseWaiters.splice(0)) resolve();
    this.schedule();
  }
  cancelWaiting(id) {
    const entry=this.jobs.get(id);
    if (!entry || entry.started) return false;
    this.waiting.splice(this.waiting.indexOf(entry),1);
    this.release(entry);
    entry.resolve();
    return true;
  }
  add(key, task, id=null) {
    if (id && this.jobs.has(id)) throw Error('ALREADY_QUEUED');
    if (!this.canAccept(key)) throw Error('QUEUE_FULL');
    const entry={id,key,task,started:false};
    const run=new Promise((resolve,reject)=>Object.assign(entry,{resolve,reject}));
    void run.catch(()=>{}); // Preserve rejection for the caller without poisoning the queue.
    if (id) this.jobs.set(id,entry);
    this.pending++; this.counts.set(key, (this.counts.get(key)||0)+1);
    this.waiting.push(entry);
    this.schedule();
    return run;
  }
  schedule() {
    while (this.running.size<this.concurrency) {
      const index=this.waiting.findIndex(entry=>!this.running.has(entry.key));
      if (index<0) return;
      const [entry]=this.waiting.splice(index,1);
      // Reserve the slot synchronously so the next acknowledgement sees it.
      entry.started=true;
      this.running.add(entry.key);
      void this.run(entry);
    }
  }
  async run(entry) {
    try { entry.resolve(await Promise.resolve().then(entry.task)); }
    catch (error) { entry.reject(error); }
    finally { this.release(entry); }
  }
}

// A shared limiter bounds resource use across jobs.
function createLimiter(limit) {
  if (!Number.isInteger(limit) || limit < 1) throw Error('INVALID_LIMIT');
  let active=0; const waiting=[];
  return async task => {
    if (active>=limit) await new Promise(resolve=>waiting.push(resolve));
    else active++;
    try { return await task(); }
    finally { const next=waiting.shift(); if(next)next(); else active--; }
  };
}

function recoveryAction(state, hasResult) {
  if (['sending','delivery_unknown'].includes(state)) return 'hold';
  if (['queued','processing','ready'].includes(state)) return hasResult ? 'deliver' : 'process';
  if (state==='delivery_failed' && hasResult) return 'deliver';
  if (state === 'preparing') return 'missing_materials';
  return 'skip';
}

module.exports = {atomicText, atomicJson, readJson, stateDir, stateFile, readState, writeState, status, SerialQueue, recoveryAction, createLimiter};
