"""Local cover rendering shared by the Codex robot scripts; no web or AI queue."""
from .layout import LayoutError, fit_cover_title, fit_text, normalize_cover_emphasis, validate_mapping


def validate_cover(mapping, cover, emphasis):
    options = mapping.video_cover
    doctors = options.doctors_for(cover['template']) if options else []
    doctor = next((d for d in doctors if d.name == cover['doctor']), None)
    if not doctor:
        raise ValueError('该院区的模板中没有该医生，请核对姓名和院区。')
    if not isinstance(emphasis, list) or not 1 <= len(emphasis) <= 2 or any(not isinstance(p, str) or len(p) > 60 for p in emphasis):
        raise ValueError('科普标题需要指定 1～2 个原文黄色强调短语。')
    return doctor, normalize_cover_emphasis(cover['title'], emphasis)


class CoverRenderer:
    def __init__(self, engine, mapping, input_psd, cover, emphasis):
        options = mapping.video_cover
        doctor, emphasis = validate_cover(mapping, cover, emphasis)
        self.doctor_layer_id = doctor.layer_id
        self.document_index = engine.call('doc_open', {'path': str(input_psd)})['index']
        validate_mapping(mapping, engine.call('doc_inspect'))
        steps = [{'id': 'layer.setProps', 'params': {'layer': options.doctor_group_id, 'visible': True}}]
        steps += [{'id': 'layer.setProps', 'params': {'layer': d.layer_id, 'visible': d.layer_id == doctor.layer_id}}
                  for d in options.doctors]
        result = engine.call('command_batch', {'steps': steps, 'stop_on_error': True})
        if result.get('failed') or result.get('completed') != len(steps):
            raise LayoutError('PhotoCraft 医生图层切换失败。')
        fields = {field.key: field for field in mapping.texts}
        self.values = {}
        for key, value in ((options.title_field, cover['title']), (options.doctor_field, cover['doctor']),
                           (options.affiliation_field, cover['affiliation'])):
            field = fields[key]
            result = fit_cover_title(engine, field, value, emphasis) if key == options.title_field else fit_text(engine, field, value)
            engine.command('layer.setProps', layer=field.layer_id, name='PSD_STUDIO::' + key)
            self.values[key] = result['text']
