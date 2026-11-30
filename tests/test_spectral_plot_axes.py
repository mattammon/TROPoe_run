import unittest
import numpy as np
import plotly.graph_objects as go
from spectral_plot_axes import compact_spectrum

class CompactTests(unittest.TestCase):
    def test_gaps_hover_and_undefined_values(self):
        fig=go.Figure(go.Heatmap(x=[100.,110.,120.,130.,140.],y=[1],z=[[1.,np.nan,0.,np.nan,2.]],customdata=[[3,4,5,6,7]],hovertemplate='%{x:.1f} %{customdata}'))
        fig.add_trace(go.Scatter(x=[100.,110.,120.,130.,140.],y=[1,2,3,4,5],hovertemplate='%{x:.2f}'))
        compact_spectrum(fig,[(95.,115.),(135.,145.)])
        np.testing.assert_allclose(fig.data[0].x,[5,15,25])
        self.assertTrue(np.isnan(fig.data[0].z[0,1]))
        self.assertEqual(list(fig.data[0].customdata[0]),[3,4,7])
        self.assertIn(None,fig.data[1].x)
        self.assertIn('%{text}',fig.data[0].hovertemplate)
        self.assertEqual(list(fig.layout.xaxis.range),[0,30])
        self.assertEqual(len(fig.layout.shapes),1)
    def test_two_panels_and_wavelength(self):
        from plotly.subplots import make_subplots
        fig=make_subplots(rows=1,cols=2)
        for c in [1,2]:fig.add_trace(go.Heatmap(x=[500,1000],y=[1],z=[[1,2]]),row=1,col=c)
        compact_spectrum(fig,[(490,510),(990,1010)],axes=('x','x2'))
        self.assertEqual(list(fig.layout.xaxis.range),list(fig.layout.xaxis2.range))
        fig=go.Figure(go.Scatter(x=[500,1000],y=[1,2]))
        compact_spectrum(fig,[(490,510),(990,1010)],wavelength_axis='x2')
        self.assertEqual(len(fig.layout.xaxis.tickvals),len(fig.layout.xaxis2.ticktext))
