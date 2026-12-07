from pathlib import Path

from PIL import Image
import pytest

from app.layout import LayoutError
from app.psd_verify import export_verified_psd


@pytest.mark.parametrize('color', [121,125])
def test_psd_readback_shares_pixel_tolerance_and_restores_document(tmp_path, color):
    calls = []

    class Engine:
        def call(self, name, args=None):
            if name == 'doc_export':
                file = Path(args['path'])
                if file.suffix == '.png':
                    Image.new('RGB',(16,12), (color if file.stem == 'readback' else 120,0,0)).save(file)
            calls.append((name,args))
            return {'index': 1, 'width':16}

    file = tmp_path/'result.psd'
    verified = []
    if color > 121:
        with pytest.raises(LayoutError,match='差异过大'):
            export_verified_psd(Engine(),0,file,verified.append)
    else:
        export_verified_psd(Engine(),0,file,verified.append)
    assert len(verified)==1 and verified[0]['width']==16
    assert calls[-2:] == [('doc_close',{'index':1}),('doc_select',{'index':0})]
