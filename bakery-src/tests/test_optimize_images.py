import hashlib
import json

import pytest
from lxml import etree
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from bakery_scripts import optimize_images as optimize_images_module
from bakery_scripts.optimize_images import (
    ImageOptimizationError,
    _resource_name_from_src,
    optimize_images,
)


XHTML_NS = {'x': 'http://www.w3.org/1999/xhtml'}


def make_ancillary(tmp_path):
    ancillary_dir = tmp_path / 'ancillary'
    resources_dir = ancillary_dir / 'resources'
    resources_dir.mkdir(parents=True)

    old_sha1 = 'a' * 40
    image_path = resources_dir / old_sha1
    image = Image.new('RGB', (100, 100), (255, 0, 0))
    png_info = PngInfo()
    png_info.add_text('padding', 'x' * 5000)
    image.save(image_path, format='PNG', pnginfo=png_info)

    metadata = {
        'original_name': 'image.png',
        'mime_type': 'image/png',
        's3_md5': '"old-md5"',
        'sha1': old_sha1,
        'width': 100,
        'height': 100,
    }
    (resources_dir / f'{old_sha1}.json').write_text(json.dumps(metadata))

    index_path = ancillary_dir / 'index.html'
    index_path.write_text(
        '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
        f'<img src="./resources/{old_sha1}" data-media-type="image/png"/>'
        '</body></html>'
    )
    return ancillary_dir, index_path, image_path


def image_reference(index_path):
    tree = etree.parse(str(index_path))
    return tree.xpath('//x:img', namespaces=XHTML_NS)[0]


def test_optimize_images_replaces_oversized_png_and_updates_metadata(tmp_path):
    _, index_path, old_image_path = make_ancillary(tmp_path)

    replaced = optimize_images(index_path, max_size=1000)

    assert replaced == 1
    image = image_reference(index_path)
    new_sha1 = image.get('src').split('/')[-1]
    new_image_path = index_path.parent / 'resources' / new_sha1
    new_metadata_path = new_image_path.with_name(f'{new_sha1}.json')

    assert new_sha1 != old_image_path.name
    assert new_image_path.is_file()
    assert new_image_path.stat().st_size <= 1000
    assert not old_image_path.exists()
    assert not old_image_path.with_name(f'{old_image_path.name}.json').exists()
    assert image.get('data-media-type') == 'image/webp'

    metadata = json.loads(new_metadata_path.read_text())
    assert metadata['mime_type'] == 'image/webp'
    assert metadata['sha1'] == new_sha1
    assert metadata['width'] == 100
    assert metadata['height'] == 100
    assert metadata['s3_md5'].startswith('"')
    assert hashlib.sha1(new_image_path.read_bytes()).hexdigest() == new_sha1


def test_optimize_images_errors_without_modifying_files_when_limit_remains_exceeded(
    tmp_path,
):
    _, index_path, old_image_path = make_ancillary(tmp_path)
    original_index = index_path.read_text()

    with pytest.raises(ImageOptimizationError, match='too large'):
        optimize_images(index_path, max_size=10)

    assert old_image_path.exists()
    assert index_path.read_text() == original_index
    assert list(old_image_path.parent.glob('.*.optimized.*')) == []


def test_optimize_images_warns_and_keeps_smaller_result_when_limit_is_exceeded(
    tmp_path, capsys
):
    _, index_path, old_image_path = make_ancillary(tmp_path)

    optimize_images(index_path, max_size=10, on_exceed='warn')

    assert 'Optimized image is too large' in capsys.readouterr().err
    assert not old_image_path.exists()
    assert image_reference(index_path).get('data-media-type') == 'image/webp'


def test_optimize_images_can_keep_original(tmp_path):
    _, index_path, old_image_path = make_ancillary(tmp_path)

    optimize_images(index_path, max_size=1000, keep_original=True)

    assert old_image_path.exists()
    assert image_reference(index_path).get('src').split('/')[-1] != old_image_path.name


