"""Report or remove verified local duplicates of old completed WeCom jobs."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import stat


DATA = Path(__file__).resolve().parents[1] / 'data'
JOB = re.compile(r'[a-f0-9]{64}')
MASTER = re.compile(r'[a-f0-9]{32}')
CASE = re.compile(r'(?:height|cover)-case-[a-f0-9]{32}')
REVIEW = re.compile(r'cover-review-[a-z0-9_]+')
INTERMEDIATES = {'reference.png', 'readback.png', 'before-meter.png', 'after-meter.png', 'normal.jpg', 'private.jpg'}


class UnsafePath(ValueError):
    pass


def plain(path, *, directory=False):
    for parent in reversed(path.parents):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or reparse(info):
            raise UnsafePath()
    info = path.lstat()
    if reparse(info) or (not stat.S_ISDIR(info.st_mode) if directory else
                          not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise UnsafePath()
    return info


def reparse(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def intact(file, expected):
    return stamp(plain(file)) == stamp(expected)


def sha256(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@lru_cache(maxsize=32)
def master_digest(file, fingerprint):
    digest = sha256(file)
    if stamp(plain(file)) != fingerprint:
        raise UnsafePath()
    return digest


def read_record(file):
    info = plain(file)
    if info.st_size > 1024 * 1024:
        raise ValueError('record too large')
    result = json.loads(file.read_text(encoding='utf-8-sig'))
    if not isinstance(result, dict) or not intact(file, info):
        raise ValueError('invalid record')
    return result, info


def completed_before(state, cutoff):
    if state.get('status') != 'completed':
        return False
    updated = datetime.fromisoformat(state['updatedAt'])
    return updated.tzinfo is not None and updated < cutoff


def archived_paths(manifest, key, subdir, job):
    root = Path(manifest['root'])
    entries = manifest[key]
    if not root.is_absolute() or '..' in root.parts or not manifest.get('verifiedAt') or not isinstance(entries, list) or not 1 <= len(entries) <= 20:
        raise ValueError('invalid archive receipt')
    directory = root / subdir / f'任务_{job[:12]}'
    suffixes = ('.psd',) if key == 'psd' else ('.jpg', '.jpeg')
    paths = [Path(item) for item in entries]
    if len(set(paths)) != len(paths) or any(p.parent != directory or p.suffix.lower() not in suffixes for p in paths):
        raise ValueError('invalid archive path')
    return paths


def verified_psds(output, archived, totals):
    pairs = []
    for archive in archived:
        source = output / archive.name
        try:
            local, saved = plain(source), plain(archive)
            if (not local.st_size or local.st_size != saved.st_size or
                    (local.st_dev, local.st_ino) == (saved.st_dev, saved.st_ino) or
                    sha256(source) != sha256(archive) or not intact(source, local) or not intact(archive, saved)):
                totals['psd_mismatch'] += 1
                continue
        except FileNotFoundError:
            totals['psd_missing'] += 1
            continue
        except (OSError, UnsafePath):
            totals['psd_unavailable_or_unsafe'] += 1
            continue
        pairs.append(((source, local), (archive, saved)))
    return pairs


def verified_jpgs(output, images, control):
    journal, info = read_record(control / 'delivery.json')
    hashes, items = journal['fingerprints'], journal['items']
    if len(hashes) != len(images) or len(items) != len(images) or any(i.get('status') != 'sent' for i in items):
        raise ValueError('delivery not confirmed')
    guards = [(control / 'delivery.json', info)]
    for archive, digest in zip(images, hashes):
        local = output / archive.name
        info = plain(local)
        if not info.st_size or info.st_size > 10 * 1024 * 1024 or sha256(local) != digest or not intact(local, info):
            raise ValueError('JPG no longer matches its receipt')
        guards.append((local, info))
    return guards


def work_candidates(work):
    files, directories = [], []

    def review(folder):
        plain(folder, directory=True)
        files.extend((f, None) for f in folder.iterdir() if f.suffix.lower() == '.jpg')
        directories.append(folder)

    plain(work, directory=True)
    for case in work.iterdir():
        if case.name == 'template.psd':
            files.append((case, ''))
        elif CASE.fullmatch(case.name):
            try:
                plain(case, directory=True)
                for file in case.iterdir():
                    if file.name == 'template.psd':
                        files.append((file, ''))
                    elif file.suffix == '.psd' and MASTER.fullmatch(file.stem):
                        files.append((file, file.stem))
                    elif file.name == 'editable.psd' or file.name in INTERMEDIATES:
                        files.append((file, None))
                    elif REVIEW.fullmatch(file.name):
                        review(file)
                    elif file.name == 'jobs':
                        plain(file, directory=True)
                        for job in file.iterdir():
                            try:
                                plain(job, directory=True)
                            except (OSError, UnsafePath):
                                continue
                            files.extend((p, None) for p in job.iterdir() if p.name == 'result.psd' or p.name in INTERMEDIATES)
                            directories.append(job)
                        directories.append(file)
                directories.append(case)
            except (OSError, UnsafePath):
                continue
        elif REVIEW.fullmatch(case.name):
            try:
                review(case)
            except (OSError, UnsafePath):
                continue
    return files, directories


def masters_for(data):
    masters = []
    try:
        root = data / 'templates'
        plain(root, directory=True)
        for folder in root.iterdir():
            if MASTER.fullmatch(folder.name):
                file = folder / 'template.psd'
                try:
                    info = plain(file)
                    if info.st_size:
                        masters.append((file, info))
                except (OSError, UnsafePath):
                    continue
    except (OSError, UnsafePath):
        pass
    return masters


def verified_work_file(file, master_id, masters, info):
    if master_id is None:
        return True
    matches = [(p, s) for p, s in masters if s.st_size == info.st_size and (not master_id or p.parent.name == master_id)]
    if not matches:
        return False
    digest = sha256(file)
    return any(intact(p, s) and master_digest(p, stamp(s)) == digest for p, s in matches)


def prune_job(folder, data, masters, cutoff, apply):
    totals = Counter()
    control = data / 'wecom_control' / folder.name
    state_file = control / 'status.json'
    try:
        plain(folder, directory=True)
        try:
            state, state_info = read_record(state_file)
        except FileNotFoundError:
            state_file = folder / 'status.json'
            state, state_info = read_record(state_file)
        if not completed_before(state, cutoff):
            return totals
    except (OSError, KeyError, TypeError, ValueError):
        totals['unreadable_status'] += 1
        return totals
    totals['completed_eligible'] += 1
    archive_file = control / 'archive.json'
    try:
        manifest, archive_info = read_record(archive_file)
        archived = archived_paths(manifest, 'psd', 'PSD', folder.name)
    except (OSError, KeyError, TypeError, ValueError):
        totals['unverified_archive'] += 1
        return totals
    output = folder / 'output'
    pairs = verified_psds(output, archived, totals)
    state_checks = [(state_file, state_info), (archive_file, archive_info)]

    def remove(file, info, category):
        if apply:
            if not intact(file, info):
                raise UnsafePath()
            file.unlink()
        totals[category + '_files'] += 1
        totals[category + '_bytes'] += info.st_size

    if len(pairs) == len(archived) and not state.get('latestDeliveredRevision'):
        try:
            files, directories = work_candidates(folder / 'work')
            if files or directories:
                jpgs = archived_paths(manifest, 'images', 'JPG', folder.name)
                jpg_checks = verified_jpgs(output, jpgs, control)
                work = []
                for file, master_id in files:
                    try:
                        info = plain(file)
                        if verified_work_file(file, master_id, masters, info) and intact(file, info):
                            work.append((file, info))
                    except (OSError, UnsafePath):
                        totals['work_unsafe_or_unavailable'] += 1
                guards = [*state_checks, *jpg_checks, *(entry for pair in pairs for entry in pair)]
                if not apply or all(intact(*entry) for entry in guards):
                    for file, info in work:
                        try:
                            remove(file, info, 'work')
                        except (OSError, UnsafePath):
                            totals['work_unsafe_or_unavailable'] += 1
                    if apply:
                        for directory in directories:
                            try:
                                plain(directory, directory=True)
                                directory.rmdir()
                            except (OSError, UnsafePath):
                                pass
        except FileNotFoundError:
            pass
        except (OSError, KeyError, TypeError, ValueError):
            totals['unverified_work'] += 1

    for (file, info), share in pairs:
        try:
            if not apply or all(intact(*entry) for entry in [*state_checks, share]):
                remove(file, info, 'output_psd')
        except (OSError, UnsafePath):
            totals['psd_unavailable_or_unsafe'] += 1
    return totals


def prune(data, *, keep_days=7, apply=False, now=None):
    data = Path(data).absolute()
    jobs = data / 'wecom_jobs'
    plain(jobs, directory=True)
    folders = [folder for folder in jobs.iterdir() if JOB.fullmatch(folder.name)]
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=keep_days)
    totals = Counter(completed_eligible=0, work_files=0, work_bytes=0, output_psd_files=0, output_psd_bytes=0)
    masters = masters_for(data)

    def inspect(folder):
        return prune_job(folder, data, masters, cutoff, apply)

    if apply:
        for folder in folders:
            totals.update(inspect(folder))
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for result in pool.map(inspect, folders):
                totals.update(result)
    return {'mode': 'apply' if apply else 'dry-run', 'keep_days': keep_days, **totals}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='核对并统计，不删除（默认）')
    mode.add_argument('--apply', action='store_true', help='删除通过校验的本机临时文件和归档副本')
    parser.add_argument('--keep-days', type=int, default=7, help='保留多少天内完成的任务（默认 7）')
    args = parser.parse_args()
    if not 0 <= args.keep_days <= 36500:
        parser.error('--keep-days 须为 0 至 36500 的整数')
    try:
        summary = prune(DATA, keep_days=args.keep_days, apply=args.apply)
    except (OSError, UnsafePath):
        parser.exit(1, '无法安全读取任务目录。\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
