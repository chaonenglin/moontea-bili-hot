"""Exercise the chart builder and the actual generated files offline."""
import json
from pathlib import Path
import sys
import unittest
import io
import hashlib
from PIL import Image, ImageStat
HERE=Path(__file__).resolve().parent
REPO=HERE.parent
sys.path.insert(0,str(REPO))
from scripts import build_static_hot as chart


def item(rank):
    return {"bvid":f"BV1{rank:09d}","title":f"clip {rank}","rank":0}

class Pagination(unittest.IsolatedAsyncioTestCase):
    async def test_order(self):
        pages=[]
        async def fetch(p):
            pages.append(p)
            return [item(n) for n in range((p-1)*20+1,p*20+1)]
        items=await chart.popular(fetch,60)
        self.assertEqual(pages,[1,2,3])
        self.assertEqual([r['bvid'] for r in items],[item(i)['bvid'] for i in range(1,61)])

    async def test_overlap_and_invalid(self):
        pages=[]
        async def fetch(p):
            pages.append(p)
            return [dict(item(1),bvid='http://invalid.test/'),dict(item(100),title="  ")]+[item(n) for n in range((p-1)*18+1,(p-1)*18+21)]
        items=await chart.popular(fetch,60)
        self.assertEqual(pages,[1,2,3,4])
        self.assertEqual([r['rank'] for r in items],list(range(1,61)))
        self.assertEqual([r['bvid'] for r in items],[item(i)['bvid'] for i in range(1,61)])

    async def test_repeating_or_short_page(self):
        async def fetch(p):return [item(n) for n in range(20)]
        with self.assertRaises(RuntimeError):await chart.popular(fetch,60)
        with self.assertRaises(ValueError):await chart.popular(fetch,61)

    async def test_network_error(self):
        async def fetch(p):
            if p==2:raise RuntimeError('No network')
            return [item(n) for n in range(20)]
        with self.assertRaises(RuntimeError):await chart.popular(fetch,60)

    async def test_missing_feed(self):
        async def fetch(p):return []
        with self.assertRaises(RuntimeError):await chart.popular(fetch,60)


def verify(folder):
    ids=[]
    pics=[]
    stamps=[]
    details={}
    for suffix,layout,count in [('',chart.LEGACY,12),('60',chart.LARGE,60)]:
        data=(folder/'api'/f'hot{suffix}.json').read_bytes()
        sheet=(folder/'hot'/f'sheet{suffix}.jpg').read_bytes()
        pack=json.loads(data)
        items=pack['items']
        cols,rows,w,h=layout
        assert [pack[k] for k in ('columns','rows','tile_width','tile_height')]==list(layout)
        assert pack['ok'] and pack['source']=='bilibili/popular'
        assert pack['count']==len(items)==count and len(data)<100000
        assert [it['rank'] for it in items]==list(range(1,count+1))
        keys=[it['bvid'] for it in items]
        assert len(set(keys))==count
        assert all(it['title'] and 'pic' not in it and 'url' not in it for it in items)
        ids.append(keys)
        stamps.append(pack['updated_at_ms'])
        with Image.open(io.BytesIO(sheet)) as image:
            image.load()
            assert image.format=='JPEG' and image.size==(w*cols,h*rows) and max(image.size)<=2048
            thumbs=[]
            for n in range(count):
                x=n%cols*w
                y=n//cols*h
                tile=image.crop((x,y,x+w,y+h)).resize((80,45))
                # Exclude the corner label from cover checks.
                sample=tile.crop((16,7,78,43))
                thumbs.append(sample)
            present=sum(max(ImageStat.Stat(t).stddev)>1.0 for t in thumbs)
            assert present>=count*.9
            pics.append(thumbs)
        details[suffix or '12']=dict(count=count,distinct=len(set(keys)),covers=present,imagesize=[cols*w,rows*h],ids=keys,jsonBytes=len(data),imageBytes=len(sheet),jsonSha=hashlib.sha256(data).hexdigest(),imageSha=hashlib.sha256(sheet).hexdigest())
    assert ids[1][:12]==ids[0] and stamps[1]==stamps[0]
    from PIL import ImageChops
    delta=max(max(ImageStat.Stat(ImageChops.difference(p,q)).mean) for p,q in zip(*pics))
    assert delta<10,delta
    return dict(checked=True,stamp=stamps[1],sameFirst12=True,meanPixelError=round(delta,2),feeds=details)

if __name__=='__main__':
    if len(sys.argv)>1:
        folder=Path(sys.argv[1])
        stats=verify(folder)
        if len(sys.argv)>2:Path(sys.argv[2]).write_text(json.dumps(stats,indent=2),encoding='utf8')
        for name,group in stats['feeds'].items():
            print(name,{k:v for k,v in group.items() if k not in ('ids','imageSha','jsonSha')})
        print('First 12 ranks and timestamp match. Maximum mean cover error:',stats['meanPixelError'])
    else:unittest.main()
