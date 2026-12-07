"""Verify that the exported layered PSD renders like the original document."""
from PIL import Image, ImageChops, ImageStat

from .layout import LayoutError


def export_verified_psd(engine, document_index, file, verify_document):
    reference = file.with_name('reference.png')
    readback = file.with_name('readback.png')
    engine.call('doc_export', {'path': str(reference)})
    engine.call('doc_export', {'path': str(file)})
    reopened = engine.call('doc_open', {'path': str(file)})
    try:
        verify_document(engine.call('doc_inspect'))
        engine.call('doc_export', {'path': str(readback)})
        with Image.open(reference) as original, Image.open(readback) as actual:
            if original.size != actual.size:
                raise LayoutError('PSD 回读画布尺寸与导出前不同。')
            diff = ImageStat.Stat(ImageChops.difference(original.convert('RGB'), actual.convert('RGB'))).mean
            if max(diff) > 1.5:
                raise LayoutError(f'PSD 回读画面与导出前差异过大（RGB 平均差 {max(diff):.2f}）。')
    finally:
        try:
            engine.call('doc_close', {'index': reopened['index']})
        finally:
            engine.call('doc_select', {'index': document_index})
