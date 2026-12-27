"""Tests for data_processor.py."""
import numpy as np
import pytest

from app.services.data_processor import DataProcessor, filter_data, log_transform, normalize_data


class TestRarefy:
    """Test rarefaction."""

    def test_rarefy(self, sample_feature_table):
        processor = DataProcessor()
        # Ensure all samples have sufficient depth
        df = sample_feature_table.copy()
        df = df + 10
        rarefied = processor.rarefy(df, depth=50)
        assert rarefied.shape == df.shape
        assert (rarefied.sum(axis=0) == 50).all()

    def test_rarefy_auto_depth(self, sample_feature_table):
        processor = DataProcessor()
        df = sample_feature_table.copy() + 10
        rarefied = processor.rarefy(df)
        assert rarefied.shape == df.shape

    def test_rarefy_insufficient_depth(self, sample_feature_table):
        processor = DataProcessor()
        with pytest.raises(ValueError, match="insufficient depth"):
            processor.rarefy(sample_feature_table, depth=1000000)


class TestNormalization:
    """Test normalization methods."""

    def test_normalize_tss(self, sample_feature_table):
        processor = DataProcessor()
        normalized = processor.normalize_tss(sample_feature_table)
        col_sums = normalized.sum(axis=0)
        np.testing.assert_array_almost_equal(col_sums.values, np.ones(len(col_sums)), decimal=5)

    def test_normalize_css(self, sample_feature_table):
        processor = DataProcessor()
        normalized = processor.normalize_css(sample_feature_table)
        assert normalized.shape == sample_feature_table.shape

    def test_normalize_uq(self, sample_feature_table):
        processor = DataProcessor()
        normalized = processor.normalize_uq(sample_feature_table)
        assert normalized.shape == sample_feature_table.shape

    def test_transform_clr(self, sample_feature_table):
        processor = DataProcessor()
        transformed = processor.transform_clr(sample_feature_table + 1)
        assert transformed.shape == sample_feature_table.shape

    def test_transform_rle(self, sample_feature_table):
        processor = DataProcessor()
        transformed = processor.transform_rle(sample_feature_table + 1)
        assert transformed.shape == sample_feature_table.shape

    def test_transform_tmm(self, sample_feature_table):
        processor = DataProcessor()
        transformed = processor.transform_tmm(sample_feature_table + 1)
        assert transformed.shape == sample_feature_table.shape


class TestConvenienceFunctions:
    """Test module-level convenience functions."""

    def test_filter_data(self, sample_feature_table):
        filtered = filter_data(
            sample_feature_table,
            min_samples=2,
            min_abundance=0.0,
            max_features=10,
        )
        assert len(filtered) <= 10

    def test_log_transform(self, sample_feature_table):
        transformed = log_transform(sample_feature_table + 1, method="log10")
        assert transformed.shape == sample_feature_table.shape

    def test_normalize_data_relative(self, sample_feature_table):
        normalized = normalize_data(sample_feature_table, method="relative")
        assert normalized.shape == sample_feature_table.shape

    def test_normalize_data_css(self, sample_feature_table):
        normalized = normalize_data(sample_feature_table, method="css")
        assert normalized.shape == sample_feature_table.shape

    def test_normalize_data_clr(self, sample_feature_table):
        normalized = normalize_data(sample_feature_table + 1, method="clr")
        assert normalized.shape == sample_feature_table.shape

    def test_normalize_data_invalid(self, sample_feature_table):
        with pytest.raises(ValueError, match="Unknown normalization method"):
            normalize_data(sample_feature_table, method="invalid")
