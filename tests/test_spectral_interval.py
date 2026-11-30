import unittest
import numpy as np
import pandas as pd
from test_spectral_debug import fixture
import spectral_debug as d

class IntervalTests(unittest.TestCase):
    def test_exact_bounds_and_closure(self):
        raw,meta,_=fixture();a=d.analyze(raw,meta)
        layer,profiles=d.interval_influence(a,'T',0.,2.,2000.5,2010.)
        obs=np.array([1,2]);w=d.feature_weights(meta['z'],8,'T',0.,2.)
        self.assertEqual(layer['elements'],2)
        self.assertAlmostEqual(layer['signed_contribution'],(w@a['contributions'])[obs].sum())
        self.assertAlmostEqual(layer['absolute_contribution'],np.abs((w@a['contributions'])[obs]).sum())
        self.assertAlmostEqual(layer['dfs'],sum(p['dfs'] for p in profiles))
        with self.assertRaisesRegex(ValueError,'No observed'):
            d.interval_influence(a,'T',0.,2.,2100.,2200.)
    def test_shared_cases(self):
        f=pd.DataFrame({'case_id':['a','b','a','c'],'model':['A','A','B','B']})
        l,p=d.shared_interval_cases(f,f,['A','B'])
        self.assertEqual(set(l.case_id),{'a'});self.assertEqual(len(p),2)
        l,p=d.shared_interval_cases(f,f,['A','C']);self.assertTrue(l.empty)
