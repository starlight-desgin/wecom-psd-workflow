'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {fileHash, plainDirectory} = require('./archive.cjs');

const unsafePath = 'UNSAFE_WORK_PATH';
const templateId = /^[a-f0-9]{32}$/;
const caseDirectory = /^(?:height|cover)-case-[a-f0-9]{32}$/;
const reviewDirectory = /^cover-review-[a-z0-9_]+$/;
const intermediates = new Set(['reference.png','readback.png','before-meter.png','after-meter.png','normal.jpg','private.jpg']);

function warnSkipped(warn, error) {
  const code = error.message === unsafePath ? unsafePath :
    /^E[A-Z0-9_]{1,30}$/.test(error.code || '') ? error.code : 'UNKNOWN';
  warn('WARNING 临时 PSD 清理跳过 '+code);
}

async function jobWork(jobsRoot, folder) {
  const id = path.basename(folder);
  if (!/^[a-f0-9]{64}$/.test(id) || path.relative(jobsRoot, folder) !== id) throw Error(unsafePath);
  await plainDirectory(jobsRoot, unsafePath);
  return path.join(fs.realpathSync.native(jobsRoot), id, 'work');
}

async function entries(directory) {
  try {
    await plainDirectory(directory, unsafePath);
    return await fs.promises.readdir(directory, {withFileTypes:true});
  } catch (error) {
    if (error.code === 'ENOENT') return [];
    throw error;
  }
}

function inside(root, file) {
  const relative = path.relative(root, file);
  if (!relative || relative === '..' || relative.startsWith('..'+path.sep) || path.isAbsolute(relative))
    throw Error(unsafePath);
}

function plainDirectorySync(directory) {
  for (let current=directory;;current=path.dirname(current)) {
    const info=fs.lstatSync(current);
    if (!info.isDirectory() || info.isSymbolicLink()) throw Error(unsafePath);
    if (path.dirname(current)===current) return;
  }
}

function regularFile(root, file) {
  inside(root, file);
  const info = fs.lstatSync(file, {throwIfNoEntry:false});
  if (info) {
    plainDirectorySync(path.dirname(file));
    if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1 ||
        path.relative(file, fs.realpathSync.native(file))) throw Error(unsafePath);
  }
  return info;
}

function unchanged(before, current) {
  return current && ['dev','ino','size','mtimeMs','ctimeMs'].every(key=>current[key] === before[key]);
}

async function snapshotWork(jobsRoot, folder, warn) {
  if (process.env.CLEANUP_WORK_TEMPLATE_ON_SUCCESS?.trim().toLowerCase() === 'false') return null;
  try {
    const work = await jobWork(jobsRoot, folder);
    return new Set((await entries(work)).map(entry=>entry.name.toLowerCase()));
  } catch (error) {
    warnSkipped(warn, error);
    return null;
  }
}

async function workCopies(work, before, warn) {
  const copies = [], directories = [];
  const add = (dir, names) => names.forEach(name=>copies.push({file:path.join(dir,name)}));
  async function collectReview(dir) {
    for (const item of await entries(dir)) if (/\.jpg$/i.test(item.name)) add(dir,[item.name]);
    directories.push(dir);
  }
  for (const entry of await entries(work)) {
    const {name} = entry;
    if (before.has(name.toLowerCase())) continue;
    const dir = path.join(work, name);
    if (name.toLowerCase() === 'template.psd') {
      copies.push({file:dir, template:true});
      continue;
    }
    if (!entry.isDirectory()) continue;
    try {
      if (reviewDirectory.test(name)) {
        await collectReview(dir);
      } else if (caseDirectory.test(name)) {
        for (const staged of await entries(dir)) {
          const match=/^([a-f0-9]{32})\.psd$/.exec(staged.name);
          const file=path.join(dir,staged.name);
          if (match || staged.name==='template.psd') copies.push({file,template:true,id:match?.[1]});
          else if (staged.name==='editable.psd' || intermediates.has(staged.name)) copies.push({file});
          else if (staged.isDirectory() && reviewDirectory.test(staged.name)) await collectReview(file);
          else if (staged.name==='jobs' && staged.isDirectory()) {
            for (const item of await entries(file)) {
              if (!item.isDirectory()) continue;
              const job=path.join(file,item.name);
              add(job,['result.psd',...intermediates]);
              directories.push(job);
            }
            directories.push(file);
          }
        }
        directories.push(dir);
      }
    } catch (error) {
      warnSkipped(warn,error);
    }
  }
  return {copies,directories};
}

