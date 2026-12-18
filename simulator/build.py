"""Build offline M6 design demos with the existing pipeline Python environment."""
import base64
import colorsys
from collections import Counter
import json
import sys
from pathlib import Path
import subprocess
from unicodedata import normalize
from urllib.parse import quote

from mutagen.mp3 import MP3

def cover_tint(jpg):
    pixels = subprocess.check_output([
        'ffmpeg','-loglevel','error','-i','pipe:0','-vf','scale=32:32',
        '-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','pipe:1'
    ], input=jpg)
    # Group similar hues, favoring vivid areas over white text and shadows.
    weights = Counter()
    for rgb in zip(*[iter(pixels)]*3):
        hue, light, sat = colorsys.rgb_to_hls(*(v/255 for v in rgb))
        weights[round(hue*24)%24] += sat * (1-abs(2*light-1))
    hue, weight = weights.most_common(1)[0]
    return f'{hue*15} {min(68, round(weight*2))}%'


here = Path(__file__).resolve().parent
library = here.parent / 'library'
sys.path.insert(0, str(here.parent / 'pipeline'))
from artwork import Artwork

art = Artwork(library)
def visual(data):
    jpg = subprocess.check_output(['ffmpeg','-loglevel','error','-i','pipe:0',
          '-vf','scale=232:232','-frames:v','1','-f','image2pipe','-vcodec','mjpeg',
          '-q:v','5','pipe:1'],input=data)
    return dict(tint=cover_tint(jpg),cover='data:image/jpeg;base64,'+base64.b64encode(jpg).decode())

shows = {name: visual(data) for name,data in art.images.get('shows',{}).items()}
portraits = {name: visual(data) for name,data in art.images['artists'].items()}
mixes = {'Disney Princess','Family Dance Party','Kids Party','Stadium Anthems'}
first = ['Disney Princess',"Gabby's Dollhouse Essentials",'Kids Party','Taylor Swift Essentials',
         'KPop Demon Hunters (Soundtrack from the Netflix Film - Deluxe Version)',
         'The Life of a Showgirl','Doozie & The Doozie Dogs','Bedtime Lullabies with Tumble Leaf']
index = json.loads((library/'.library-index.json').read_text())['kidos']
albums = {normalize('NFC',entry['out']): Path(source).parent.name
          for source,entry in index.items()}
groups = []
folders = sorted({f.parent for f in library.glob('*/*/*.mp3')},
                 key=lambda p: (first.index(p.name) if p.name in first else 99,p.name))
for folder in folders:
    tracks = []
    for path in sorted(folder.glob('*.mp3')):
        song = MP3(path)
        if not tracks:
            image = visual(art.collection(folder.relative_to(library)) or song.tags.getall('APIC')[0].data)
        tracks.append([str(song['TIT2']),str(song['TPE1']),round(song.info.length),
                       albums[normalize('NFC',str(path.relative_to(library)))],
                       art.by_track.get(normalize('NFC',str(path.relative_to(library)))),
                       '../library/'+quote(str(path.relative_to(library)))])
    groups.append(dict(name=folder.name,artist=folder.parent.name,
                       mix=folder.name in mixes or folder.name.endswith(' Essentials'),
                       tracks=tracks,**image))

template = (here/'player.html').read_text()
template = template.replace('/*SHOWS*/{}',json.dumps(shows).replace('<',r'\u003c'))
template = template.replace('/*PORTRAITS*/{}',json.dumps(portraits).replace('<',r'\u003c'))
for name in ['M6','inline']:
    if name == 'inline':
        for g in groups:
            for t in g['tracks']:
                t.pop()
    data = json.dumps(groups, ensure_ascii=False, separators=(',',':')).replace('<',r'\u003c')
    (here/(name+'.html')).write_text(template.replace('/*LIBRARY*/[]',data))
print(len(groups),'collections,',sum(len(g['tracks']) for g in groups),'songs')
