"""Private, persistent artwork choices. Never edit the source MP3s."""
import json
from pathlib import Path
import subprocess
from unicodedata import normalize


class Artwork:
    def __init__(self, library):
        root = (Path(library) / '.artwork').resolve()
        manifest = root / 'overrides.json'
        self.images = {'artists': {}, 'collections': {}}
        rules = json.loads(manifest.read_text()) if manifest.exists() else {}
        shows = root / 'shows.json'
        self.shows = json.loads(shows.read_text()) if shows.exists() else {}
        self.by_track = {}
        if self.shows:
            index = json.loads((root.parent / '.library-index.json').read_text())['kidos']
            outputs = {normalize('NFC', k): normalize('NFC', v['out']) for k,v in index.items()}
            for name, show in self.shows.items():
                for source in show['sources']:
                    output = outputs.get(normalize('NFC', source))
                    if output:
                        if output in self.by_track:
                            raise ValueError(f'Duplicate show assignment for {output}')
                        self.by_track[output] = name
            self.images['shows'] = {}
            rules['shows'] = {name: show['image'] for name, show in self.shows.items()}
        for kind, choices in rules.items():
            if kind not in self.images:
                raise ValueError(f'Unknown artwork section {kind}')
            for key, name in choices.items():
                source = (root / name).resolve()
                if not source.is_relative_to(root) or not source.is_file():
                    raise ValueError(f'Missing or invalid artwork for {key}: {name}')
                # Validate every override before starting any device writes.
                crop = 'crop=500:500'
                if kind == 'shows' and self.shows[key].get('align') == 'top':
                    crop += ':(iw-500)/2:0'
                jpg = subprocess.check_output([
                    'ffmpeg', '-nostdin', '-loglevel', 'error', '-i', str(source),
                    '-vf', 'scale=500:500:force_original_aspect_ratio=increase,' + crop,
                    '-frames:v', '1', '-f', 'image2pipe', '-vcodec', 'mjpeg', '-q:v', '3', 'pipe:1'])
                if not jpg.startswith(b'\xff\xd8'):
                    raise ValueError(f'Invalid artwork for {key}')
                self.images[kind][normalize('NFC', key)] = jpg

    def track(self, path):
        show = self.by_track.get(normalize('NFC', str(path)))
        return self.images['shows'][show] if show else self.collection(Path(path).parent)

    def collection(self, folder):
        return self.images['collections'].get(normalize('NFC', str(folder)))


def device_copy(source, target, jpg):
    import shutil
    from mutagen.id3 import APIC, ID3

    shutil.copyfile(source, target)
    tags = ID3(target)
    tags.delall('APIC')
    tags.add(APIC(encoding=0, mime='image/jpeg', type=3, desc='Album cover', data=jpg))
    tags.save(target, v2_version=3, padding=lambda _: 0)
    # Removing a rule must trip the ordinary size-only sync next time.
    if target.stat().st_size == Path(source).stat().st_size:
        tags.save(target, v2_version=3, padding=lambda _: 1)
