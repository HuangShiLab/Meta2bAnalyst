"""Tests for plotly_generator.py utility module."""
import numpy as np
import pandas as pd

from app.utils.plotly_generator import (
    create_heatmap_plot,
)


class TestPlotlyGenerator:
    """Test suite for Plotly figure generators."""


    def test_create_heatmap_plot(self):
        matrix = pd.DataFrame(np.random.rand(5, 5))
        fig = create_heatmap_plot(matrix, ["f1", "f2", "f3", "f4", "f5"], ["s1", "s2", "s3", "s4", "s5"])
        assert fig["data"][0]["type"] == "heatmap"


