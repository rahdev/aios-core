"""Tests for aios.state — sqlite_store and checkpoints."""

from pathlib import Path

from aios.state.sqlite_store import Base, make_engine, make_session_factory, create_all_tables
from aios.state.checkpoints import CheckpointStore
from sqlalchemy import Column, Integer, String


class SampleModel(Base):
    __tablename__ = "sample"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)


class TestSQLiteStore:
    def test_create_all_tables(self, tmp_path):
        engine = make_engine(f"sqlite:///{tmp_path}/test.db")
        create_all_tables(engine)
        from sqlalchemy import inspect
        inspector = inspect(engine)
        assert "sample" in inspector.get_table_names()

    def test_insert_and_query(self, tmp_path):
        engine = make_engine(f"sqlite:///{tmp_path}/test.db")
        create_all_tables(engine)
        session = make_session_factory(engine)()
        session.add(SampleModel(name="hello"))
        session.commit()
        result = session.query(SampleModel).first()
        assert result.name == "hello"
        session.close()


class TestCheckpointStore:
    def test_not_done_initially(self, tmp_path):
        store = CheckpointStore(tmp_path / "cp.json")
        assert not store.is_done("ingest")

    def test_mark_and_check(self, tmp_path):
        path = tmp_path / "cp.json"
        store = CheckpointStore(path)
        store.mark_done("ingest", {"rows": 42})
        assert store.is_done("ingest")
        assert store.get_data("ingest") == {"rows": 42}

    def test_persists_across_instances(self, tmp_path):
        path = tmp_path / "cp.json"
        CheckpointStore(path).mark_done("step_a")
        store2 = CheckpointStore(path)
        assert store2.is_done("step_a")

    def test_reset_clears(self, tmp_path):
        path = tmp_path / "cp.json"
        store = CheckpointStore(path)
        store.mark_done("done_step")
        store.reset()
        assert not store.is_done("done_step")
