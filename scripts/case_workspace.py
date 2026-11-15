"""Choose an explicit, new work folder for sandboxed batch renderers.

No ACLs or sandbox settings are changed. Explicit work folders use the existing
workspace's inherited permissions and remain available for diagnosis/revision.
"""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import uuid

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
