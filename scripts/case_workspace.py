"""Choose an explicit, new work folder for sandboxed batch renderers.

No ACLs or sandbox settings are changed. Explicit work folders use the existing
workspace's inherited permissions and remain available for diagnosis/revision.
"""
from contextlib import contextmanager
import errno
import logging
import os
from pathlib import Path
import shutil
import stat
import tempfile
import uuid


def publish_file(source, target):
    source_info = source.lstat()
    if not stat.S_ISREG(source_info.st_mode) or source_info.st_nlink != 1:
        raise ValueError('成品须为工作目录内的独立文件。')
    # Windows rename is atomic and refuses an existing target. On POSIX
    # rename may replace it, so use exclusive creation there as well as on EXDEV.
    if os.name == 'nt':
        try:
            source.rename(target)
            return
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise

    created = None
    with source.open('rb') as reader:
        writer = target.open('xb')
        try:
            with writer:
                created = os.fstat(writer.fileno())
                shutil.copyfileobj(reader, writer)
        except BaseException:
            try:
                if created is not None and os.path.samestat(created, target.lstat()):
                    target.unlink()
            except OSError:
                pass
            raise


@contextmanager
def case_workspace(output_dir, prefix, work_root=None):
    if work_root is None:
        with tempfile.TemporaryDirectory(prefix=prefix, dir=output_dir) as tmp:
            yield Path(tmp)
    else:
        parent=Path(work_root).resolve()
        parent.mkdir(parents=True,exist_ok=True)
        folder=parent/(prefix.strip('.')+uuid.uuid4().hex)
        folder.mkdir()  # create a fresh folder; never overwrite or chmod an old one
        yield folder
        # The renderer has closed PhotoCraft and published its outputs. The
        # worker still has to verify and deliver the job before any cleanup.
        try:
            with (folder / '.render-completed').open('x', encoding='ascii') as marker:
                marker.write('completed\n')
        except OSError as error:
            logging.getLogger(__name__).warning('无法记录渲染完成标记，保留工作副本 (%s)', error.errno)
