import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from domain import allowed,path_allowed


class LayoutDomainTests(unittest.TestCase):
    def setUp(self):
        self.domain={'polygon_xy':[[0,0],[5,0],[5,2],[2,2],[2,5],[0,5]],'height_range_m':[.3,3],'boundary_margin_m':.3}
    def test_exterior_and_boundary_margin_rejected(self):
        self.assertFalse(allowed([-.1,1,1],self.domain))
        self.assertFalse(allowed([.2,1,1],self.domain))
        self.assertTrue(allowed([1,1,1],self.domain))
    def test_path_cannot_cut_through_concave_exterior(self):
        self.assertTrue(allowed([1,4,1],self.domain));self.assertTrue(allowed([4,1,1],self.domain))
        self.assertFalse(path_allowed([[1,4,1],[4,1,1]],self.domain))
        self.assertTrue(path_allowed([[1,4,1],[1,1,1],[4,1,1]],self.domain))


if __name__=='__main__':unittest.main()
