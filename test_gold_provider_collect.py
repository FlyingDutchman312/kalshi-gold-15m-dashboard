import unittest
from unittest.mock import Mock
from gold_provider_collect import collect

class CollectorTests(unittest.TestCase):
    def run_fake(self, rows, duration=90):
        t=[0.]
        emitted=[]
        sampler=Mock(side_effect=rows)
        result=collect(duration,30,emit=emitted.append,clock=lambda:t[0],sleep=lambda x:t.__setitem__(0,t[0]+x),sampler=sampler)
        return result,emitted,sampler
    def test_duration_and_previous(self):
        fresh={"status":"fresh_provider_update","price":3700}
        result,rows,sampler=self.run_fake([fresh,{"status":"duplicate"},fresh])
        self.assertEqual(result,{"status":"duration_completed","samples":3})
        self.assertEqual(len(rows),3)
        self.assertEqual(sampler.call_args_list[1].args[1],fresh)
        self.assertEqual(sampler.call_args_list[2].args[1],fresh)
    def test_stop(self):
        for status in ("http_401","http_403","http_429"):
            result,rows,_=self.run_fake([{"status":status}])
            self.assertEqual(result,{"status":"provider_stop","samples":1})
    def test_bounds(self):
        for d,i in [(29,30),(86401,30),(60,29),(60,301)]:
            with self.assertRaises(ValueError):collect(d,i)
