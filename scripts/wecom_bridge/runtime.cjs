'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const renameWait = new Int32Array(new SharedArrayBuffer(4));

function atomicJson(file, value) {
  const tmp = file + '.' + crypto.randomUUID() + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify(value, null, 2), {flag:'wx', mode:0o600});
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

// A failed job must not poison the promise chain or grow an unbounded backlog.
class SerialQueue {
  constructor({limit=20, perSender=4} = {}) {
    this.limit=limit; this.perSender=perSender; this.pending=0; this.counts=new Map(); this.tail=Promise.resolve();
    this.jobs=new Map();
  }
  canAccept(key) { return this.pending < this.limit && (this.counts.get(key)||0) < this.perSender; }
  release(entry) {
    if (entry.released) return;
    entry.released=true;
    if (entry.id) this.jobs.delete(entry.id);
    this.pending--;
    const left=this.counts.get(entry.key)-1;
    if (left) this.counts.set(entry.key,left); else this.counts.delete(entry.key);
  }
  cancelWaiting(id) {
    const entry=this.jobs.get(id);
    if (!entry || entry.started) return false;
    this.release(entry);
    return true;
  }
  add(key, task, id=null) {
    if (id && this.jobs.has(id)) throw Error('ALREADY_QUEUED');
    if (!this.canAccept(key)) throw Error('QUEUE_FULL');
    const entry={id,key,started:false,released:false};
    if (id) this.jobs.set(id,entry);
    this.pending++; this.counts.set(key, (this.counts.get(key)||0)+1);
    const run=this.tail.then(()=>{
      if (entry.released) return;
      entry.started=true;
      return task();
    }).finally(()=>this.release(entry));
    this.tail = run.catch(()=>{}); return run;
  }
}

// One shared limiter bounds downloads across all queued messages, not per job.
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

module.exports = {atomicJson, readJson, stateDir, stateFile, readState, writeState, status, SerialQueue, recoveryAction, createLimiter};