def test_optimize_images_ignores_images_at_or_below_limit(tmp_path):
    _, index_path, old_image_path = make_ancillary(tmp_path)
    max_size = old_image_path.stat().st_size

    assert optimize_images(index_path, max_size=max_size) == 0
    assert old_image_path.exists()
    assert image_reference(index_path).get('src').split('/')[-1] == old_image_path.name


def add_image(resources_dir, sha1, mime_type='image/png', **metadata):
    image = Image.new('RGB', (100, 100), (0, 0, 255))
    png_info = PngInfo()
    png_info.add_text('padding', 'y' * 5000)
    image.save(resources_dir / sha1, format='PNG', pnginfo=png_info)
    metadata = {'mime_type': mime_type, 'sha1': sha1, **metadata}
    (resources_dir / f'{sha1}.json').write_text(json.dumps(metadata))
    return resources_dir / sha1


def write_index(index_path, srcs):
    imgs = ''.join(f'<img src="{src}"/>' for src in srcs)
    index_path.write_text(
        f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{imgs}</body></html>'
    )


def temporary_files(ancillary_dir):
    return list(ancillary_dir.rglob('.*.optimized*'))


@pytest.mark.parametrize('src, expected', [
    ('./resources/abc', 'abc'),
    ('resources/abc', 'abc'),
    ('./resources/sub/abc', None),
    ('./resources/', None),
    ('https://example.com/abc', None),
])
def test_resource_name_from_src(src, expected):
    assert _resource_name_from_src(src) == expected


@pytest.mark.parametrize('kwargs, error, match', [
    ({'max_size': 0}, ValueError, 'max_size'),
    ({'target_format': 'avif'}, ValueError, 'Unsupported target format'),
    ({'on_exceed': 'ignore'}, ValueError, 'Unsupported on_exceed'),
])
def test_optimize_images_rejects_invalid_arguments(tmp_path, kwargs, error, match):
    _, index_path, _ = make_ancillary(tmp_path)

    with pytest.raises(error, match=match):
        optimize_images(index_path, **kwargs)


def test_optimize_images_requires_resources_directory(tmp_path):
    index_path = tmp_path / 'index.html'
    write_index(index_path, [])

    with pytest.raises(ImageOptimizationError, match='Resources directory'):
        optimize_images(index_path)


def test_optimize_images_requires_webp_support(tmp_path, monkeypatch):
    _, index_path, _ = make_ancillary(tmp_path)
    monkeypatch.setattr(optimize_images_module.features, 'check', lambda _: False)

    with pytest.raises(ImageOptimizationError, match='WebP'):
        optimize_images(index_path)


def test_optimize_images_errors_when_referenced_image_is_missing(tmp_path):
    ancillary_dir, index_path, _ = make_ancillary(tmp_path)
    write_index(index_path, ['./resources/missing'])

    with pytest.raises(ImageOptimizationError, match='does not exist'):
        optimize_images(index_path, max_size=1000)


def test_optimize_images_cleans_up_when_a_later_image_fails(tmp_path):
    # The first image becomes a candidate before the second one fails
    ancillary_dir, index_path, old_image_path = make_ancillary(tmp_path)
    second = add_image(old_image_path.parent, 'b' * 40)
    second.with_name(f'{second.name}.json').unlink()
    write_index(index_path, [
        f'./resources/{old_image_path.name}', f'./resources/{second.name}',
    ])
    original_index = index_path.read_text()

    with pytest.raises(ImageOptimizationError, match='No metadata file'):
        optimize_images(index_path, max_size=1000)

    assert old_image_path.exists()
    assert index_path.read_text() == original_index
    assert temporary_files(ancillary_dir) == []


def test_optimize_images_skips_unsupported_types(tmp_path):
    ancillary_dir, index_path, old_image_path = make_ancillary(tmp_path)
    gif = add_image(old_image_path.parent, 'c' * 40, mime_type='image/gif')
    write_index(index_path, [f'./resources/{gif.name}'])

    assert optimize_images(index_path, max_size=1000) == 0
    assert gif.exists()


