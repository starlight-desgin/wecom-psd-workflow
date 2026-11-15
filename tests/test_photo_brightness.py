from PIL import Image
import pytest

from scripts.photo_brightness import brighten_source, brightness_plan, MAX_GAMMA


PHOTO = {'eyes': [40, 40, 80, 52]}


def fixture_image(tmp_path, face, background, mode='RGB'):
    image = Image.new(mode, (120, 160), background)
    image.paste(face, (35, 25, 85, 75))
    target = tmp_path / 'source.png'
    image.save(target)
    return target


def test_backlit_face_is_brightened_despite_white_background(tmp_path):
    source = fixture_image(tmp_path, (90, 80, 70), (250, 250, 250))
    original = source.read_bytes()
    plan = brightness_plan(source, PHOTO)
    assert plan['applied']
    assert 1 < plan['gamma'] <= MAX_GAMMA
    assert source.read_bytes() == original


def test_bright_face_is_not_overexposed_because_of_dark_clothes(tmp_path):
    source = fixture_image(tmp_path, (210, 195, 180), (15, 15, 15))
    plan = brightness_plan(source, PHOTO)
    assert not plan['applied']
    assert plan['gamma'] == 1


def test_dimmer_photo_receives_larger_but_bounded_correction(tmp_path):
    gammas = []
    for level in (0, 70, 140, 160, 200, 255):
        source = fixture_image(tmp_path, (level,) * 3, (220,) * 3)
        gammas.append(brightness_plan(source, PHOTO)['gamma'])
    assert gammas == sorted(gammas, reverse=True)
    assert gammas[0] == MAX_GAMMA
    assert gammas[2] > gammas[3] > gammas[4] == gammas[5] == 1


def test_transparent_face_is_rejected_instead_of_metered_as_black(tmp_path):
    source = fixture_image(tmp_path, (0, 0, 0, 0), (200, 200, 200, 255), 'RGBA')
    with pytest.raises(ValueError, match='有效像素'):
        brightness_plan(source, PHOTO)


def test_explicit_original_brightness_skips_engine_edits(tmp_path):
    class NoEdits:
        def call(self, *args, **kwargs):
            pytest.fail('Original-brightness mode must not export or edit the photo')

        command = call

    plan = brighten_source(NoEdits(), PHOTO, tmp_path / 'unused.png', enabled=False)
    assert not plan['enabled'] and not plan['applied']
    assert not (tmp_path / 'unused.png').exists()


def test_adjustment_error_is_not_silently_ignored(tmp_path):
    source = fixture_image(tmp_path, (80,) * 3, (200,) * 3)

    class FailingEngine:
        def call(self, *args, **kwargs):
            pass  # Source preview already present.

        def command(self, *args, **kwargs):
            raise RuntimeError('PhotoCraft adjustment failed')

    with pytest.raises(RuntimeError, match='adjustment failed'):
        brighten_source(FailingEngine(), PHOTO, source)
