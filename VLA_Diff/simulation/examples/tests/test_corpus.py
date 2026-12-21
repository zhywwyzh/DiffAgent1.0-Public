import importlib.util
from pathlib import Path
import unittest

p=Path(__file__).resolve().parents[1]/'corpus.py'
spec=importlib.util.spec_from_file_location('example_corpus',p);c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)


class IndependentScoringTests(unittest.TestCase):
    def setUp(self):
        self.case={'category':'navigation','start':{'position':{'x':0,'y':0,'z':1},'yaw_deg':0}}
        self.gt={'standoff_m':1.,'standoff_tolerance_m':.35,'grounding_tolerance_m':.35,'height_range_m':[.22,2.]}
        self.rows=[dict(stamp=0,x=0,y=0,z=1,qx=0,qy=0,qz=0,qw=1),dict(stamp=1,x=0,y=0,z=1,qx=0,qy=0,qz=0,qw=1)]
        self.rows.insert(1,{**self.rows[0],'stamp':.5})
        self.audit={'collision_free':True,'target_distance_3d':1.,'grounding_min_distance':0.}
    def test_wrong_object_fails_even_when_model_claims_completion(self):
        self.audit['grounding_min_distance']=2.
        result=c.score(self.case,self.gt,{'request_completed':True},self.rows,self.audit)
        self.assertFalse(result['success']);self.assertIn('grounded_correct_object',result['failed_checks'])
    def test_collision_fails_even_with_correct_goal(self):
        self.audit['collision_free']=False
        self.assertFalse(c.score(self.case,self.gt,{'request_completed':True},self.rows,self.audit)['success'])
    def test_successful_http_answer_is_not_correct_qa(self):
        self.case['category']='qa';self.gt={'accepted_answers':['蓝色']}
        result=c.score(self.case,self.gt,{'request_completed':True,'answer':'红色'},self.rows,self.audit)
        self.assertFalse(result['success']);self.assertIn('correct_answer',result['failed_checks'])
    def test_correct_closed_qa_ignores_punctuation(self):
        self.case['category']='qa';self.gt={'accepted_answers':['蓝色']}
        self.assertTrue(c.score(self.case,self.gt,{'request_completed':True,'answer':'蓝色。'},self.rows,self.audit)['success'])
    def test_optional_color_suffix_keeps_color_distinctions(self):
        self.assertEqual(c.normalize_answer('深灰'),c.normalize_answer('深灰色。'))
        self.assertEqual(c.normalize_answer('银灰'),c.normalize_answer('银灰色'))
        self.assertEqual(c.normalize_answer('藏青'),c.normalize_answer('藏青色'))
        self.assertNotEqual(c.normalize_answer('深灰'),c.normalize_answer('浅灰色'))
        self.assertNotEqual(c.normalize_answer('蓝色'),c.normalize_answer('不是蓝色'))
    def test_wrong_start_cannot_pass(self):
        self.case['start']['position']['x']=5
        self.assertFalse(c.score(self.case,self.gt,{'request_completed':True},self.rows,self.audit)['success'])
    def test_oscillation_is_not_a_settled_stop(self):
        self.rows[1]['x']=1
        result=c.score(self.case,self.gt,{'request_completed':True},self.rows,self.audit)
        self.assertIn('settled',result['failed_checks'])
    def test_actual_trajectory_cannot_leave_the_reviewed_layout(self):
        self.rows[1]['x']=2
        domain={'polygon_xy':[[-1,-1],[1,-1],[1,1],[-1,1]],'height_range_m':[.3,2],'boundary_margin_m':.3}
        result=c.score(self.case,self.gt,{'request_completed':True},self.rows,self.audit,domain)
        self.assertIn('within_reviewed_layout',result['failed_checks'])
    def test_reference_does_not_invent_diagonal_edges(self):
        probe={'width':2,'step':1,'nodes':[{'edges':0},{'edges':0},{'edges':0},{'edges':0}]}
        distance,following=c.reference_routes(probe,[3]);self.assertNotIn(0,distance)
    def test_wrapped_yaw_distance(self):
        self.assertAlmostEqual(c.angle_error(179,-179),2)


if __name__=='__main__':unittest.main()
