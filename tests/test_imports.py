"""Verify all modules import correctly."""


def test_core_os_imports():
    """Test core_os package imports."""
    import core_os
    from core_os import runner, schemas, safety, audit, utils
    assert core_os.__version__ == "0.1.0"


def test_adapters_imports():
    """Test adapters package imports."""
    from adapters import trading
    from adapters.trading import daily_job
    assert daily_job.run_daily_job is not None


def test_domain_imports():
    """Test domain package imports."""
    from domain.trading.journal import Fill
    from domain.trading.journal.models import Fill as FillModel
    assert Fill is FillModel
