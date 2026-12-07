"""Filesystem template library for the enterprise WeChat robot."""
from .config import write_json
from .photocraft import PhotoCraft
from .previews import template_previews

HEIGHT_TEMPLATE_IDS = {
    '高新': '3315344bdff8495baa6ac58ce21c6381',
    '郑州': 'ebde1c9a8c4b4d71b6fc9027ed03fd78',
    '武侯': 'dacc0b09ed64402ca7e9e185ea53945f',
    '西安': '8160be1784c748a397bb3e7a6765a847',
    '青羊': '4187ab5bbc214956a3f0429c601b21e5',
}
XINZHIGAO_COVER_ID = 'e126e0442a5e40738e20a6ff05a801f0'
COVER_TEMPLATE_IDS = {
    '武侯': '9f483687cde1433eb2fc1bbddae71b92', '南昌': XINZHIGAO_COVER_ID, '南宁': XINZHIGAO_COVER_ID,
}
SOURCE_TEMPLATE_IDS = {
    '身高高新模板': HEIGHT_TEMPLATE_IDS['高新'], '郑州身高案例模板': HEIGHT_TEMPLATE_IDS['郑州'],
    '身高武侯模板': HEIGHT_TEMPLATE_IDS['武侯'], '西安身高模板': HEIGHT_TEMPLATE_IDS['西安'],
    '青羊-身高对比': HEIGHT_TEMPLATE_IDS['青羊'],
    '武侯-科普封面': COVER_TEMPLATE_IDS['武侯'], '南昌科普视频封面': COVER_TEMPLATE_IDS['南昌'],
}


def inspect_template(settings, folder):
    with PhotoCraft(settings.values['engine_path'], folder) as engine:
        opened = engine.call('doc_open', {'path': str(folder / 'template.psd')})
        document = engine.call('doc_inspect')
        engine.call('doc_save', {'path': str(folder / 'preview.png')})
        write_json(folder / 'inspection.json', document)
        template_previews(folder)
        return document, opened.get('warnings', [])