async function cleanupWorkPsds({jobsRoot, folder, before, images, psdSources, warn}) {
  if (!before || !images.length || !psdSources?.length) return;
  try {
    const work = await jobWork(jobsRoot, folder);
    const {copies,directories} = await workCopies(work,before,warn);
    if (!copies.length && !directories.length) return;
    const output = path.join(path.dirname(work),'output');
    await plainDirectory(output, unsafePath);
    const deliveries=[];
    for (const {real,bytes} of images) {
      const info=regularFile(output,real);
      if (!bytes.length || info?.size!==bytes.length || !bytes.equals(fs.readFileSync(real)) ||
          !unchanged(info,regularFile(output,real))) return;
      deliveries.push({file:real,info});
    }
    for (const source of psdSources) {
      if (!source.size || !source.archiveStat || !path.isAbsolute(source.archiveFile)) return;
      deliveries.push({file:source.file,info:source});
    }
    const templates = path.join(fs.realpathSync.native(path.dirname(jobsRoot)), 'templates');
    const masters = [];
    if (copies.some(copy=>copy.template)) {
      for (const entry of await entries(templates)) {
        if (!entry.isDirectory() || !templateId.test(entry.name)) continue;
        const file = path.join(templates, entry.name, 'template.psd');
        try {
          const info = regularFile(templates, file);
          if (info?.size) masters.push({file, id:entry.name, ...info});
        } catch (error) { warnSkipped(warn,error); }
      }
    }

    const verified=[];
    for (const copy of copies) {
      try {
        const info = regularFile(work, copy.file);
        if (!info) continue;
        let master;
        if (copy.template) {
          const references=masters.filter(ref=>ref.size===info.size && (!copy.id || copy.id===ref.id));
          if (!references.length) continue;
          const digest=await fileHash(copy.file);
          for (const ref of references) {
            if ((ref.sha256 ??= await fileHash(ref.file))===digest) { master=ref;break; }
          }
          if (!master) continue;
        }
        verified.push({file:copy.file,info,master});
      } catch (error) {
        warnSkipped(warn, error);
      }
    }
    // Both PSD copies were hash-checked at archive time. Recheck the remote
    // identity asynchronously once, then make only local calls while removing.
    const archiveIntact=await Promise.all(psdSources.map(async ({archiveFile,archiveStat})=>{
      await plainDirectory(path.dirname(archiveFile),unsafePath);
      const current=await fs.promises.lstat(archiveFile);
      return current.isFile() && !current.isSymbolicLink() && current.nlink===1 && unchanged(archiveStat,current);
    }));
    if (!archiveIntact.every(Boolean) || !deliveries.every(({file,info})=>unchanged(info,regularFile(output,file)))) return;
    for (const {file,info,master} of verified) {
      try {
        if (master && !unchanged(master,regularFile(templates,master.file))) continue;
        if (unchanged(info,regularFile(work,file))) fs.unlinkSync(file);
      } catch (error) { warnSkipped(warn,error); }
    }
    for (const directory of directories) {
      try {
        inside(work,directory);
        plainDirectorySync(directory);
        fs.rmdirSync(directory);
      } catch (error) {
        if (!['ENOENT','ENOTEMPTY','EEXIST'].includes(error.code)) warnSkipped(warn,error);
      }
    }
  } catch (error) {
    warnSkipped(warn, error);
  }
}

module.exports = {snapshotWork, cleanupWorkPsds};