def test_optimize_images_reads_size_from_image_and_leaves_other_imgs(tmp_path):
    ancillary_dir, index_path, old_image_path = make_ancillary(tmp_path)
    # No width/height in its metadata, so they are read from the image
    sized = add_image(old_image_path.parent, 'd' * 40)
    external = 'https://example.com/image.png'
    write_index(index_path, [f'./resources/{sized.name}', external])

    assert optimize_images(index_path, max_size=1000) == 1

    srcs = etree.parse(str(index_path)).xpath('//x:img/@src', namespaces=XHTML_NS)
    assert srcs[1] == external
    new_sha1 = srcs[0].split('/')[-1]
    metadata_path = index_path.parent / 'resources' / f'{new_sha1}.json'
    metadata = json.loads(metadata_path.read_text())
    assert (metadata['width'], metadata['height']) == (100, 100)
    assert metadata['original_name'] == sized.name


def test_optimize_images_errors_when_conversion_fails(tmp_path, monkeypatch):
    ancillary_dir, index_path, old_image_path = make_ancillary(tmp_path)

    def fail_save(*args, **kwargs):
        raise OSError('boom')

    monkeypatch.setattr(Image.Image, 'save', fail_save)

    with pytest.raises(ImageOptimizationError, match='Could not convert'):
        optimize_images(index_path, max_size=1000)

    assert old_image_path.exists()
    assert temporary_files(ancillary_dir) == []


def test_optimize_images_errors_when_sha1_is_unchanged(tmp_path, monkeypatch):
    ancillary_dir, index_path, old_image_path = make_ancillary(tmp_path)
    monkeypatch.setattr(
        optimize_images_module,
        'get_checksums',
        lambda _: (old_image_path.name, '"md5"'),
    )

    with pytest.raises(ImageOptimizationError, match='same SHA-1'):
        optimize_images(index_path, max_size=1000)

    assert temporary_files(ancillary_dir) == []


def test_optimize_images_keeps_original_when_result_is_not_smaller(
    tmp_path, monkeypatch, capsys
):
    ancillary_dir, index_path, old_image_path = make_ancillary(tmp_path)
    original_candidate = optimize_images_module._candidate_for_image

    def not_smaller(*args, **kwargs):
        candidate = original_candidate(*args, **kwargs)
        candidate['optimized_size'] = candidate['source_size']
        return candidate

    monkeypatch.setattr(optimize_images_module, '_candidate_for_image', not_smaller)

    assert optimize_images(index_path, max_size=1000, on_exceed='warn') == 0
    assert 'not smaller' in capsys.readouterr().err
    assert old_image_path.exists()
    assert temporary_files(ancillary_dir) == []


def test_optimize_images_cleans_up_when_index_update_fails(tmp_path, monkeypatch):
    ancillary_dir, index_path, old_image_path = make_ancillary(tmp_path)

    def fail_update(*args, **kwargs):
        raise RuntimeError('boom')

    monkeypatch.setattr(optimize_images_module, '_update_index', fail_update)

    with pytest.raises(RuntimeError, match='boom'):
        optimize_images(index_path, max_size=1000)

    assert old_image_path.exists()
    assert temporary_files(ancillary_dir) == []


def test_optimize_images_cleans_up_when_replacing_files_fails(
    tmp_path, monkeypatch
):
    ancillary_dir, index_path, old_image_path = make_ancillary(tmp_path)
    original_index = index_path.read_text()

    def fail_write(*args, **kwargs):
        raise OSError('boom')

    monkeypatch.setattr(optimize_images_module, '_write_metadata', fail_write)

    with pytest.raises(OSError, match='boom'):
        optimize_images(index_path, max_size=1000)

    assert old_image_path.exists()
    assert index_path.read_text() == original_index
    assert temporary_files(ancillary_dir) == []
