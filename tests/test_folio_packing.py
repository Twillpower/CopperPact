from copy import deepcopy
from unittest import TestCase

from copperpact.folio import prepare
from copperpact.folio_layout import layout
from tests.test_folio_layout import _pairs


def sheet(sizes):
    job = prepare(*_pairs([("K", "L")]*sum(sizes)))
    groups = job["pages"][0]["groups"]
    units = groups.pop()["units"]
    for i, count in enumerate(sizes):
        groups.append(dict(title=f"Zone {i}", units=units[:count]))
        units = units[count:]
    return job


class CompactFrames(TestCase):
    def test_sparse_frame_tracks_content(self):
        job = sheet([1,4,1])
        original = deepcopy(job)
        page = layout(job)[0]
        self.assertEqual(job, original)
        frames = page["frames"]
        self.assertEqual(frames[0][1],frames[1][1])
        self.assertLess(frames[0][3],frames[1][3])
        self.assertEqual(frames[0][2:],frames[2][2:])
        self.assertLess(frames[0][2],200)
        self.assertLess(frames[0][3],140)
        self.assertEqual(len(page["rails"]),6)

    def test_variable_rows_and_rails(self):
        for sizes in ([2],[3,4,5,2,1],[2,1,1,2,2,1,1,1,1,1]):
            job = sheet(sizes)
            page = layout(job)[0]
            frames = page["frames"]
            self.assertEqual(len(sizes),len(frames))
            at = 0
            for i,(x,y,w,h) in enumerate(frames):
                for a,b,u,v in frames[:i]:
                    self.assertTrue(x+w+10<=a or a+u+10<=x or y+10<=b-v or b+10<=y-h)
                for c in page["units"][at:at+sizes[i]]:
                    px,py = c["at"]
                    l,b,r,t = c["bounds"]
                    self.assertTrue(x+10<=px+l<px+r<=x+w-10)
                    self.assertTrue(y-h+10<=py+b<py+t<=y-30)
                at += sizes[i]
            self.assertEqual(at,len(page["units"]))

    def test_caption_cannot_overflow(self):
        job = sheet([1,1])
        title = job["pages"][0]["groups"][1]
        title["title"]="电源完整性和稳态噪声独立核查"
        [page] = layout(job)
        self.assertGreater(page["frames"][1][2],page["frames"][0][2])
        title["title"] *= 10
        with self.assertRaisesRegex(ValueError,"标题"):
            layout(job)
