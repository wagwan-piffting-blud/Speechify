import json,sys
from pathlib import Path
from faster_whisper import WhisperModel
m=WhisperModel('medium.en',device='cpu',compute_type='int8')
for w in sys.argv[1:]:
    p=Path(w); segs,_=m.transcribe(str(p),word_timestamps=True,
                                   vad_filter=False,beam_size=5)
    o=[{'word':x.word.strip().strip(',.'),'start':x.start,'end':x.end}
       for s in segs for x in (s.words or [])]
    p.with_suffix('.words.json').write_text(json.dumps(o))
