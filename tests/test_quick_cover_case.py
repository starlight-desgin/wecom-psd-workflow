from scripts.quick_cover_case import output_paths


def test_cover_export_does_not_overwrite_either_version(tmp_path):
    (tmp_path / '武侯_王娟_标题.psd').write_bytes(b'existing')
    jpg, psd = output_paths(tmp_path, '武侯', '王娟', '标题')
    assert jpg.name == '武侯_王娟_标题_2.jpg'
    assert psd.name == '武侯_王娟_标题_2.psd'
    assert (tmp_path / '武侯_王娟_标题.psd').read_bytes() == b'existing'
