import warnings

import pytest
from PIL import Image

from scripts.wecom_verify_images import verify


@pytest.mark.parametrize('format', ['JPEG', 'PNG'])
def test_valid_images_still_decode(tmp_path, format):
    photo = tmp_path / 'photo.jpg'
    Image.new('RGB', (32, 48), 'red').save(photo, format=format)
    verify([photo])


def test_jpeg_with_mpo_metadata_accepts_primary_photo(tmp_path):
    photo = tmp_path / 'phone-photo.jpg'
    Image.new('RGB', (32, 48), 'red').save(
        photo, format='MPO', save_all=True,
        append_images=[Image.new('RGB', (16, 24), 'blue')])
    with Image.open(photo) as image:
        assert image.format == 'MPO'
        assert image.n_frames == 2
    verify([photo])


def test_corrupt_jpeg_still_rejected(tmp_path):
    photo = tmp_path / 'broken.jpg'
    photo.write_bytes(b'\xff\xd8\xff\x00')
    with pytest.raises((ValueError, OSError)):
        verify([photo])


def test_unsupported_image_still_rejected(tmp_path):
    photo = tmp_path / 'disguised.jpg'
    Image.new('RGB', (32, 48)).save(photo, format='GIF')
    with pytest.raises(ValueError, match='invalid image'):
        verify([photo])


def test_source_and_oriented_dimensions_are_available_without_another_decode(tmp_path):
    file = tmp_path/'rotated.jpg'
    image = Image.new('RGB', (48, 32))
    exif = image.getexif()
    exif[274] = 6
    image.save(file, exif=exif)
    assert verify([file]) == [{'size': [48, 32], 'orientation': 6, 'uprightSize': [32, 48]}]


def test_pixel_limit_still_enforced(tmp_path, monkeypatch):
    photo = tmp_path / 'photo.png'
    Image.new('RGB', (32, 48)).save(photo)
    monkeypatch.setattr(Image, 'MAX_IMAGE_PIXELS', 1000)
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        with pytest.raises(Image.DecompressionBombWarning):
            verify([photo])
